"""Command line interface: ``tana-audit run | verify-ledger | demo``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .config import ConfigError, load_claims, load_config, parse_waiver_arg
from .constants import EXIT_LEDGER_INVALID, EXIT_USAGE, LEDGER_FILENAME
from .engine import run_audit
from .ledger import LedgerError, check, check_summary
from .process import stop_like_ctrl_c


class _Parser(argparse.ArgumentParser):
    """argparse exits with 2 on usage errors, which would collide with DISPUTED."""

    def error(self, message: str):  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


def _build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="tana-audit",
        description="Triangulated adversarial audit: multi-model verdicts, computable arbiter, "
        "append-only ledger and a quorum gate.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", parser_class=_Parser)

    run = sub.add_parser("run", help="run an audit")
    run.add_argument("--config", required=True, help="audit config JSON")
    run.add_argument("--claims", required=True, help="claims JSONL")
    run.add_argument("--out", required=True, help="output directory (verdicts.jsonl, summary.json)")
    run.add_argument(
        "--waive",
        action="append",
        default=[],
        metavar="ROUTE=REASON",
        help="explicitly waive a route (repeatable); recorded in ledger and summary",
    )
    run.add_argument(
        "--approved-by",
        default="cli-operator",
        help="who approved the --waive waivers (recorded; default: cli-operator)",
    )
    run.add_argument("--json", action="store_true", help="print summary.json to stdout")

    ver = sub.add_parser("verify-ledger", help="validate a verdicts.jsonl ledger")
    ver.add_argument("path", help="ledger file, or a run directory containing verdicts.jsonl")
    ver.add_argument(
        "--routes", default=None, help="comma-separated routes every record must contain"
    )

    demo = sub.add_parser("demo", help="run the fully offline demo")
    demo.add_argument("--out", default=None, help="output directory (default: a new temp dir)")
    return p


def _cmd_run(args) -> int:
    try:
        waivers = [parse_waiver_arg(w, args.approved_by) for w in args.waive]
        config = load_config(args.config, extra_waivers=waivers)
        claims = load_claims(args.claims, config.arbiter_timeout_s)
    except ConfigError as exc:
        print(f"tana-audit: config error: {exc}", file=sys.stderr)
        return EXIT_USAGE

    def show(rec: dict) -> None:
        if args.json:
            return
        votes = " ".join(f"{n}={rv['verdict']}" for n, rv in rec["route_verdicts"].items())
        arb = rec["arbiter"]
        arb_txt = f" arbiter={arb['status']}" if arb else ""
        print(f"{rec['claim_id']}: {votes}{arb_txt} -> {rec['final_verdict']} ({rec['final_reason']})")

    with stop_like_ctrl_c():
        result = run_audit(config, claims, args.out, on_record=show)
    s = result.summary
    if args.json:
        print(json.dumps(s, indent=2, ensure_ascii=False))
    else:
        print(
            f"status={s['status']} exit_code={s['exit_code']} claims={s['n_claims']} "
            f"incomplete={s['n_incomplete_claims']} disputed={s['n_disputed_claims']} "
            f"missing_routes={s['missing_routes']} missing_arbiter={s['missing_arbiter']}"
        )
        if s["waived"]:
            print(f"waived={[w['route'] for w in s['waived']]}")
        if s["model_mismatch_routes"]:
            print(f"WARNING: routes reported a model other than configured: {s['model_mismatch_routes']}")
        print(f"ledger={result.ledger_path} summary={result.summary_path}")
    return result.exit_code


def _cmd_verify(args) -> int:
    path = Path(args.path)
    if path.is_dir():
        path = path / LEDGER_FILENAME
    routes = [r for r in args.routes.split(",") if r] if args.routes else None
    records, problems = check(path, routes)
    later = None
    if not problems:
        later, problems = check_summary(path)
    if problems:
        print(f"INVALID ledger: {len(problems)} problem(s)")
        for prob in problems:
            print(f"  - {prob}")
        return EXIT_LEDGER_INVALID
    incomplete = [r["claim_id"] for r in records if r["final_verdict"] == "INCOMPLETE"]
    disputed = [r["claim_id"] for r in records if r["final_verdict"] == "DISPUTED"]
    runs = sorted({r["run_id"] for r in records})
    print(
        f"ledger OK: {len(records)} record(s), {len(runs)} run(s), "
        f"incomplete={len(incomplete)} disputed={len(disputed)}"
    )
    if later is None:
        print("note: no summary.json next to this ledger, so records removed from its end would go unnoticed")
    elif later:
        print(f"{later} record(s) after the last finished run: a later run did not finish")
    if incomplete:
        print(f"INCOMPLETE claims (not waived): {incomplete}")
    return 3 if incomplete or later else 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return _execute(parser, args)
    except (LedgerError, OSError) as exc:
        print(f"tana-audit: unsafe or invalid audit output ({type(exc).__name__})", file=sys.stderr)
        return EXIT_LEDGER_INVALID


def _execute(parser, args) -> int:
    if args.command == "run":
        return _cmd_run(args)
    if args.command == "verify-ledger":
        return _cmd_verify(args)
    if args.command == "demo":
        from .demo import run_demo

        return run_demo(args.out)
    parser.print_help(sys.stderr)
    return EXIT_USAGE

