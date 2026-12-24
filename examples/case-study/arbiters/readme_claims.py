"""Arbiters for claims r01 to r08: statements about code in the author's public repositories.

They run the excerpts in ../sources, which are the same text the models get as context.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import math
import sys
import types
from pathlib import Path

from common import arbiter, main, same

NOW = datetime.datetime(2026, 4, 15, 10, 0, tzinfo=datetime.timezone.utc)


def load(name):
    """Run one excerpt as a module of its own."""
    module = types.ModuleType(f"excerpt_{name}")
    sys.modules[module.__name__] = module  # dataclasses look their module up here
    text = (Path(__file__).parent.parent / "sources" / f"{name}.py").read_text(encoding="utf-8")
    exec(compile(text, f"{name}.py", "exec"), module.__dict__)
    return module


@arbiter("r01", check={"__typename": "CheckRun", "name": "build", "status": "COMPLETED", "conclusion": "FAILURE"})
def failed_commit_status(check={"__typename": "StatusContext", "context": "ci/build", "state": "FAILURE"}):
    pull = {"repo": "o/r", "number": 1, "updatedAt": "2026-04-15T09:00:00Z", "statusCheckRollup": [check]}
    statuses = load("guardian").classify_pr(pull, now=NOW).statuses
    return "CI_FAILURE" in statuses, f"statuses: {statuses}"


@arbiter("r02", at_least=46)
def stale_at_the_threshold(at_least=45):
    classify = load("guardian").classify_pr

    def stale(**ago):
        updated = (NOW - datetime.timedelta(**ago)).isoformat()
        statuses = classify({"repo": "o/r", "number": 1, "updatedAt": updated}, stale_days=45, now=NOW).statuses
        return [s for s in statuses if s.startswith("STALE")]

    at, before = stale(days=at_least), stale(days=at_least - 1, hours=23)
    return at == [f"STALE_{at_least}D"] and before == [], f"{at} at {at_least} days, {before} an hour earlier"


@arbiter("r03", code="duplicate-label")
def one_job_with_one_log(code="duplicate-log-risk"):
    registry = load("registry_analyze")

    def codes(*jobs):
        rows = [registry.ScheduleEntry(label=label, source="launchd", stdout_path=out, stderr_path=err)
                for label, out, err in jobs]
        return [finding.code for finding in registry.analyze(rows)]

    if code not in codes(("a", "x.log", None), ("a", "x.log", None)):
        raise RuntimeError(f"two entries with the same label and log do not give {code}")
    one = codes(("a", "x.log", "x.log"))
    return code not in one, f"findings for a single job: {one}"


@arbiter("r04", above=0.85)
def ten_wins_to_none(above=0.9):
    router = load("router_skills")
    skill = router.fit_skills(["a", "b"], {"a": {"b": 10}})
    fitted = router.win_probability(skill["a"], skill["b"])
    # By symmetry b has skill -s, and s = 10 * (1 - P(a beats b)). Solve it by bisection.
    low, high = 0.0, 10.0
    for _ in range(100):
        s = (low + high) / 2
        if 10 * (1 - 1 / (1 + math.exp(-2 * s))) > s:
            low = s
        else:
            high = s
    probability = same(round(fitted, 9), round(1 / (1 + math.exp(-2 * low)), 9))
    return probability > above, f"P(a beats b) = {probability:.6f}"


@arbiter("r05", seconds=7200, claimed="every 120 minutes")
def cadence_in_minutes(seconds=5400, claimed="every 90 minutes"):
    text = load("registry_cadence").format_cadence(seconds)
    return text == claimed, f"{seconds} seconds: {text!r}"


@arbiter("r06", start_of_day="2026-04-15T23:59:00Z")
def dates_and_words(start_of_day="2026-04-15T00:00:00Z"):
    parse = load("catchup_dates").parse_when
    listed = [parse(text, NOW) for text in ("2026-04-15T17:00Z", "1h", "2d", "1w", "today", "tomorrow")]
    expected = ["2026-04-15T17:00:00Z", "2026-04-15T11:00:00Z", "2026-04-17T10:00:00Z",
                "2026-04-22T10:00:00Z", "2026-04-15T23:59:00Z", "2026-04-16T23:59:00Z"]
    plain = parse("2026-04-15", NOW)
    return listed == expected and plain == start_of_day, f"plain date: {plain}, today: {listed[4]}"


@arbiter("r07", removed=1)
def ledger_without_its_last_line(removed=-1):
    ledger = load("tana_ledger")
    lines, previous = [], "0" * 64
    for number in range(4):
        lines.append(json.dumps({"claim_id": f"c{number}", "prev_sha256": previous}).encode())
        previous = hashlib.sha256(lines[-1]).hexdigest()
    if ledger._check_lines(lines, None)[1]:
        raise RuntimeError("the complete ledger is not accepted")
    del lines[removed]
    problems = ledger._check_lines(lines, None)[1]
    return bool(problems), f"{len(problems)} problems reported"


@arbiter("r08", third="HOLDS")
def missing_route_with_an_arbiter(third="MISSING"):
    quorum = load("tana_quorum")
    votes = {"a": {"verdict": "HOLDS"}, "b": {"verdict": "HOLDS"}, "c": {"verdict": third}}
    decision = quorum.decide_claim(votes, ["a", "b", "c"], [], {"status": "HOLDS"})
    return decision.final_verdict == "INCOMPLETE", f"final verdict {decision.final_verdict}"


if __name__ == "__main__":
    sys.exit(main())
