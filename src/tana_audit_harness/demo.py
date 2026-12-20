"""Fully offline demo: mock routes + real local arbiter commands.

The same data is shipped as ``examples/demo/audit.json`` and
``examples/demo/claims.jsonl`` (a test keeps them in sync).
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Callable

from .config import make_waiver, parse_claims, parse_config
from .constants import RUN_CONVERGED_WITH_WAIVERS, RUN_INCOMPLETE
from .engine import run_audit
from .ledger import check

H = {"verdict": "HOLDS", "confidence": "high"}
R = {"verdict": "REFUTED", "confidence": "high"}

DEMO_CONFIG: dict = {
    "description": "Offline demo: three scripted mock routes, no network.",
    "arbiter_timeout_s": 30,
    "routes": [
        {
            "name": "route-a",
            "type": "mock",
            "model": "model-a",
            "timeout_s": 5,
            "script": {
                "c1-agreed": {**H, "reasoning": "Basic arithmetic."},
                "c2-disagreement": {**H, "reasoning": "Gauss: n(n+1)/2 = 5050."},
                "c3-wrong-majority": {**H, "reasoning": "0.1 + 0.2 is 0.3."},
                "c4-route-failure": {**H, "reasoning": "sorted() is documented as stable."},
            },
        },
        {
            "name": "route-b",
            "type": "mock",
            "model": "model-b",
            "timeout_s": 5,
            "script": {
                # Reports a different model than configured: visible in summary.json.
                "c1-agreed": {**H, "reasoning": "Trivially true.", "model": "model-b-fallback"},
                "c2-disagreement": {**R, "reasoning": "I believe the sum is 5000."},
                "c3-wrong-majority": {**H, "reasoning": "Decimal intuition says yes."},
                "c4-route-failure": {**H, "reasoning": "Timsort is stable."},
            },
        },
        {
            "name": "route-c",
            "type": "mock",
            "model": "model-c",
            "timeout_s": 5,
            "script": {
                "c1-agreed": {**H, "reasoning": "2 + 2 = 4."},
                "c2-disagreement": {"verdict": "UNSURE", "confidence": "low", "reasoning": "Not sure."},
                "c3-wrong-majority": {**H, "reasoning": "Looks right."},
                "c4-route-failure": {"error": "simulated provider outage (HTTP 503)"},
            },
        },
    ],
}

DEMO_CLAIMS: list[dict] = [
    {
        "id": "c1-agreed",
        "claim": "2 + 2 equals 4.",
        "proposed_by": "route-a",
    },
    {
        "id": "c2-disagreement",
        "claim": "The sum of the integers 1..100 is 5050.",
        "proposed_by": "route-a",
        "arbiter": {
            "argv": ["{python}", "-c", "import sys; sys.exit(0 if sum(range(1, 101)) == 5050 else 1)"],
            "timeout_s": 30,
        },
    },
    {
        "id": "c3-wrong-majority",
        "claim": "In IEEE-754 double precision, 0.1 + 0.2 == 0.3 is true.",
        "proposed_by": "route-b",
        "arbiter": {
            "argv": ["{python}", "-c", "import sys; sys.exit(0 if 0.1 + 0.2 == 0.3 else 1)"],
            "timeout_s": 30,
        },
    },
    {
        "id": "c4-route-failure",
        "claim": "Python's built-in sorted() is a stable sort.",
        "proposed_by": "route-b",
    },
]

DEMO_WAIVER = {
    "route": "route-c",
    "reason": "route-c had a provider outage during the demo; two independent routes remain",
    "approved_by": "demo-operator",
}


def _print_run(title: str, result, emit: Callable[[str], None]) -> None:
    emit(f"== {title}")
    for rec in result.records:
        votes = " ".join(f"{n}={rv['verdict']}" for n, rv in rec["route_verdicts"].items())
        arb = rec["arbiter"]
        arb_txt = f" arbiter={arb['status']}(exit {arb['exit_code']})" if arb else ""
        over = " [arbiter overruled model majority]" if rec["arbiter_overruled_majority"] else ""
        emit(f"  {rec['claim_id']:<20} {votes}{arb_txt} -> {rec['final_verdict']}{over}")
    s = result.summary
    emit(
        f"  status={s['status']} exit_code={s['exit_code']} "
        f"n_incomplete_claims={s['n_incomplete_claims']} missing_routes={s['missing_routes']}"
    )
    if s["waived"]:
        emit(f"  waived={[w['route'] for w in s['waived']]}")
    if s["model_mismatch_routes"]:
        emit(f"  model_mismatch_routes={s['model_mismatch_routes']}")
    emit(f"  ledger: {result.ledger_path}")


def run_demo(out_dir: str | Path | None = None, emit: Callable[[str], None] = print) -> int:
    """Run the demo twice (without and with an explicit waiver).

    Returns 0 when the first run is INCOMPLETE, the waived run is
    CONVERGED_WITH_WAIVERS and both ledgers validate; otherwise 1.
    """
    base = (
        Path(out_dir)
        if out_dir
        else Path(tempfile.mkdtemp(prefix="tana-demo-", dir=Path(tempfile.gettempdir()).resolve()))
    )
    claims = parse_claims(DEMO_CLAIMS)

    cfg1 = parse_config(DEMO_CONFIG)
    r1 = run_audit(cfg1, claims, base / "run1-no-waiver")
    _print_run("run 1: no waiver (route-c fails on c4-route-failure)", r1, emit)

    waiver = make_waiver(**DEMO_WAIVER)
    cfg2 = parse_config(DEMO_CONFIG, extra_waivers=[waiver])
    r2 = run_audit(cfg2, claims, base / "run2-with-waiver")
    _print_run("run 2: explicit waiver for route-c", r2, emit)

    ok = r1.status == RUN_INCOMPLETE and r2.status == RUN_CONVERGED_WITH_WAIVERS
    for r in (r1, r2):
        _, problems = check(r.ledger_path, cfg1.route_names)
        if problems:
            ok = False
            emit(f"  ledger problems: {problems}")
    emit(f"demo {'OK' if ok else 'FAILED'}: run1={r1.status} run2={r2.status}")
    return 0 if ok else 1
