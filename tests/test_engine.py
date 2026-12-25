"""Engine-level tests pinning the audit rules (parallelism, MISSING, quorum gate, waivers)."""

from __future__ import annotations

import json
import threading
import time

import pytest

from conftest import make_claims, make_config, mock_route, py_arbiter, verdict
from tana_audit_harness import ledger
from tana_audit_harness.adapters import RawReply
from tana_audit_harness.config import make_waiver, parse_config

ROUTES3 = ["a", "b", "c"]


def all_mock(defaults: dict, **kw):
    return make_config([mock_route(n, default=d, model=f"model-{n}") for n, d in defaults.items()], **kw)


def run(cfg, claims, tmp_path, callables=None):
    from tana_audit_harness.engine import run_audit

    return run_audit(cfg, claims, tmp_path, callables=callables)


# --------------------------------------------------------------------------- rule 1: parallel + MISSING


@pytest.mark.parametrize("reasoning", [r"\ud800", r"\Rightarrow \ud800"])
def test_a_reply_with_half_a_surrogate_pair_can_be_recorded(tmp_path, reasoning):
    reply = '{"verdict": "HOLDS", "confidence": "high", "model": "m\\udfff", "reasoning": "' + reasoning + '"}'
    cfg = make_config([mock_route(n) for n in ROUTES3])
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path, callables={n: lambda p, c: reply for n in ROUTES3})
    assert res.status == "CONVERGED"
    answer = json.loads(res.ledger_path.read_text(encoding="utf-8"))["route_verdicts"][ROUTES3[0]]
    assert answer["model"] == "m?" and answer["reasoning"] == reasoning.replace(r"\ud800", "?")


def test_routes_are_queried_concurrently(tmp_path):
    barrier = threading.Barrier(3, timeout=5)

    def fn(prompt, claim):
        barrier.wait()  # raises unless all three routes get here at the same time
        return verdict()

    cfg = make_config([mock_route(n, timeout_s=30) for n in ROUTES3])
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path, callables={n: fn for n in ROUTES3})
    assert res.status == "CONVERGED"


def test_route_exception_becomes_missing_not_dropped(tmp_path):
    def boom(prompt, claim):
        raise RuntimeError("upstream exploded")

    cfg = make_config([mock_route(n) for n in ROUTES3])
    res = run(
        cfg,
        make_claims({"id": "c1", "claim": "x"}),
        tmp_path,
        callables={"a": lambda p, c: verdict(), "b": lambda p, c: verdict(), "c": boom},
    )
    rv = res.records[0]["route_verdicts"]
    assert set(rv) == set(ROUTES3)
    assert rv["c"]["verdict"] == "MISSING"
    assert rv["c"]["error"] == "RuntimeError: upstream exploded"
    assert rv["c"]["confidence"] is None
    assert res.records[0]["final_verdict"] == "INCOMPLETE"
    assert res.status == "INCOMPLETE" and res.exit_code == 3


def test_route_baseexception_like_systemexit_is_missing(tmp_path):
    def bye(prompt, claim):
        raise SystemExit(9)

    cfg = make_config([mock_route(n) for n in ROUTES3])
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path,
              callables={"a": lambda p, c: verdict(), "b": lambda p, c: verdict(), "c": bye})
    assert res.records[0]["route_verdicts"]["c"]["verdict"] == "MISSING"
    assert res.status == "INCOMPLETE"


def test_route_timeout_becomes_missing_and_does_not_block_others(tmp_path):
    def slow(prompt, claim):
        time.sleep(3)
        return verdict()

    cfg = make_config([mock_route("a"), mock_route("b"), mock_route("c", timeout_s=0.3)])
    t0 = time.monotonic()
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path,
              callables={"a": lambda p, c: verdict(), "b": lambda p, c: verdict(), "c": slow})
    assert time.monotonic() - t0 < 2.0
    rv = res.records[0]["route_verdicts"]["c"]
    assert rv["verdict"] == "MISSING" and "timeout" in rv["error"]
    assert res.status == "INCOMPLETE"


def test_scripted_delay_timeout(tmp_path):
    cfg = make_config([
        mock_route("a", default=verdict()),
        mock_route("b", default={**verdict(), "delay_s": 2}, timeout_s=0.2),
    ])
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path)
    assert res.records[0]["route_verdicts"]["b"]["verdict"] == "MISSING"


def test_invalid_reply_is_missing_never_holds(tmp_path):
    cfg = make_config([mock_route(n) for n in ROUTES3])
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path, callables={
        "a": lambda p, c: verdict(),
        "b": lambda p, c: "looks fine to me!",
        "c": lambda p, c: 12345,
    })
    rv = res.records[0]["route_verdicts"]
    assert rv["b"]["verdict"] == "MISSING" and rv["b"]["error"].startswith("InvalidResponse: invalid_response")
    assert rv["c"]["verdict"] == "MISSING"
    assert res.records[0]["final_verdict"] == "INCOMPLETE"


# --------------------------------------------------------------------------- rule 3: ledger content


def test_ledger_has_every_route_for_every_claim(tmp_path):
    cfg = make_config([
        mock_route("a", default=verdict()),
        mock_route("b", script={"c2": {"error": "down"}}, default=verdict()),
        mock_route("c", script={"c1": {"raw": "nope"}}, default=verdict()),
    ])
    claims = make_claims(*({"id": f"c{i}", "claim": f"claim {i}", "proposed_by": "a"} for i in range(1, 5)))
    res = run(cfg, claims, tmp_path)
    recs = ledger.validate(tmp_path / "verdicts.jsonl", ROUTES3)
    assert len(recs) == 4
    for rec in recs:
        assert set(rec["route_verdicts"]) == set(ROUTES3)
        assert rec["schema_version"] == 1
        assert rec["run_id"] == res.summary["run_id"]
        assert rec["proposed_by"] == "a"
        for rv in rec["route_verdicts"].values():
            for f in ("verdict", "confidence", "reasoning", "error", "latency_s", "model"):
                assert f in rv
    assert recs[0]["route_verdicts"]["c"]["verdict"] == "MISSING"
    assert recs[1]["route_verdicts"]["b"]["verdict"] == "MISSING"


def test_ledger_is_append_only_across_runs(tmp_path):
    cfg = all_mock({n: verdict() for n in ROUTES3})
    claims = make_claims({"id": "c1", "claim": "x"})
    r1 = run(cfg, claims, tmp_path)
    r2 = run(cfg, claims, tmp_path)
    recs = ledger.validate(tmp_path / "verdicts.jsonl")
    assert [r["run_id"] for r in recs] == [r1.summary["run_id"], r2.summary["run_id"]]


# --------------------------------------------------------------------------- rule 4: arbiter


def test_arbiter_settles_disagreement(tmp_path):
    cfg = all_mock({"a": verdict("HOLDS"), "b": verdict("REFUTED"), "c": verdict("UNSURE", "low")})
    claims = make_claims({"id": "c1", "claim": "x", "arbiter": py_arbiter("raise SystemExit(0)")})
    res = run(cfg, claims, tmp_path)
    rec = res.records[0]
    assert rec["final_verdict"] == "HOLDS"
    assert rec["arbiter"]["exit_code"] == 0 and rec["arbiter"]["status"] == "HOLDS"
    assert rec["arbiter_overruled_majority"] is False
    assert res.status == "CONVERGED"


def test_arbiter_overrules_unanimous_majority(tmp_path):
    cfg = all_mock({n: verdict("HOLDS", "high") for n in ROUTES3})
    claims = make_claims({"id": "c1", "claim": "0.1+0.2==0.3",
                          "arbiter": py_arbiter("import sys; sys.exit(0 if 0.1 + 0.2 == 0.3 else 1)")})
    res = run(cfg, claims, tmp_path)
    rec = res.records[0]
    assert rec["final_verdict"] == "REFUTED"
    assert rec["model_majority"] == "HOLDS"
    assert rec["arbiter_overruled_majority"] is True
    assert "overruling model majority HOLDS" in rec["final_reason"]
    assert res.summary["arbiter_overrules"] == ["c1"]
    assert res.status == "CONVERGED"


@pytest.mark.parametrize("code", ["raise SystemExit(2)", "import os; os._exit(7)"])
def test_arbiter_other_exit_code_is_incomplete(tmp_path, code):
    cfg = all_mock({n: verdict() for n in ROUTES3})
    res = run(cfg, make_claims({"id": "c1", "claim": "x", "arbiter": py_arbiter(code)}), tmp_path)
    rec = res.records[0]
    assert rec["arbiter"]["status"] == "MISSING"
    assert rec["final_verdict"] == "INCOMPLETE"
    assert res.status == "INCOMPLETE" and res.summary["missing_arbiter"] == 1


def test_arbiter_timeout_is_incomplete(tmp_path):
    cfg = all_mock({n: verdict() for n in ROUTES3})
    claims = make_claims({"id": "c1", "claim": "x", "arbiter": py_arbiter("import time; time.sleep(10)", 0.3)})
    res = run(cfg, claims, tmp_path)
    arb = res.records[0]["arbiter"]
    assert arb["timed_out"] is True and arb["exit_code"] is None and arb["status"] == "MISSING"
    assert res.records[0]["final_verdict"] == "INCOMPLETE"
    assert res.exit_code == 3


def test_arbiter_does_not_rescue_missing_route(tmp_path):
    cfg = make_config([mock_route("a", default=verdict()), mock_route("b", default={"error": "down"}),
                       mock_route("c", default=verdict())])
    res = run(cfg, make_claims({"id": "c1", "claim": "x", "arbiter": py_arbiter("raise SystemExit(0)")}), tmp_path)
    assert res.records[0]["final_verdict"] == "INCOMPLETE"
    assert res.records[0]["arbiter"]["status"] == "HOLDS"  # still recorded


# --------------------------------------------------------------------------- rule 5/6: verdicts + quorum gate


def test_unanimous_holds_converges(tmp_path):
    res = run(all_mock({n: verdict() for n in ROUTES3}), make_claims({"id": "c1", "claim": "x"}), tmp_path)
    assert res.records[0]["final_verdict"] == "HOLDS"
    assert res.status == "CONVERGED" and res.exit_code == 0
    assert res.summary["waived"] == []


def test_disagreement_without_arbiter_is_disputed(tmp_path):
    cfg = all_mock({"a": verdict("HOLDS"), "b": verdict("HOLDS"), "c": verdict("REFUTED")})
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path)
    assert res.records[0]["final_verdict"] == "DISPUTED"
    assert res.status == "DISPUTED" and res.exit_code == 2
    assert res.summary["n_disputed_claims"] == 1 and res.summary["disputed_claims"] == ["c1"]


def test_unsure_is_disputed(tmp_path):
    cfg = all_mock({"a": verdict(), "b": verdict(), "c": verdict("UNSURE", "low")})
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path)
    assert res.records[0]["final_verdict"] == "DISPUTED"


def test_refuted_requires_unanimity_and_high_confidence(tmp_path):
    cfg = all_mock({n: verdict("REFUTED", "medium") for n in ROUTES3})
    assert run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path / "1").records[0]["final_verdict"] == "DISPUTED"
    cfg = all_mock({"a": verdict("REFUTED", "high"), "b": verdict("REFUTED", "low"), "c": verdict("REFUTED", "low")})
    assert run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path / "2").records[0]["final_verdict"] == "REFUTED"


def test_incomplete_beats_disputed_and_reports_counts(tmp_path):
    cfg = make_config([
        mock_route("a", default=verdict()),
        mock_route("b", script={"c1": {"error": "x"}, "c2": {"error": "y"}}, default=verdict("REFUTED")),
        mock_route("c", script={"c1": {"error": "z"}}, default=verdict()),
    ])
    claims = make_claims({"id": "c1", "claim": "1"}, {"id": "c2", "claim": "2"}, {"id": "c3", "claim": "3"})
    res = run(cfg, claims, tmp_path)
    s = res.summary
    assert s["status"] == "INCOMPLETE" and s["exit_code"] == 3
    assert s["missing_routes"] == {"a": 0, "b": 2, "c": 1}
    assert s["n_incomplete_claims"] == 2 and s["incomplete_claims"] == ["c1", "c2"]
    assert s["n_disputed_claims"] == 1
    assert s["verdict_counts"] == {"HOLDS": 0, "REFUTED": 0, "DISPUTED": 1, "INCOMPLETE": 2}


def test_optional_route_failure_does_not_block(tmp_path):
    cfg = make_config([
        mock_route("a", default=verdict()),
        mock_route("b", default=verdict()),
        mock_route("opt", default={"error": "down"}, required=False),
    ])
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path)
    assert res.records[0]["route_verdicts"]["opt"]["verdict"] == "MISSING"  # still recorded
    assert res.status == "CONVERGED"
    assert res.summary["missing_routes"]["opt"] == 1


# --------------------------------------------------------------------------- waivers


def failing_c_config(waivers=None):
    return make_config(
        [mock_route("a", default=verdict()), mock_route("b", default=verdict()),
         mock_route("c", default={"error": "provider outage"})],
        waivers=waivers,
    )


def test_waiver_gives_converged_with_waivers_and_is_recorded(tmp_path):
    w = {"route": "c", "reason": "provider outage", "approved_by": "reviewer-1"}
    res = run(failing_c_config([w]), make_claims({"id": "c1", "claim": "x"}), tmp_path)
    assert res.status == "CONVERGED_WITH_WAIVERS" and res.exit_code == 0
    assert res.summary["waived"] == [w]
    rec = ledger.read(tmp_path / "verdicts.jsonl")[0]
    assert rec["waivers"] == [w] and rec["waived_routes"] == ["c"]
    assert rec["route_verdicts"]["c"]["verdict"] == "MISSING"  # still recorded, not hidden
    assert rec["final_verdict"] == "HOLDS"
    on_disk = json.loads((tmp_path / "summary.json").read_text())
    assert on_disk["status"] == "CONVERGED_WITH_WAIVERS" and on_disk["waived"] == [w]


def test_waiver_never_reports_plain_converged(tmp_path):
    # Even if the waived route answered fine, the run is CONVERGED_WITH_WAIVERS.
    cfg = all_mock({n: verdict() for n in ROUTES3},
                   waivers=[{"route": "c", "reason": "flaky", "approved_by": "r"}])
    assert run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path).status == "CONVERGED_WITH_WAIVERS"


def test_cannot_waive_below_two_routes(tmp_path):
    cfg = make_config(
        [mock_route("a", default=verdict()), mock_route("b", default={"error": "down"})],
        waivers=[{"route": "b", "reason": "down", "approved_by": "r"}],
    )
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path)
    assert res.records[0]["final_verdict"] == "INCOMPLETE"
    assert "minimum of 2" in res.records[0]["final_reason"]
    assert res.status == "INCOMPLETE" and res.exit_code == 3


def test_cannot_waive_two_of_three(tmp_path):
    cfg = make_config(
        [mock_route("a", default=verdict()), mock_route("b", default={"error": "down"}),
         mock_route("c", default={"error": "down"})],
        waivers=[{"route": "b", "reason": "down", "approved_by": "r"},
                 {"route": "c", "reason": "down", "approved_by": "r"}],
    )
    assert run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path).status == "INCOMPLETE"


def test_extra_waiver_via_api(tmp_path):
    cfg = parse_config(
        {"routes": [mock_route("a", default=verdict()), mock_route("b", default=verdict()),
                    mock_route("c", default={"error": "down"})]},
        extra_waivers=[make_waiver("c", "outage", "cli-operator")],
    )
    assert run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path).status == "CONVERGED_WITH_WAIVERS"


# --------------------------------------------------------------------------- rule 8: summary


def test_summary_records_models_and_times(tmp_path):
    cfg = make_config([mock_route("a"), mock_route("b", model="model-b"), mock_route("c", model="model-c")])
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path, callables={
        "a": lambda p, c: RawReply(text=json.dumps(verdict()), model="model-a-v2"),
        "b": lambda p, c: {**verdict(), "_model": "model-b-small"},  # silent fallback
        "c": lambda p, c: verdict(),
    })
    s = json.loads((tmp_path / "summary.json").read_text())
    routes = {r["name"]: r for r in s["routes"]}
    assert routes["a"]["reported_models"] == ["model-a-v2"] and routes["a"]["model_mismatch"] is False
    assert routes["b"]["reported_models"] == ["model-b-small"] and routes["b"]["model_mismatch"] is True
    assert routes["c"]["reported_models"] == ["model-c"] and routes["c"]["model_sources"] == {"model-c": "config"}
    assert s["model_mismatch_routes"] == ["b"]
    assert s["started_at"] <= s["ended_at"]
    assert s["started_at"].endswith("Z")
    assert s["ledger_sha256"] == ledger.file_sha256(tmp_path / "verdicts.jsonl")
    assert res.summary == s


def test_secret_in_reasoning_is_redacted(tmp_path, fake_key):
    cfg = make_config([
        {**mock_route("a"), "api_key_env": "TANA_TEST_KEY"},
        mock_route("b", default=verdict()),
    ])
    res = run(cfg, make_claims({"id": "c1", "claim": "x"}), tmp_path, callables={
        "a": lambda p, c: verdict(r=f"my key is {fake_key}"),
    })
    assert fake_key not in (tmp_path / "verdicts.jsonl").read_text()
    assert res.records[0]["route_verdicts"]["a"]["reasoning"] == "my key is [REDACTED]"
