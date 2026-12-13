"""Computable arbiter: ground truth beats model authority.

Convention: exit 0 -> the claim HOLDS; exit 1 -> the claim is REFUTED; any
other exit code, a timeout or a spawn failure -> the arbiter itself is MISSING
(and the claim becomes INCOMPLETE). Output is never interpreted, only hashed.
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
import time

from .config import ArbiterSpec
from .constants import PYTHON_PLACEHOLDER


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolve_argv(argv: list[str]) -> list[str]:
    """Replace the exact token ``{python}`` with the running interpreter."""
    return [sys.executable if a == PYTHON_PLACEHOLDER else a for a in argv]


def run_arbiter(spec: ArbiterSpec) -> dict:
    """Run the arbiter command and return its ledger record.

    The recorded ``command`` is the argv as written in the claim (placeholders
    unresolved) so ledgers stay portable and free of local paths.
    """
    argv = resolve_argv(spec.argv)
    record: dict = {
        "command": list(spec.argv),
        "exit_code": None,
        "timed_out": False,
        "stdout_sha256": None,
        "stderr_sha256": None,
        "duration_s": 0.0,
        "status": "MISSING",
        "error": None,
    }
    t0 = time.monotonic()
    try:
        proc = subprocess.run(  # noqa: S603 (argv list, shell=False)
            argv,
            capture_output=True,
            timeout=spec.timeout_s,
            shell=False,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        record["timed_out"] = True
        record["stdout_sha256"] = sha256_hex(exc.stdout or b"")
        record["stderr_sha256"] = sha256_hex(exc.stderr or b"")
        record["error"] = f"timeout: arbiter did not finish within {spec.timeout_s}s"
    except OSError as exc:
        record["error"] = f"spawn_error: {type(exc).__name__}: {exc.strerror or exc}"
    else:
        record["exit_code"] = proc.returncode
        record["stdout_sha256"] = sha256_hex(proc.stdout)
        record["stderr_sha256"] = sha256_hex(proc.stderr)
        if proc.returncode == 0:
            record["status"] = "HOLDS"
        elif proc.returncode == 1:
            record["status"] = "REFUTED"
        else:
            record["error"] = f"arbiter_error: exit code {proc.returncode} (expected 0 or 1)"
    record["duration_s"] = round(time.monotonic() - t0, 4)
    return record
