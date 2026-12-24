# From https://github.com/zhouyi-xiaoxiao/tana-audit-harness
# at commit 2a1b75309ee0fddcff91cf8b9712e0c1c40fe8e6,
# src/tana_audit_harness/constants.py and src/tana_audit_harness/quorum.py. MIT License.
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Mapping

MIN_QUORUM = 2


@dataclass
class Decision:
    final_verdict: str
    final_reason: str
    model_majority: str | None
    arbiter_overruled_majority: bool


def model_majority(votes: list[str]) -> str | None:
    """HOLDS/REFUTED held by a strict majority of ``votes`` (UNSURE counts in the denominator)."""
    if not votes:
        return None
    counts = Counter(v for v in votes if v in ("HOLDS", "REFUTED"))
    for verdict, n in counts.items():
        if n * 2 > len(votes):
            return verdict
    return None


def decide_claim(
    route_verdicts: Mapping[str, Mapping],
    required_routes: Iterable[str],
    waived_routes: Iterable[str],
    arbiter: Mapping | None,
) -> Decision:
    """Decide the final verdict for one claim.

    ``arbiter`` is ``None`` when no arbiter was configured for the claim,
    otherwise the arbiter record (``status`` HOLDS/REFUTED/MISSING).
    """
    waived = set(waived_routes)
    effective = [r for r in required_routes if r not in waived]
    votes = {r: (route_verdicts.get(r) or {}).get("verdict", "MISSING") for r in effective}
    majority = model_majority([v for v in votes.values() if v != "MISSING"])

    missing = [r for r, v in votes.items() if v == "MISSING"]
    if missing:
        reason = f"required route(s) missing and not waived: {', '.join(missing)}"
        if arbiter is not None:
            reason += f"; arbiter status {arbiter.get('status')}"
        return Decision("INCOMPLETE", reason, majority, False)
    if len(effective) < MIN_QUORUM:
        return Decision(
            "INCOMPLETE",
            f"only {len(effective)} non-waived required route(s); a minimum of "
            f"{MIN_QUORUM} is always required",
            majority,
            False,
        )

    if arbiter is not None:
        status = arbiter.get("status")
        if status not in ("HOLDS", "REFUTED"):
            err = arbiter.get("error") or "no result"
            return Decision("INCOMPLETE", f"arbiter missing: {err}", majority, False)
        overruled = majority is not None and majority != status
        if overruled:
            reason = f"arbiter decided {status}, overruling model majority {majority}"
        else:
            reason = f"arbiter decided {status}"
        return Decision(status, reason, majority, overruled)

    distinct = set(votes.values())
    if "UNSURE" in distinct or len(distinct) > 1:
        tally = ", ".join(f"{r}={v}" for r, v in votes.items())
        return Decision("DISPUTED", f"routes disagree or are unsure ({tally}); needs an arbiter", majority, False)
    (only,) = distinct
    if only == "HOLDS":
        return Decision("HOLDS", "all required routes agree: HOLDS", majority, False)
    high = [r for r in effective if (route_verdicts[r] or {}).get("confidence") == "high"]
    if not high:
        return Decision(
            "DISPUTED",
            "all required routes say REFUTED but none with high confidence; needs an arbiter",
            majority,
            False,
        )
    return Decision("REFUTED", "all required routes agree: REFUTED (high confidence present)", majority, False)
