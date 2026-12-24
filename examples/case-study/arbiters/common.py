"""Shared by the arbiters in this folder.

    python arbiters/math_claims.py m01              decide claim m01
    python arbiters/math_claims.py m01 --opposite   decide a variant with the other answer

Exit 0 means the claim holds, 1 means it is refuted, 3 means the arbiter could not decide.
Python also exits with 1 when an exception is not caught, and the harness would read that as
REFUTED. So every exception is caught here and becomes exit 3.
"""

from __future__ import annotations

import sys
import traceback
from typing import Callable

ARBITERS: dict[str, tuple[Callable, dict]] = {}


def arbiter(claim_id: str, **opposite):
    """Register a check that returns ``(holds, evidence)``.

    ``opposite`` holds arguments for which the same check must give the other answer. The
    self-test runs both, so a check that always says yes or always says no is noticed.
    """

    def register(check: Callable) -> Callable:
        ARBITERS[claim_id] = (check, opposite)
        return check

    return register


def same(*results):
    """Return the common value of independent calculations, or fail if they differ."""
    if any(r != results[0] for r in results):
        raise RuntimeError(f"independent calculations disagree: {results}")
    return results[0]


def decide(claim_id: str, opposite: bool = False) -> tuple[bool, str]:
    check, arguments = ARBITERS[claim_id]
    holds, evidence = check(**(arguments if opposite else {}))
    return bool(holds), evidence


def main() -> int:
    try:
        holds, evidence = decide(sys.argv[1], sys.argv[2:] == ["--opposite"])
    except Exception:
        traceback.print_exc()
        return 3
    print(evidence)
    return 0 if holds else 1
