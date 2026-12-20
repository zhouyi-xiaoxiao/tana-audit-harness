"""Configuration and claim loading with strict validation.

Secrets policy: a config may only name the *environment variable* that holds an
API key (``api_key_env``). Any field that looks like a literal credential is
rejected outright so that keys never end up in version control or the ledger.
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .constants import MIN_QUORUM


class ConfigError(ValueError):
    """Raised for any invalid configuration, claim file or waiver."""


ROUTE_TYPES = ("openai", "anthropic", "cli", "mock")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

_TOP_KEYS = {"routes", "waivers", "arbiter_timeout_s", "max_workers", "description"}
_ROUTE_KEYS = {
    "name",
    "type",
    "model",
    "base_url",
    "api_key_env",
    "timeout_s",
    "required",
    "argv",
    "max_tokens",
    "temperature",
    "anthropic_version",
    "script",
    "default",
    "description",
}
_CLAIM_KEYS = {"id", "claim", "proposed_by", "context", "arbiter"}
_ARBITER_KEYS = {"argv", "timeout_s"}

# Field names that indicate a literal credential. Names ending in ``_env`` are
# allowed (they hold a variable *name*), as is ``max_tokens``.
_SECRET_FIELD_FRAGMENTS = (
    "api_key",
    "apikey",
    "secret",
    "password",
    "passwd",
    "token",
    "authorization",
    "bearer",
    "credential",
)
_SECRET_FIELD_EXACT = {"key", "auth", "headers", "x_api_key", "cookie"}
_SECRET_FIELD_ALLOW = {"max_tokens"}
_SECRET_VALUE_RE = re.compile(
    r"^\s*(?:bearer\s+\S+|sk-[A-Za-z0-9_-]{8,}|sk_[A-Za-z0-9_-]{8,}"
    r"|gh[pousr]_[A-Za-z0-9]{16,}|xox[abposr]-[A-Za-z0-9-]{8,})",
    re.IGNORECASE,
)
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class Waiver:
    route: str
    reason: str
    approved_by: str

    def to_dict(self) -> dict:
        return {"route": self.route, "reason": self.reason, "approved_by": self.approved_by}


@dataclass
class RouteConfig:
    name: str
    type: str
    model: str | None = None
    base_url: str | None = None
    timeout_s: float = 120.0
    required: bool = True
    api_key_env: str | None = None
    argv: list[str] | None = None
    max_tokens: int = 1024
    temperature: float | None = 0.0
    anthropic_version: str = "2023-06-01"
    script: dict[str, Any] = field(default_factory=dict)
    default: dict[str, Any] | None = None


@dataclass
class AuditConfig:
    routes: list[RouteConfig]
    waivers: list[Waiver] = field(default_factory=list)
    arbiter_timeout_s: float = 120.0
    max_workers: int | None = None

    @property
    def route_names(self) -> list[str]:
        return [r.name for r in self.routes]

    @property
    def required_routes(self) -> list[str]:
        return [r.name for r in self.routes if r.required]

    def route(self, name: str) -> RouteConfig:
        for r in self.routes:
            if r.name == name:
                return r
        raise KeyError(name)


@dataclass
class ArbiterSpec:
    argv: list[str]
    timeout_s: float


@dataclass
class Claim:
    id: str
    claim: str
    proposed_by: str = "input"
    context: str | None = None
    arbiter: ArbiterSpec | None = None


# --------------------------------------------------------------------------- #
# Secret screening
# --------------------------------------------------------------------------- #


def _is_secret_field(key: str) -> bool:
    k = key.strip().lower().replace("-", "_")
    if k in _SECRET_FIELD_ALLOW or k.endswith("_env"):
        return False
    if k in _SECRET_FIELD_EXACT:
        return True
    return any(frag in k for frag in _SECRET_FIELD_FRAGMENTS)


def reject_literal_secrets(obj: Any, path: str = "$") -> None:
    """Raise ConfigError if ``obj`` contains a credential-looking field or value.

    The offending *path* is reported; the value itself never is.
    """
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise ConfigError(f"{path}: non-string key")
            if _is_secret_field(k):
                raise ConfigError(
                    f"{path}.{k}: literal credentials are not allowed in config; "
                    "use 'api_key_env' to name an environment variable instead"
                )
            reject_literal_secrets(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            reject_literal_secrets(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        if _SECRET_VALUE_RE.match(obj):
            raise ConfigError(f"{path}: value looks like a literal credential; refusing config")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _positive_number(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{where}: must be a positive number")
    return float(value)


def _check_name(name: Any, where: str) -> str:
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise ConfigError(
            f"{where}: route name must match {_NAME_RE.pattern} (no spaces or '=')"
        )
    return name


def _check_argv(argv: Any, where: str) -> list[str]:
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise ConfigError(f"{where}: must be a non-empty list of strings (argv, no shell)")
    if not argv[0]:
        raise ConfigError(f"{where}: argv[0] must be non-empty")
    return list(argv)


# Screen command arguments independently from the config field-name check.
# Evidence uses an opaque digest even for arguments which pass this check.
_PRIVATE_OPTION = re.compile(
    r"(?i)(?<![a-z0-9])(?:bearer|authorization|(?:access[-_]?)?token|(?:api[-_]?)?key|"
    r"cookie|secret|password|passwd|credential|auth)(?![a-z0-9])"
)
_IP_LITERAL = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])|\[([0-9A-Fa-f:]+)\]")


def check_arbiter_args(argv: Any, where: str, secrets: Iterable[str] = ()) -> list[str]:
    """Never emit the offending argument, including on direct Python API calls."""
    args = _check_argv(argv, where)
    for arg in args:
        if ("\x00" in arg or _PRIVATE_OPTION.search(arg)
                or any(_SECRET_VALUE_RE.match(v) for v in re.split(r"[\s=:]+", arg))
                or any(s and s in arg for s in secrets)
                or re.search(r"\$[A-Za-z_{(]|%[A-Za-z_]\w*%|://[^/\s]+@", arg)
                or re.search(r"^(?:/|~[/\\]|[a-zA-Z]:[/\\]|\\\\)|/(?:U[s]ers|h[o]me)/", arg)):
            raise ConfigError(f"{where}: unsafe argument; use a portable command without credentials")
        for match in _IP_LITERAL.finditer(arg):
            try:
                ip = ipaddress.ip_address(match.group(1) or match.group())
            except ValueError:
                continue
            if not ip.is_global:
                raise ConfigError(f"{where}: unsafe network argument")
    return args


def make_waiver(route: Any, reason: Any, approved_by: Any) -> Waiver:
    if not isinstance(route, str) or not route.strip():
        raise ConfigError("waiver: 'route' must be a non-empty string")
    if not isinstance(reason, str) or not reason.strip():
        raise ConfigError(f"waiver for route '{route}': 'reason' must be non-empty")
    if not isinstance(approved_by, str) or not approved_by.strip():
        raise ConfigError(f"waiver for route '{route}': 'approved_by' must be non-empty")
    return Waiver(route=route.strip(), reason=reason.strip(), approved_by=approved_by.strip())


def parse_waiver_arg(text: str, approved_by: str) -> Waiver:
    """Parse a CLI ``--waive route=reason`` argument."""
    if "=" not in text:
        raise ConfigError(f"--waive expects ROUTE=REASON, got {text!r}")
    route, reason = text.split("=", 1)
    return make_waiver(route, reason, approved_by)


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #


def _parse_route(raw: Any, idx: int) -> RouteConfig:
    where = f"routes[{idx}]"
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: must be an object")
    unknown = set(raw) - _ROUTE_KEYS
    if unknown:
        raise ConfigError(f"{where}: unknown field(s) {sorted(unknown)}")
    name = _check_name(raw.get("name"), f"{where}.name")
    rtype = raw.get("type")
    if rtype not in ROUTE_TYPES:
        raise ConfigError(f"{where}.type: must be one of {list(ROUTE_TYPES)}")
    route = RouteConfig(name=name, type=rtype)

    model = raw.get("model")
    if model is not None and (not isinstance(model, str) or not model):
        raise ConfigError(f"{where}.model: must be a non-empty string")
    route.model = model
    if "timeout_s" in raw:
        route.timeout_s = _positive_number(raw["timeout_s"], f"{where}.timeout_s")
    if "required" in raw:
        if not isinstance(raw["required"], bool):
            raise ConfigError(f"{where}.required: must be true/false")
        route.required = raw["required"]

    if "api_key_env" in raw:
        env = raw["api_key_env"]
        if env is not None and (not isinstance(env, str) or not _ENV_NAME_RE.match(env)):
            raise ConfigError(f"{where}.api_key_env: must be an environment variable name")
        route.api_key_env = env

    if rtype in ("openai", "anthropic"):
        base_url = raw.get("base_url")
        if not isinstance(base_url, str) or not re.match(r"^https?://", base_url):
            raise ConfigError(f"{where}.base_url: must be an http(s) URL")
        if "@" in base_url.split("://", 1)[1].split("/", 1)[0]:
            raise ConfigError(f"{where}.base_url: credentials in URLs are not allowed")
        route.base_url = base_url.rstrip("/")
        if not model:
            raise ConfigError(f"{where}.model: required for HTTP routes")
        if "max_tokens" in raw:
            mt = raw["max_tokens"]
            if isinstance(mt, bool) or not isinstance(mt, int) or mt <= 0:
                raise ConfigError(f"{where}.max_tokens: must be a positive integer")
            route.max_tokens = mt
        if "temperature" in raw:
            t = raw["temperature"]
            if t is not None and (isinstance(t, bool) or not isinstance(t, (int, float))):
                raise ConfigError(f"{where}.temperature: must be a number or null")
            route.temperature = t
        if "anthropic_version" in raw:
            if not isinstance(raw["anthropic_version"], str):
                raise ConfigError(f"{where}.anthropic_version: must be a string")
            route.anthropic_version = raw["anthropic_version"]
    elif rtype == "cli":
        route.argv = _check_argv(raw.get("argv"), f"{where}.argv")
    elif rtype == "mock":
        script = raw.get("script", {})
        if not isinstance(script, dict) or not all(isinstance(v, dict) for v in script.values()):
            raise ConfigError(f"{where}.script: must map claim id -> object")
        route.script = script
        default = raw.get("default")
        if default is not None and not isinstance(default, dict):
            raise ConfigError(f"{where}.default: must be an object")
        route.default = default
    return route


def parse_config(data: Any, extra_waivers: Iterable[Waiver] = ()) -> AuditConfig:
    if not isinstance(data, dict):
        raise ConfigError("config must be a JSON object")
    reject_literal_secrets(data)
    unknown = set(data) - _TOP_KEYS
    if unknown:
        raise ConfigError(f"config: unknown field(s) {sorted(unknown)}")
    routes_raw = data.get("routes")
    if not isinstance(routes_raw, list) or not routes_raw:
        raise ConfigError("config.routes: must be a non-empty list")
    routes = [_parse_route(r, i) for i, r in enumerate(routes_raw)]
    names = [r.name for r in routes]
    if len(set(names)) != len(names):
        raise ConfigError("config.routes: route names must be unique")
    if sum(1 for r in routes if r.required) < MIN_QUORUM:
        raise ConfigError(
            f"config.routes: at least {MIN_QUORUM} required routes are needed "
            "(a single-model audit can never converge)"
        )

    waivers: list[Waiver] = []
    raw_waivers = data.get("waivers", [])
    if not isinstance(raw_waivers, list):
        raise ConfigError("config.waivers: must be a list")
    for i, w in enumerate(raw_waivers):
        if not isinstance(w, dict) or set(w) - {"route", "reason", "approved_by"}:
            raise ConfigError(f"config.waivers[{i}]: must be {{route, reason, approved_by}}")
        waivers.append(make_waiver(w.get("route"), w.get("reason"), w.get("approved_by")))
    waivers.extend(extra_waivers)
    seen: set[str] = set()
    for w in waivers:
        if w.route not in names:
            raise ConfigError(f"waiver names unknown route '{w.route}'")
        if w.route in seen:
            raise ConfigError(f"duplicate waiver for route '{w.route}'")
        seen.add(w.route)

    cfg = AuditConfig(routes=routes, waivers=waivers)
    if "arbiter_timeout_s" in data:
        cfg.arbiter_timeout_s = _positive_number(data["arbiter_timeout_s"], "arbiter_timeout_s")
    if data.get("max_workers") is not None:
        mw = data["max_workers"]
        if isinstance(mw, bool) or not isinstance(mw, int) or mw < 1:
            raise ConfigError("max_workers: must be a positive integer")
        cfg.max_workers = mw
    return cfg


def load_config(path: str | Path, extra_waivers: Iterable[Waiver] = ()) -> AuditConfig:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read config: {type(exc).__name__}") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"config is not valid JSON: line {exc.lineno}") from None
    return parse_config(data, extra_waivers)


# --------------------------------------------------------------------------- #
# Claims
# --------------------------------------------------------------------------- #


def parse_claim(raw: Any, where: str, default_arbiter_timeout: float = 120.0) -> Claim:
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: must be an object")
    unknown = set(raw) - _CLAIM_KEYS
    if unknown:
        raise ConfigError(f"{where}: unknown field(s) {sorted(unknown)}")
    cid = raw.get("id")
    if not isinstance(cid, str) or not cid.strip():
        raise ConfigError(f"{where}.id: must be a non-empty string")
    text = raw.get("claim")
    if not isinstance(text, str) or not text.strip():
        raise ConfigError(f"{where}.claim: must be a non-empty string")
    proposed_by = raw.get("proposed_by", "input")
    if not isinstance(proposed_by, str) or not proposed_by.strip():
        raise ConfigError(f"{where}.proposed_by: must be a non-empty string")
    context = raw.get("context")
    if context is not None and not isinstance(context, str):
        raise ConfigError(f"{where}.context: must be a string")
    arbiter = None
    if raw.get("arbiter") is not None:
        a = raw["arbiter"]
        if not isinstance(a, dict) or set(a) - _ARBITER_KEYS:
            raise ConfigError(f"{where}.arbiter: must be {{argv, timeout_s}}")
        argv = check_arbiter_args(a.get("argv"), f"{where}.arbiter.argv")
        timeout = (
            _positive_number(a["timeout_s"], f"{where}.arbiter.timeout_s")
            if "timeout_s" in a
            else default_arbiter_timeout
        )
        arbiter = ArbiterSpec(argv=argv, timeout_s=timeout)
    return Claim(id=cid, claim=text, proposed_by=proposed_by, context=context, arbiter=arbiter)


def parse_claims(items: Iterable[Any], default_arbiter_timeout: float = 120.0) -> list[Claim]:
    claims = [
        parse_claim(item, f"claims[{i}]", default_arbiter_timeout) for i, item in enumerate(items)
    ]
    if not claims:
        raise ConfigError("no claims given")
    ids = [c.id for c in claims]
    if len(set(ids)) != len(ids):
        raise ConfigError("claim ids must be unique")
    return claims


def load_claims(path: str | Path, default_arbiter_timeout: float = 120.0) -> list[Claim]:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ConfigError(f"cannot read claims: {type(exc).__name__}") from None
    items = []
    for n, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            raise ConfigError(f"claims line {n}: not valid JSON") from None
    return parse_claims(items, default_arbiter_timeout)
