from __future__ import annotations

import hashlib
import sys

import pytest

from tana_audit_harness.arbiter import resolve_argv, run_arbiter
from tana_audit_harness.config import ArbiterSpec
from tana_audit_harness.quorum import decide_claim, model_majority, run_status


def rv(v, c="high"):
    return {"verdict": v, "confidence": None if v == "MISSING" else c}


R3 = ["a", "b", "c"]


@pytest.mark.parametrize(
    "votes,expected",
    [
        (("HOLDS", "HOLDS", "HOLDS"), "HOLDS"),
        (("REFUTED", "REFUTED", "REFUTED"), "REFUTED"),
        (("HOLDS", "HOLDS", "REFUTED"), "DISPUTED"),
        (("HOLDS", "HOLDS", "UNSURE"), "DISPUTED"),
        (("UNSURE", "UNSURE", "UNSURE"), "DISPUTED"),
        (("HOLDS", "HOLDS", "MISSING"), "INCOMPLETE"),
        (("REFUTED", "UNSURE", "MISSING"), "INCOMPLETE"),
        (("MISSING", "MISSING", "MISSING"), "INCOMPLETE"),
    ],
)
def test_decision_table_without_arbiter(votes, expected):
    d = decide_claim({r: rv(v) for r, v in zip(R3, votes)}, R3, [], None)
    assert d.final_verdict == expected


def test_refuted_without_high_confidence_is_disputed():
    rvs = {r: rv("REFUTED", "medium") for r in R3}
    assert decide_claim(rvs, R3, [], None).final_verdict == "DISPUTED"
    rvs["b"] = rv("REFUTED", "high")
    assert decide_claim(rvs, R3, [], None).final_verdict == "REFUTED"


def test_absent_route_is_treated_as_missing():
    d = decide_claim({"a": rv("HOLDS"), "b": rv("HOLDS")}, R3, [], None)
    assert d.final_verdict == "INCOMPLETE" and "c" in d.final_reason


def test_waiver_excludes_route_but_keeps_min_quorum():
    rvs = {"a": rv("HOLDS"), "b": rv("HOLDS"), "c": rv("MISSING")}
    assert decide_claim(rvs, R3, ["c"], None).final_verdict == "HOLDS"
    assert decide_claim(rvs, R3, ["b", "c"], None).final_verdict == "INCOMPLETE"


def test_waived_route_dissent_is_ignored():
    rvs = {"a": rv("HOLDS"), "b": rv("HOLDS"), "c": rv("REFUTED")}
    assert decide_claim(rvs, R3, ["c"], None).final_verdict == "HOLDS"


@pytest.mark.parametrize("status", ["HOLDS", "REFUTED"])
def test_arbiter_decides_regardless_of_votes(status):
    for votes in (("HOLDS",) * 3, ("REFUTED",) * 3, ("HOLDS", "REFUTED", "UNSURE")):
        d = decide_claim({r: rv(v) for r, v in zip(R3, votes)}, R3, [], {"status": status})
        assert d.final_verdict == status


def test_arbiter_overrule_flag():
    rvs = {r: rv("HOLDS") for r in R3}
    d = decide_claim(rvs, R3, [], {"status": "REFUTED"})
    assert d.arbiter_overruled_majority and d.model_majority == "HOLDS"
    d = decide_claim(rvs, R3, [], {"status": "HOLDS"})
    assert not d.arbiter_overruled_majority
    split = {"a": rv("HOLDS"), "b": rv("REFUTED"), "c": rv("UNSURE")}
    d = decide_claim(split, R3, [], {"status": "REFUTED"})
    assert d.model_majority is None and not d.arbiter_overruled_majority


def test_missing_arbiter_is_incomplete():
    rvs = {r: rv("HOLDS") for r in R3}
    d = decide_claim(rvs, R3, [], {"status": "MISSING", "error": "timeout"})
    assert d.final_verdict == "INCOMPLETE" and "arbiter missing" in d.final_reason


def test_model_majority():
    assert model_majority(["HOLDS", "HOLDS", "REFUTED"]) == "HOLDS"
    assert model_majority(["HOLDS", "UNSURE"]) is None
    assert model_majority(["HOLDS", "REFUTED"]) is None
    assert model_majority([]) is None


def test_run_status():
    assert run_status(["HOLDS", "REFUTED"], []) == "CONVERGED"
    assert run_status(["HOLDS", "REFUTED"], [object()]) == "CONVERGED_WITH_WAIVERS"
    assert run_status(["HOLDS", "DISPUTED"], []) == "DISPUTED"
    assert run_status(["DISPUTED", "INCOMPLETE"], []) == "INCOMPLETE"
    assert run_status([], []) == "INCOMPLETE"


# --------------------------------------------------------------------------- arbiter runner


def py(code, timeout=30):
    return ArbiterSpec(argv=["{python}", "-c", code], timeout_s=timeout)


def test_arbiter_exit0_holds_and_hashes_output():
    res = run_arbiter(py("import sys; sys.stdout.write('hello'); sys.stderr.write('warn')"))
    assert res["status"] == "HOLDS" and res["exit_code"] == 0 and res["timed_out"] is False
    assert res["stdout_sha256"] == hashlib.sha256(b"hello").hexdigest()
    assert res["stderr_sha256"] == hashlib.sha256(b"warn").hexdigest()
    assert res["command"][0] == "{python}"  # placeholder recorded, no local paths
    assert res["duration_s"] >= 0


def test_arbiter_exit1_refuted():
    res = run_arbiter(py("raise SystemExit(1)"))
    assert res["status"] == "REFUTED" and res["exit_code"] == 1 and res["error"] is None


def test_arbiter_exit2_missing():
    res = run_arbiter(py("raise SystemExit(2)"))
    assert res["status"] == "MISSING" and res["exit_code"] == 2 and "exit code 2" in res["error"]


def test_arbiter_timeout_missing():
    res = run_arbiter(py("import time; time.sleep(10)", timeout=0.3))
    assert res["status"] == "MISSING" and res["timed_out"] is True and res["exit_code"] is None
    assert res["duration_s"] < 5


def test_arbiter_spawn_failure_missing(tmp_path):
    res = run_arbiter(ArbiterSpec(argv=[str(tmp_path / "nope")], timeout_s=5))
    assert res["status"] == "MISSING" and "spawn_error" in res["error"]


def test_arbiter_no_shell(tmp_path):
    marker = tmp_path / "marker"
    res = run_arbiter(ArbiterSpec(argv=["{python}", "-c", "pass", f"; touch {marker}"], timeout_s=10))
    assert res["status"] == "HOLDS" and not marker.exists()


def test_resolve_argv_only_exact_placeholder():
    assert resolve_argv(["{python}", "x{python}"]) == [sys.executable, "x{python}"]
