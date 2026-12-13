"""Append-only verdict ledger (``verdicts.jsonl``).

* One JSON object per line, appended with flush + fsync.
* Every record carries ``schema_version`` and ``prev_sha256`` -- the SHA-256 of
  the previous raw line (a hash chain), so edits, deletions and reordering of
  earlier lines are detectable.
* :func:`validate` additionally re-derives each record's final verdict from its
  own route verdicts, arbiter result and waivers, so a tampered verdict on the
  last line is detected too.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Iterable

from .constants import (
    ARBITER_STATUSES,
    CONFIDENCES,
    FINAL_VERDICTS,
    GENESIS_SHA256,
    ROUTE_VERDICTS,
    SCHEMA_VERSION,
)
from .quorum import decide_claim

REQUIRED_FIELDS = (
    "schema_version",
    "run_id",
    "timestamp",
    "prev_sha256",
    "claim_id",
    "claim",
    "proposed_by",
    "configured_routes",
    "required_routes",
    "waived_routes",
    "route_verdicts",
    "arbiter",
    "waivers",
    "model_majority",
    "arbiter_overruled_majority",
    "final_verdict",
    "final_reason",
)
ROUTE_VERDICT_FIELDS = ("verdict", "confidence", "reasoning", "error", "latency_s", "model")
ARBITER_FIELDS = ("command", "exit_code", "timed_out", "stdout_sha256", "stderr_sha256", "duration_s", "status")


class LedgerError(ValueError):
    """Ledger file is unreadable or structurally broken."""


class LedgerValidationError(LedgerError):
    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__(f"{len(problems)} ledger problem(s): " + "; ".join(problems[:5]))


def _line_sha256(line: bytes) -> str:
    return hashlib.sha256(line.rstrip(b"\n")).hexdigest()


def _raw_lines(path: Path) -> list[bytes]:
    if not path.exists():
        return []
    data = path.read_bytes()
    return [ln for ln in data.split(b"\n") if ln.strip()]


class Ledger:
    """Append-only writer for ``verdicts.jsonl``."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        lines = _raw_lines(self.path)
        self._prev = _line_sha256(lines[-1]) if lines else GENESIS_SHA256

    def append(self, record: dict) -> dict:
        rec = dict(record)
        rec["schema_version"] = SCHEMA_VERSION
        rec["prev_sha256"] = self._prev
        line = json.dumps(rec, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        with os.fdopen(fd, "ab", closefd=True) as fh:
            fh.write(line + b"\n")
            fh.flush()
            os.fsync(fh.fileno())
        self._prev = _line_sha256(line)
        return rec


def read(path: str | Path) -> list[dict]:
    """Read every record. Raises LedgerError on unparsable lines."""
    out = []
    for n, line in enumerate(_raw_lines(Path(path)), 1):
        try:
            obj = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise LedgerError(f"line {n}: not valid JSON") from None
        if not isinstance(obj, dict):
            raise LedgerError(f"line {n}: not a JSON object")
        out.append(obj)
    return out


def file_sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _check_record(rec: dict, where: str, expected_routes: Iterable[str] | None) -> list[str]:
    problems: list[str] = []
    missing_fields = [f for f in REQUIRED_FIELDS if f not in rec]
    if missing_fields:
        return [f"{where}: missing field(s) {missing_fields}"]
    if rec["schema_version"] != SCHEMA_VERSION:
        problems.append(f"{where}: unsupported schema_version {rec['schema_version']!r}")
    configured = rec["configured_routes"]
    rvs = rec["route_verdicts"]
    if not isinstance(configured, list) or not isinstance(rvs, dict):
        return problems + [f"{where}: configured_routes/route_verdicts malformed"]
    absent = [r for r in configured if r not in rvs]
    if absent:
        problems.append(f"{where}: configured route(s) absent from route_verdicts: {absent}")
    extra = [r for r in rvs if r not in configured]
    if extra:
        problems.append(f"{where}: unknown route(s) in route_verdicts: {extra}")
    if expected_routes is not None:
        lacking = [r for r in expected_routes if r not in rvs]
        if lacking:
            problems.append(f"{where}: lacks expected route(s) {lacking}")
    if not set(rec["required_routes"]) <= set(configured):
        problems.append(f"{where}: required_routes not a subset of configured_routes")

    for name, rv in rvs.items():
        if not isinstance(rv, dict) or any(f not in rv for f in ROUTE_VERDICT_FIELDS):
            problems.append(f"{where}: route '{name}' verdict record incomplete")
            continue
        v = rv["verdict"]
        if v not in ROUTE_VERDICTS:
            problems.append(f"{where}: route '{name}' has invalid verdict {v!r}")
        elif v == "MISSING":
            if not rv["error"]:
                problems.append(f"{where}: route '{name}' is MISSING without an error")
        elif rv["confidence"] not in CONFIDENCES:
            problems.append(f"{where}: route '{name}' has invalid confidence {rv['confidence']!r}")

    waivers = rec["waivers"]
    if not isinstance(waivers, list):
        problems.append(f"{where}: waivers must be a list")
        waivers = []
    for w in waivers:
        if not isinstance(w, dict) or not all(
            isinstance(w.get(k), str) and w.get(k).strip() for k in ("route", "reason", "approved_by")
        ):
            problems.append(f"{where}: waiver lacks route/reason/approved_by")
    if sorted(w.get("route") for w in waivers if isinstance(w, dict)) != sorted(rec["waived_routes"]):
        problems.append(f"{where}: waived_routes does not match waivers")

    arb = rec["arbiter"]
    if arb is not None:
        if not isinstance(arb, dict) or any(f not in arb for f in ARBITER_FIELDS):
            problems.append(f"{where}: arbiter record incomplete")
            arb = None
        elif arb["status"] not in ARBITER_STATUSES:
            problems.append(f"{where}: arbiter has invalid status {arb['status']!r}")
        else:
            expected = {0: "HOLDS", 1: "REFUTED"}.get(arb["exit_code"], "MISSING")
            if arb["timed_out"]:
                expected = "MISSING"
            if arb["status"] != expected:
                problems.append(f"{where}: arbiter status inconsistent with exit code/timeout")

    if rec["final_verdict"] not in FINAL_VERDICTS:
        problems.append(f"{where}: invalid final_verdict {rec['final_verdict']!r}")
    if problems:
        return problems
    decision = decide_claim(rvs, rec["required_routes"], rec["waived_routes"], rec["arbiter"])
    if decision.final_verdict != rec["final_verdict"]:
        problems.append(
            f"{where}: final_verdict {rec['final_verdict']} does not follow from the recorded "
            f"evidence (expected {decision.final_verdict})"
        )
    if decision.arbiter_overruled_majority != rec["arbiter_overruled_majority"]:
        problems.append(f"{where}: arbiter_overruled_majority inconsistent with evidence")
    return problems


def check(path: str | Path, expected_routes: Iterable[str] | None = None) -> tuple[list[dict], list[str]]:
    """Return ``(records, problems)``; ``problems`` is empty for a valid ledger."""
    p = Path(path)
    if not p.exists():
        return [], [f"ledger not found: {p.name}"]
    lines = _raw_lines(p)
    if not lines:
        return [], ["ledger is empty"]
    expected = list(expected_routes) if expected_routes is not None else None
    records: list[dict] = []
    problems: list[str] = []
    prev = GENESIS_SHA256
    for n, line in enumerate(lines, 1):
        where = f"line {n}"
        try:
            rec = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            problems.append(f"{where}: not valid JSON")
            prev = _line_sha256(line)
            continue
        if not isinstance(rec, dict):
            problems.append(f"{where}: not a JSON object")
            prev = _line_sha256(line)
            continue
        if rec.get("prev_sha256") != prev:
            problems.append(f"{where}: hash chain broken (previous line altered, removed or reordered)")
        prev = _line_sha256(line)
        problems.extend(_check_record(rec, f"{where} ({rec.get('claim_id', '?')})", expected))
        records.append(rec)
    return records, problems


def validate(path: str | Path, expected_routes: Iterable[str] | None = None) -> list[dict]:
    """Validate the ledger; raise LedgerValidationError listing all problems, else return records."""
    records, problems = check(path, expected_routes)
    if problems:
        raise LedgerValidationError(problems)
    return records
