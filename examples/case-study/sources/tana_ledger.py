# From https://github.com/zhouyi-xiaoxiao/tana-audit-harness
# at commit 2a1b75309ee0fddcff91cf8b9712e0c1c40fe8e6,
# src/tana_audit_harness/constants.py and src/tana_audit_harness/ledger.py. MIT License.
from __future__ import annotations

import hashlib
import json
from typing import Iterable


def _check_record(rec: dict, where: str, expected_routes: Iterable[str] | None) -> list[str]:
    """Left out of this excerpt: checks the fields and the verdict of this one record."""
    return []


GENESIS_SHA256 = "0" * 64


def _line_sha256(line: bytes) -> str:
    return hashlib.sha256(line.rstrip(b"\n")).hexdigest()


def _check_lines(lines: list[bytes], expected_routes: Iterable[str] | None):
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
        except (ValueError, RecursionError):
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
