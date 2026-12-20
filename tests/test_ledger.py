from __future__ import annotations

import json
import os
from unittest import mock

import pytest

from conftest import make_claims, make_config, mock_route, py_arbiter, verdict
from tana_audit_harness import ledger
from tana_audit_harness.engine import run_audit
from tana_audit_harness.ledger import Ledger, LedgerError, LedgerValidationError


@pytest.fixture
def good_ledger(tmp_path):
    cfg = make_config([
        mock_route("a", default=verdict()),
        mock_route("b", script={"c3": {"error": "down"}}, default=verdict()),
        mock_route("c", default=verdict("HOLDS", "medium")),
    ])
    claims = make_claims(
        {"id": "c1", "claim": "one"},
        {"id": "c2", "claim": "two", "arbiter": py_arbiter("raise SystemExit(1)")},
        {"id": "c3", "claim": "three"},
    )
    run_audit(cfg, claims, tmp_path)
    return tmp_path / "verdicts.jsonl"


def lines(path):
    return path.read_text().splitlines()


def write_lines(path, ls):
    path.write_text("\n".join(ls) + "\n")


def test_valid_ledger_passes(good_ledger):
    recs = ledger.validate(good_ledger, ["a", "b", "c"])
    assert [r["final_verdict"] for r in recs] == ["HOLDS", "REFUTED", "INCOMPLETE"]


def test_hash_chain(good_ledger):
    recs = ledger.read(good_ledger)
    assert recs[0]["prev_sha256"] == "0" * 64
    import hashlib

    raw = lines(good_ledger)
    assert recs[1]["prev_sha256"] == hashlib.sha256(raw[0].encode()).hexdigest()


def test_append_uses_fsync(tmp_path, good_ledger):
    with mock.patch("tana_audit_harness.ledger.os.fsync", wraps=os.fsync) as fs:
        Ledger(tmp_path / "v.jsonl").append(ledger.read(good_ledger)[0])
    assert fs.called
    assert json.loads((tmp_path / "v.jsonl").read_text())["schema_version"] == 1


def test_rejects_record_missing_a_configured_route(good_ledger):
    ls = lines(good_ledger)
    rec = json.loads(ls[-1])
    del rec["route_verdicts"]["c"]
    ls[-1] = json.dumps(rec)
    write_lines(good_ledger, ls)
    with pytest.raises(LedgerValidationError) as ei:
        ledger.validate(good_ledger)
    assert any("absent from route_verdicts" in p for p in ei.value.problems)


def test_rejects_record_lacking_expected_route(good_ledger):
    with pytest.raises(LedgerValidationError, match="lacks expected route"):
        ledger.validate(good_ledger, ["a", "b", "c", "d"])


def test_rejects_tampered_final_verdict_on_last_line(good_ledger):
    ls = lines(good_ledger)
    rec = json.loads(ls[-1])
    assert rec["final_verdict"] == "INCOMPLETE"
    rec["final_verdict"] = "HOLDS"  # hide the incomplete claim
    ls[-1] = json.dumps(rec, sort_keys=True, separators=(",", ":"))
    write_lines(good_ledger, ls)
    with pytest.raises(LedgerValidationError, match="does not follow from the recorded evidence"):
        ledger.validate(good_ledger)


def test_rejects_missing_flipped_to_holds(good_ledger):
    ls = lines(good_ledger)
    rec = json.loads(ls[-1])
    rec["route_verdicts"]["b"].update(verdict="HOLDS", confidence="high", error=None)
    ls[-1] = json.dumps(rec)
    write_lines(good_ledger, ls)
    # Evidence and verdict now disagree (record still says INCOMPLETE).
    with pytest.raises(LedgerValidationError):
        ledger.validate(good_ledger)


def test_rejects_edit_of_earlier_line_via_hash_chain(good_ledger):
    ls = lines(good_ledger)
    rec = json.loads(ls[0])
    rec["claim"] = "something else entirely"
    ls[0] = json.dumps(rec, sort_keys=True, separators=(",", ":"))
    write_lines(good_ledger, ls)
    with pytest.raises(LedgerValidationError, match="hash chain broken"):
        ledger.validate(good_ledger)


def test_rejects_deleted_line(good_ledger):
    ls = lines(good_ledger)
    write_lines(good_ledger, [ls[0], ls[2]])
    with pytest.raises(LedgerValidationError, match="hash chain"):
        ledger.validate(good_ledger)


def test_rejects_arbiter_status_inconsistent_with_exit_code(good_ledger):
    ls = lines(good_ledger)
    rec = json.loads(ls[1])
    rec["arbiter"]["status"] = "HOLDS"  # exit code is 1
    ls[1] = json.dumps(rec)
    write_lines(good_ledger, ls)
    with pytest.raises(LedgerValidationError, match="arbiter status inconsistent"):
        ledger.validate(good_ledger)


def test_rejects_waiver_without_reason(good_ledger):
    ls = lines(good_ledger)
    rec = json.loads(ls[0])
    rec["waivers"] = [{"route": "c", "reason": "", "approved_by": "x"}]
    rec["waived_routes"] = ["c"]
    ls[0] = json.dumps(rec)
    write_lines(good_ledger, ls)
    with pytest.raises(LedgerValidationError, match="waiver lacks"):
        ledger.validate(good_ledger)


def test_rejects_wrong_schema_and_missing_fields(good_ledger):
    ls = lines(good_ledger)
    rec = json.loads(ls[0])
    rec["schema_version"] = 99
    ls[0] = json.dumps(rec)
    rec2 = json.loads(ls[1])
    del rec2["arbiter"]
    ls[1] = json.dumps(rec2)
    write_lines(good_ledger, ls)
    _, problems = ledger.check(good_ledger)
    assert any("schema_version" in p for p in problems)
    assert any("missing field" in p for p in problems)


def test_rejects_missing_without_error_and_bad_vocab(good_ledger):
    ls = lines(good_ledger)
    rec = json.loads(ls[-1])
    rec["route_verdicts"]["b"]["error"] = None
    rec["route_verdicts"]["a"]["verdict"] = "PROBABLY"
    ls[-1] = json.dumps(rec)
    write_lines(good_ledger, ls)
    _, problems = ledger.check(good_ledger)
    assert any("MISSING without an error" in p for p in problems)
    assert any("invalid verdict" in p for p in problems)


def test_garbage_line_and_empty_and_missing_file(tmp_path, good_ledger):
    with open(good_ledger, "a") as fh:
        fh.write("{not json\n")
    _, problems = ledger.check(good_ledger)
    assert any("not valid JSON" in p for p in problems)
    with pytest.raises(LedgerError):
        ledger.read(good_ledger)
    (tmp_path / "empty.jsonl").write_text("")
    assert ledger.check(tmp_path / "empty.jsonl")[1] == ["ledger is empty"]
    assert "not found" in ledger.check(tmp_path / "nope.jsonl")[1][0]
