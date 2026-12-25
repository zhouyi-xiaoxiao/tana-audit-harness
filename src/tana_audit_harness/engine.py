"""Audit engine: parallel route dispatch, arbitration, ledger and summary."""

from __future__ import annotations

import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from .adapters import Adapter, InvalidResponse, Prompt, build_adapter, build_prompt, parse_reply
from .arbiter import run_arbiter
from .config import AuditConfig, Claim
from .constants import LEDGER_FILENAME, SCHEMA_VERSION, SUMMARY_FILENAME
from .ledger import Ledger, check_target, file_sha256, output_directory, publish_summary
from .process import Call, current_call
from .quorum import decide_claim, gate

REDACTED = "[REDACTED]"
_MAX_ERROR_CHARS = 500


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def redact(text: str | None, secrets: Iterable[str]) -> str | None:
    if text is None:
        return None
    for s in secrets:
        if s and len(s) >= 4:
            text = text.replace(s, REDACTED)
    return text


def format_error(exc: BaseException) -> str:
    msg = str(exc)
    # Adapter errors already carry a category prefix ("timeout: ...", "http_error: ...").
    text = f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__
    return text[:_MAX_ERROR_CHARS]


def _missing(error: str, latency: float | None, secrets: Iterable[str]) -> dict:
    return {
        "verdict": "MISSING",
        "confidence": None,
        "reasoning": "",
        "error": redact(error, secrets) or "unknown_error",
        "latency_s": None if latency is None else round(latency, 4),
        "model": None,
        "model_source": None,
    }


def _storable(text: str) -> str:
    """Replace halves of surrogate pairs, which JSON can express (``\\ud800``) but UTF-8 cannot."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _timed_call(adapter: Adapter, prompt: Prompt, claim: Claim, call: Call):
    current_call.set(call)
    t0 = time.monotonic()
    reply = adapter.complete(prompt, claim)
    return reply, time.monotonic() - t0


def dispatch(
    adapters: dict[str, Adapter],
    claim: Claim,
    secrets: list[str],
    max_workers: int | None = None,
) -> dict[str, dict]:
    """Query every route concurrently; each route has its own deadline.

    Every route always gets an entry. Any exception, timeout, non-2xx or invalid
    reply becomes ``MISSING`` with an error string -- never dropped, never "clean".
    """
    prompt = build_prompt(claim)
    executor = ThreadPoolExecutor(
        max_workers=max_workers or max(1, len(adapters)), thread_name_prefix="tana-route"
    )
    start = time.monotonic()
    calls = {name: Call() for name in adapters}
    futures: dict[str, Future] = {}
    results: dict[str, dict] = {}
    try:
        for name, ad in adapters.items():
            futures[name] = executor.submit(_timed_call, ad, prompt, claim, calls[name])
        for name, fut in futures.items():
            ad = adapters[name]
            remaining = start + ad.timeout_s - time.monotonic()
            try:
                reply, latency = fut.result(timeout=max(remaining, 0.0))
            except KeyboardInterrupt:
                raise
            except BaseException as exc:  # noqa: BLE001 - every failure must become MISSING
                if not fut.done():
                    fut.cancel()
                    results[name] = _missing(
                        f"TimeoutError: timeout: no reply within {ad.timeout_s}s",
                        time.monotonic() - start,
                        secrets,
                    )
                else:
                    results[name] = _missing(format_error(exc), time.monotonic() - start, secrets)
                continue
            try:
                parsed = parse_reply(reply.text)
            except InvalidResponse as exc:
                results[name] = _missing(format_error(exc), latency, secrets)
                continue
            if reply.model:
                model, source = reply.model, "api"
            elif parsed["model"]:
                model, source = parsed["model"], "reply"
            elif ad.route.model:
                model, source = ad.route.model, "config"
            else:
                model, source = None, None
            results[name] = {
                "verdict": parsed["verdict"],
                "confidence": parsed["confidence"],
                "reasoning": redact(_storable(parsed["reasoning"]), secrets),
                "error": None,
                "latency_s": round(latency, 4),
                "model": _storable(model) if model else None,
                "model_source": source,
            }
    finally:
        for call in calls.values():
            call.stop()  # does nothing to a command that has ended
        executor.shutdown(wait=False, cancel_futures=True)
    # Defensive: guarantee every configured route is present.
    for name in adapters:
        results.setdefault(name, _missing("internal_error: route produced no result", None, secrets))
    return {name: results[name] for name in adapters}


@dataclass
class RunResult:
    status: str
    exit_code: int
    summary: dict
    records: list[dict]
    ledger_path: Path
    summary_path: Path


def _collect_secrets(adapters: dict[str, Adapter]) -> list[str]:
    secrets: list[str] = []
    for ad in adapters.values():
        secrets.extend(ad.secret_values())
    return secrets


def run_audit(
    config: AuditConfig,
    claims: list[Claim],
    out_dir: str | Path,
    callables: dict[str, Callable[[Prompt, Claim], Any]] | None = None,
    on_record: Callable[[dict], None] | None = None,
) -> RunResult:
    """Run a full audit and write ``verdicts.jsonl`` + ``summary.json`` into ``out_dir``."""
    out = Path(out_dir)
    with output_directory(out, create=True, exclusive=True) as directory:
        check_target(directory, SUMMARY_FILENAME)
        ledger = Ledger(out / LEDGER_FILENAME, directory=directory)
        return _run(config, claims, out, callables, on_record, ledger, directory)


def _run(config, claims, out, callables, on_record, ledger, directory) -> RunResult:
    adapters = {r.name: build_adapter(r, callables) for r in config.routes}
    secrets = _collect_secrets(adapters)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    started_at = utc_now()
    waivers = [w.to_dict() for w in config.waivers]
    waived_routes = sorted(w.route for w in config.waivers)
    records: list[dict] = []

    for claim in claims:
        route_verdicts = dispatch(adapters, claim, secrets, config.max_workers)
        arbiter = run_arbiter(claim.arbiter, tuple(secrets)) if claim.arbiter is not None else None
        if arbiter is not None:
            arbiter["error"] = redact(arbiter["error"], secrets)
        decision = decide_claim(route_verdicts, config.required_routes, waived_routes, arbiter)
        record = {
            "run_id": run_id,
            "timestamp": utc_now(),
            "claim_id": claim.id,
            "claim": claim.claim,
            "proposed_by": claim.proposed_by,
            "configured_routes": config.route_names,
            "required_routes": config.required_routes,
            "waived_routes": waived_routes,
            "route_verdicts": route_verdicts,
            "arbiter": arbiter,
            "waivers": waivers,
            "model_majority": decision.model_majority,
            "arbiter_overruled_majority": decision.arbiter_overruled_majority,
            "final_verdict": decision.final_verdict,
            "final_reason": decision.final_reason,
        }
        records.append(ledger.append(record))
        if on_record is not None:
            on_record(records[-1])

    ended_at = utc_now()
    summary = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "started_at": started_at,
        "ended_at": ended_at,
    }
    summary.update(gate(records, config.route_names, config.waivers))
    summary["waived"] = waivers
    summary["routes"] = _route_models(config, records)
    summary["model_mismatch_routes"] = [r["name"] for r in summary["routes"] if r["model_mismatch"]]
    summary["ledger"] = LEDGER_FILENAME
    summary["ledger_sha256"] = file_sha256(out / LEDGER_FILENAME)
    summary["claims"] = [
        {"claim_id": r["claim_id"], "final_verdict": r["final_verdict"], "final_reason": r["final_reason"]}
        for r in records
    ]
    summary_path = out / SUMMARY_FILENAME
    publish_summary(directory, summary_path, summary)
    return RunResult(
        status=summary["status"],
        exit_code=summary["exit_code"],
        summary=summary,
        records=records,
        ledger_path=out / LEDGER_FILENAME,
        summary_path=summary_path,
    )


def _route_models(config: AuditConfig, records: list[dict]) -> list[dict]:
    """Per route: configured model vs. every model identifier actually observed.

    A route that silently fell back to another model shows ``model_mismatch: true``.
    """
    out = []
    for r in config.routes:
        observed: dict[str, str] = {}
        for rec in records:
            rv = rec["route_verdicts"][r.name]
            if rv.get("model"):
                observed.setdefault(rv["model"], rv.get("model_source") or "unknown")
        reported = sorted(observed)
        out.append(
            {
                "name": r.name,
                "type": r.type,
                "required": r.required,
                "configured_model": r.model,
                "reported_models": reported,
                "model_sources": {m: observed[m] for m in reported},
                "model_mismatch": bool(r.model) and any(m != r.model for m in reported),
            }
        )
    return out
