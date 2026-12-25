"""Append-only verdict ledger (``verdicts.jsonl``).

* One JSON object per line, appended with flush + fsync.
* Every record carries ``schema_version`` and ``prev_sha256`` -- the SHA-256 of
  the previous raw line (a hash chain), so edits, deletions and reordering of
  earlier lines are detectable.
* :func:`validate` additionally re-derives each record's final verdict from its
  own route verdicts, arbiter result and waivers, so a tampered verdict on the
  last line is detected too.
* The chain cannot show that lines were removed from the end, or that other
  fields of the last line were edited. :func:`check_summary` can, using the
  digest that a finished run stores in ``summary.json``.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterable

from .constants import (
    ARBITER_STATUSES,
    CONFIDENCES,
    FINAL_VERDICTS,
    GENESIS_SHA256,
    ROUTE_VERDICTS,
    SCHEMA_VERSION,
    SUMMARY_FILENAME,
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


@contextmanager
def output_directory(path: Path, *, create: bool, exclusive: bool = False):
    """Pin the directory and refuse links at every step, before creating children."""
    path = path.absolute()
    if ".." in path.parts:
        raise LedgerError("parent traversal is not allowed in audit paths")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for idx, name in enumerate(path.parts[1:]):
            if create:
                try:
                    os.mkdir(name, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                child = os.open(name, flags, dir_fd=fd)
            except OSError as exc:
                if idx == 0 and exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
                    parent_st = os.fstat(fd)
                    link_st = os.lstat(name, dir_fd=fd)
                    if (
                        parent_st.st_uid == 0
                        and stat.S_ISLNK(link_st.st_mode)
                        and link_st.st_uid == 0
                    ):
                        child = os.open(name, os.O_RDONLY | os.O_DIRECTORY, dir_fd=fd)
                        target_st = os.fstat(child)
                        if target_st.st_uid != 0:
                            os.close(child)
                            raise LedgerError("unsafe system symlink target in audit path") from None
                    else:
                        raise LedgerError("symlink component in audit path") from None
                elif exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK):
                    raise LedgerError("symlink component in audit path") from None
                else:
                    raise
            os.close(fd)
            fd = child
            st = os.fstat(fd)
            if create and (st.st_uid not in (0, os.geteuid()) or (
                st.st_mode & stat.S_IWOTH and not st.st_mode & stat.S_ISVTX
            )):
                raise LedgerError("unsafe output directory permissions")
        st = os.fstat(fd)
        if create and (st.st_uid != os.geteuid() or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
            raise LedgerError("use a private, owner-controlled output directory")
        if exclusive:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LedgerError("audit already running in this directory") from None
        yield fd
    finally:
        os.close(fd)


def _regular(st: os.stat_result, *, writing: bool) -> None:
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise LedgerError("output must be a single-link regular file")
    if writing and (st.st_uid != os.geteuid() or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
        raise LedgerError("unsafe output file permissions")


def check_target(directory: int, name: str, *, writing: bool = True):
    try:
        st = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    _regular(st, writing=writing)
    return st


def _check_identity(directory: int, path: Path) -> None:
    with output_directory(path, create=False) as current:
        if not os.path.samestat(os.fstat(directory), os.fstat(current)):
            raise LedgerError("output directory changed during run")


def publish_summary(directory: int, path: Path, summary: dict) -> None:
    _check_identity(directory, path.parent)
    check_target(directory, path.name)
    temp = ".summary-" + uuid.uuid4().hex
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2, ensure_ascii=False, allow_nan=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp, path.name, src_dir_fd=directory, dst_dir_fd=directory)
        os.fsync(directory)
    except BaseException:
        try:
            os.unlink(temp, dir_fd=directory)
        except FileNotFoundError:
            pass
        raise


@contextmanager
def _locked_file(directory: int, name: str, *, writing: bool):
    check_target(directory, name, writing=writing)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND if writing else os.O_RDONLY
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
    with os.fdopen(fd, "a+b" if writing else "rb") as fh:
        _regular(os.fstat(fd), writing=writing)
        fcntl.flock(fd, fcntl.LOCK_EX if writing else fcntl.LOCK_SH)
        st = check_target(directory, name, writing=writing)
        if st is None or not os.path.samestat(os.fstat(fd), st):
            raise LedgerError("ledger changed while acquiring lock")
        fh.seek(0)
        yield fh


def _contents(path: Path) -> bytes:
    with output_directory(path.parent, create=False) as directory:
        with _locked_file(directory, path.name, writing=False) as fh:
            return fh.read()


def _lines(data: bytes) -> list[bytes]:
    if data and not data.endswith(b"\n"):
        raise LedgerError("ledger has an unterminated last line")
    return data.split(b"\n")[:-1]


def _tail(data: bytes) -> str:
    if not data:
        return GENESIS_SHA256
    lines = _lines(data)
    _, problems = _check_lines(lines, None)
    if problems:
        raise LedgerValidationError(problems)
    return _line_sha256(lines[-1])


class Ledger:
    """Append under a file lock. An audit also holds a run-wide directory lock."""

    def __init__(self, path: str | Path, *, directory: int | None = None):
        self.path = Path(path).absolute()
        self.directory = directory
        if directory is None:
            try:
                _tail(_contents(self.path))
            except FileNotFoundError:
                pass
        else:
            with _locked_file(directory, self.path.name, writing=True) as fh:
                _tail(fh.read())

    def append(self, record: dict) -> dict:
        if self.directory is None:
            with output_directory(self.path.parent, create=True) as directory:
                fcntl.flock(directory, fcntl.LOCK_EX)
                return self._append(directory, record)
        return self._append(self.directory, record)

    def _append(self, directory: int, record: dict) -> dict:
        _check_identity(directory, self.path.parent)
        with _locked_file(directory, self.path.name, writing=True) as fh:
            rec = dict(record, schema_version=SCHEMA_VERSION, prev_sha256=_tail(fh.read()))
            problems = _check_record(rec, "new record", None)
            if problems:
                raise LedgerValidationError(problems)
            line = json.dumps(rec, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            fh.write(line.encode("utf-8") + b"\n")
            fh.flush()
            os.fsync(fh.fileno())
            os.fsync(directory)
        return rec


def read(path: str | Path) -> list[dict]:
    """Read every record. Raises LedgerError on unparsable lines."""
    out = []
    try:
        lines = _lines(_contents(Path(path)))
    except FileNotFoundError:
        return []
    for n, line in enumerate(lines, 1):
        try:
            obj = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            raise LedgerError(f"line {n}: not valid JSON") from None
        if not isinstance(obj, dict):
            raise LedgerError(f"line {n}: not a JSON object")
        out.append(obj)
    return out


def file_sha256(path: str | Path) -> str:
    return hashlib.sha256(_contents(Path(path))).hexdigest()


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
    for field in ("configured_routes", "waived_routes", "required_routes"):
        names = rec[field]
        if (not isinstance(names, list) or not all(isinstance(n, str) and n for n in names)
                or len(names) != len(set(names))):
            return [f"{where}: invalid {field}"]
    for field in ("run_id", "claim_id", "claim", "proposed_by", "timestamp", "final_reason"):
        if not isinstance(rec[field], str) or not rec[field]:
            return [f"{where}: invalid {field}"]
    if not set(rec["waived_routes"]) <= set(configured):
        problems.append(f"{where}: unknown waived route")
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
    if not problems and sorted(w["route"] for w in waivers) != sorted(rec["waived_routes"]):
        problems.append(f"{where}: waived_routes does not match waivers")

    arb = rec["arbiter"]
    if arb is not None:
        if not isinstance(arb, dict) or any(f not in arb for f in ARBITER_FIELDS):
            problems.append(f"{where}: arbiter record incomplete")
            arb = None
        elif ((arb["exit_code"] is not None and type(arb["exit_code"]) is not int)
              or not isinstance(arb["timed_out"], bool)
              or not isinstance(arb["command"], list)
              or not all(isinstance(a, str) for a in arb["command"])):
            problems.append(f"{where}: malformed arbiter fields")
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
    try:
        lines = _lines(_contents(p))
    except FileNotFoundError:
        return [], [f"ledger not found: {p.name}"]
    except (LedgerError, OSError):
        return [], ["unsafe, unreadable or truncated ledger"]
    return _check_lines(lines, expected_routes)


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


def check_summary(path: str | Path) -> tuple[int | None, list[str]]:
    """Compare a ledger with the digest its last finished run stored in ``summary.json``.

    Returns ``(later, problems)``. ``later`` is the number of records written after that
    digest, by a run that did not finish, or None if no summary for this ledger is found.
    """
    p = Path(path)
    try:
        summary = json.loads(_contents(p.with_name(SUMMARY_FILENAME)))
        if summary.get("ledger", p.name) != p.name:
            return None, []
        digest = summary["ledger_sha256"]
        lines = _lines(_contents(p))
    except FileNotFoundError:
        return None, []
    except (OSError, ValueError, RecursionError, AttributeError, KeyError):
        return None, [f"unusable {SUMMARY_FILENAME}"]
    so_far = hashlib.sha256()
    for n, line in enumerate(lines, 1):
        so_far.update(line + b"\n")
        if so_far.hexdigest() == digest:
            return len(lines) - n, []
    return None, [f"records were removed or changed after the run (ledger_sha256 in {SUMMARY_FILENAME} does not match)"]


def validate(path: str | Path, expected_routes: Iterable[str] | None = None) -> list[dict]:
    """Validate the ledger; raise LedgerValidationError listing all problems, else return records."""
    records, problems = check(path, expected_routes)
    if problems:
        raise LedgerValidationError(problems)
    return records
