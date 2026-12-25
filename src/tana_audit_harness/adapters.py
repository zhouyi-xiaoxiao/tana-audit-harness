"""Model route adapters.

Only four adapter kinds exist, by design:

1. ``openai``    -- generic OpenAI-compatible HTTP (``POST {base_url}/chat/completions``)
2. ``anthropic`` -- generic Anthropic-compatible HTTP (``POST {base_url}/v1/messages``)
3. ``cli``       -- a local command (argv list, prompt on stdin, never ``shell=True``)
4. ``mock``      -- an in-process callable or a scripted reply table (tests / offline demo)

There is deliberately no web scraping, browser automation, or wrapping of
consumer chat UIs. Use official, documented APIs or local tools only.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Iterator

from .config import Claim, ConfigError, RouteConfig
from .constants import CONFIDENCES, MODEL_VERDICTS
from .process import resolve_argv, run_command

USER_AGENT = "tana-audit-harness"

SYSTEM_PROMPT = (
    "You are one of several independent adversarial auditors. Decide whether the "
    "claim below holds. Be skeptical: look for counterexamples, hidden assumptions "
    "and errors. If you cannot decide, say UNSURE.\n"
    "Reply with ONLY one JSON object and nothing else, of the form:\n"
    '{"verdict": "HOLDS" | "REFUTED" | "UNSURE", '
    '"confidence": "high" | "medium" | "low", '
    '"reasoning": "<one short paragraph>"}'
)


class AdapterError(Exception):
    """A route failed to produce a reply (transport, HTTP, process, ...)."""


class AdapterTimeout(AdapterError):
    """A route did not reply within its timeout."""


class InvalidResponse(AdapterError):
    """A route replied, but not with a valid verdict object."""


@dataclass
class Prompt:
    system: str
    user: str

    def as_text(self) -> str:
        return f"{self.system}\n\n{self.user}\n"


@dataclass
class RawReply:
    text: str
    model: str | None = None  # model identifier reported by the API, if any


def build_prompt(claim: Claim) -> Prompt:
    parts = [f"Claim ID: {claim.id}", f"Claim: {claim.claim}"]
    if claim.context:
        parts.append(f"Context:\n{claim.context}")
    return Prompt(system=SYSTEM_PROMPT, user="\n".join(parts))


# --------------------------------------------------------------------------- #
# Reply parsing
# --------------------------------------------------------------------------- #


# Models that write LaTeX often forget to double the backslash, but "\R" is not valid JSON.
_JSON_ESCAPE_OR_STRAY = re.compile(r'\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4})|(\\)')


def json_objects(text: str) -> Iterator[dict]:
    """Yield the JSON objects embedded in ``text``, without those inside another object.

    Backslashes that do not start a JSON escape and line breaks inside strings are accepted.
    What Python cannot read as JSON is skipped. After JSON that is nested too deeply, nothing
    more is read.
    """
    text = _JSON_ESCAPE_OR_STRAY.sub(lambda m: r"\\" if m[1] else m[0], text)
    decoder = json.JSONDecoder(strict=False)
    idx = text.find("{")
    while idx != -1:
        try:
            obj, end = decoder.raw_decode(text, idx)
        except RecursionError:  # nested too deeply; trying again from every bracket would take ages
            return
        except ValueError:  # not JSON, or an integer with too many digits
            end = idx + 1
        else:
            yield obj
        idx = text.find("{", end)


def extract_first_json_object(text: str) -> dict | None:
    """Return the first JSON object embedded in ``text`` (tolerant extraction)."""
    return next(json_objects(text), None)


def parse_reply(text: Any) -> dict:
    """Validate a model reply. Raises InvalidResponse on anything not strictly valid.

    Returns ``{"verdict", "confidence", "reasoning", "model"}`` (``model`` may be None).
    """
    if not isinstance(text, str):
        raise InvalidResponse("invalid_response: reply is not text")
    objects = list(json_objects(text))
    if not objects:
        raise InvalidResponse("invalid_response: no JSON object in reply")
    answers = [obj for obj in objects if "verdict" in obj]
    verdicts = [obj["verdict"] for obj in answers]
    if len({v.strip().upper() if isinstance(v, str) else None for v in verdicts}) > 1:
        # Some models correct themselves in the same reply. Do not count what they took back.
        raise InvalidResponse("invalid_response: different verdicts in one reply")
    obj = (answers or objects)[0]
    verdict = obj.get("verdict")
    if not isinstance(verdict, str) or verdict.strip().upper() not in MODEL_VERDICTS:
        raise InvalidResponse("invalid_response: 'verdict' must be HOLDS, REFUTED or UNSURE")
    confidence = obj.get("confidence")
    if not isinstance(confidence, str) or confidence.strip().lower() not in CONFIDENCES:
        raise InvalidResponse("invalid_response: 'confidence' must be high, medium or low")
    reasoning = obj.get("reasoning", "")
    if reasoning is None:
        reasoning = ""
    if not isinstance(reasoning, str):
        raise InvalidResponse("invalid_response: 'reasoning' must be a string")
    model = obj.get("model")
    return {
        "verdict": verdict.strip().upper(),
        "confidence": confidence.strip().lower(),
        "reasoning": reasoning,
        "model": model if isinstance(model, str) and model else None,
    }


# --------------------------------------------------------------------------- #
# Adapters
# --------------------------------------------------------------------------- #


class Adapter:
    kind = "base"

    def __init__(self, route: RouteConfig):
        self.route = route

    @property
    def name(self) -> str:
        return self.route.name

    @property
    def timeout_s(self) -> float:
        return self.route.timeout_s

    def secret_values(self) -> list[str]:
        """Secrets this adapter may hold; used to redact error text."""
        env = self.route.api_key_env
        if env:
            val = os.environ.get(env)
            if val:
                return [val]
        return []

    def complete(self, prompt: Prompt, claim: Claim) -> RawReply:  # pragma: no cover
        raise NotImplementedError


def _api_key(route: RouteConfig) -> str | None:
    if not route.api_key_env:
        return None
    val = os.environ.get(route.api_key_env)
    if not val:
        # Report the variable *name* only, never a value.
        raise AdapterError(f"missing_api_key: environment variable {route.api_key_env} is not set")
    return val


def _post_json(url: str, body: dict, headers: dict[str, str], timeout: float) -> dict:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", USER_AGENT)
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (http/https only)
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        try:
            snippet = exc.read(300).decode("utf-8", "replace")
        except Exception:  # pragma: no cover - defensive
            snippet = ""
        raise AdapterError(f"http_error: HTTP {exc.code}: {snippet}".rstrip(": ")) from None
    except TimeoutError:
        raise AdapterTimeout(f"timeout: no reply within {timeout}s") from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise AdapterTimeout(f"timeout: no reply within {timeout}s") from None
        raise AdapterError(f"connection_error: {exc.reason}") from None
    except OSError as exc:
        raise AdapterError(f"connection_error: {type(exc).__name__}: {exc}") from None
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise InvalidResponse("invalid_response: HTTP body is not JSON") from None
    if not isinstance(obj, dict):
        raise InvalidResponse("invalid_response: HTTP body is not a JSON object")
    return obj


class OpenAICompatibleAdapter(Adapter):
    """Generic OpenAI-compatible chat completions endpoint."""

    kind = "openai"

    def complete(self, prompt: Prompt, claim: Claim) -> RawReply:
        r = self.route
        headers = {}
        key = _api_key(r)
        if key:
            headers["Authorization"] = "Bearer " + key
        body: dict[str, Any] = {
            "model": r.model,
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ],
            "max_tokens": r.max_tokens,
        }
        if r.temperature is not None:
            body["temperature"] = r.temperature
        obj = _post_json(f"{r.base_url}/chat/completions", body, headers, r.timeout_s)
        try:
            content = obj["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise InvalidResponse("invalid_response: missing choices[0].message.content") from None
        if not isinstance(content, str):
            raise InvalidResponse("invalid_response: message content is not text")
        model = obj.get("model")
        return RawReply(text=content, model=model if isinstance(model, str) else None)


class AnthropicCompatibleAdapter(Adapter):
    """Generic Anthropic-compatible messages endpoint."""

    kind = "anthropic"

    def complete(self, prompt: Prompt, claim: Claim) -> RawReply:
        r = self.route
        headers = {"anthropic-version": r.anthropic_version}
        key = _api_key(r)
        if key:
            headers["x-api-key"] = key
        body: dict[str, Any] = {
            "model": r.model,
            "max_tokens": r.max_tokens,
            "system": prompt.system,
            "messages": [{"role": "user", "content": prompt.user}],
        }
        if r.temperature is not None:
            body["temperature"] = r.temperature
        obj = _post_json(f"{r.base_url}/v1/messages", body, headers, r.timeout_s)
        blocks = obj.get("content")
        if not isinstance(blocks, list):
            raise InvalidResponse("invalid_response: missing content blocks")
        texts = [
            b.get("text")
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
        ]
        if not texts:
            raise InvalidResponse("invalid_response: no text content block")
        model = obj.get("model")
        return RawReply(text="".join(texts), model=model if isinstance(model, str) else None)


class CLIAdapter(Adapter):
    """Run a local command: argv list, prompt on stdin, reply on stdout. Never uses a shell."""

    kind = "cli"

    def complete(self, prompt: Prompt, claim: Claim) -> RawReply:
        argv = resolve_argv(self.route.argv or [])
        try:
            proc = run_command(argv, timeout=self.route.timeout_s, input=prompt.as_text(), text=True)
        except subprocess.TimeoutExpired:
            raise AdapterTimeout(f"timeout: command did not finish within {self.route.timeout_s}s") from None
        except OSError as exc:
            raise AdapterError(f"spawn_error: {type(exc).__name__}: {exc.strerror or exc}") from None
        if proc.returncode != 0:
            tail = (proc.stderr or "").strip()[-200:]
            raise AdapterError(f"cli_error: exit code {proc.returncode}: {tail}".rstrip(": "))
        return RawReply(text=proc.stdout, model=None)


class CallableAdapter(Adapter):
    """In-process adapter around ``fn(prompt, claim)``.

    ``fn`` may return a string, a dict (serialised to JSON; an optional
    ``"_model"`` key becomes the reported model), or a :class:`RawReply`.
    Exceptions propagate and become ``MISSING``.
    """

    kind = "mock"

    def __init__(self, route: RouteConfig, fn: Callable[[Prompt, Claim], Any]):
        super().__init__(route)
        self.fn = fn

    def complete(self, prompt: Prompt, claim: Claim) -> RawReply:
        out = self.fn(prompt, claim)
        if isinstance(out, RawReply):
            return out
        if isinstance(out, dict):
            out = dict(out)
            model = out.pop("_model", None)
            return RawReply(text=json.dumps(out), model=model)
        return RawReply(text=out, model=None)  # validated later by parse_reply


class ScriptedMockAdapter(Adapter):
    """Mock adapter driven by the config's ``script`` table (claim id -> reply spec).

    Reply spec keys: ``verdict``, ``confidence``, ``reasoning`` (normal reply);
    ``raw`` (return this text verbatim); ``error`` (raise an AdapterError);
    ``delay_s`` (sleep first); ``model`` (reported model identifier).
    """

    kind = "mock"

    def complete(self, prompt: Prompt, claim: Claim) -> RawReply:
        spec = self.route.script.get(claim.id, self.route.default)
        if spec is None:
            raise AdapterError(f"mock_error: no scripted reply for claim '{claim.id}'")
        delay = spec.get("delay_s")
        if isinstance(delay, (int, float)) and delay > 0:
            time.sleep(delay)
        if "error" in spec:
            raise AdapterError(f"mock_error: {spec['error']}")
        model = spec.get("model", self.route.model)
        if "raw" in spec:
            return RawReply(text=str(spec["raw"]), model=model)
        payload = {k: spec[k] for k in ("verdict", "confidence", "reasoning") if k in spec}
        return RawReply(text=json.dumps(payload), model=model)


def build_adapter(
    route: RouteConfig, callables: dict[str, Callable[[Prompt, Claim], Any]] | None = None
) -> Adapter:
    callables = callables or {}
    if route.name in callables:
        if route.type != "mock":
            raise ConfigError(f"route '{route.name}': callables may only back 'mock' routes")
        return CallableAdapter(route, callables[route.name])
    if route.type == "openai":
        return OpenAICompatibleAdapter(route)
    if route.type == "anthropic":
        return AnthropicCompatibleAdapter(route)
    if route.type == "cli":
        return CLIAdapter(route)
    if route.type == "mock":
        return ScriptedMockAdapter(route)
    raise ConfigError(f"unknown route type {route.type!r}")  # pragma: no cover
