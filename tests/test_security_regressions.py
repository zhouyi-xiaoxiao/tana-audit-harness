from __future__ import annotations

import json
import multiprocessing
from pathlib import Path

import pytest

from conftest import make_claims, make_config, mock_route, verdict
from tana_audit_harness.arbiter import run_arbiter
from tana_audit_harness.config import ArbiterSpec, ConfigError
from tana_audit_harness.engine import run_audit
from tana_audit_harness.ledger import Ledger, LedgerError, check


def _record(worker: int, i: int) -> dict:
    rv = {"verdict": "HOLDS", "confidence": "high", "reasoning": "ok",
          "error": None, "latency_s": 0.0, "model": "test"}
    return {"run_id": f"worker-{worker}", "timestamp": "2026-01-01T00:00:00Z",
            "claim_id": f"{worker}-{i}", "claim": "x", "proposed_by": "test",
            "configured_routes": ["a", "b"], "required_routes": ["a", "b"],
            "waived_routes": [], "route_verdicts": {"a": rv, "b": rv},
            "arbiter": None, "waivers": [], "model_majority": "HOLDS",
            "arbiter_overruled_majority": False, "final_verdict": "HOLDS",
            "final_reason": "all required routes agree: HOLDS"}


def _worker(path: str, worker: int) -> None:
    writer = Ledger(path)
    for i in range(12):
        writer.append(_record(worker, i))


def cfg():
    return make_config([mock_route("a", default=verdict()), mock_route("b", default=verdict())])


def test_arbiter_record_is_portable_and_secret_free(tmp_path):
    secret = "Bearer " + ("a" * 24)
    with pytest.raises(ConfigError):
        from tana_audit_harness.config import parse_claims
        parse_claims([{"id": "x", "claim": "x", "arbiter": {"argv": ["tool", secret]}}])
    result = run_arbiter(ArbiterSpec(argv=["tool", secret], timeout_s=1))
    assert result["status"] == "MISSING"
    assert secret not in json.dumps(result)
    assert not (tmp_path / "verdicts.jsonl").exists()


def test_arbiter_success_does_not_record_raw_argv():
    record = run_arbiter(ArbiterSpec(argv=["{python}", "-c", "raise SystemExit(0)"], timeout_s=1))
    assert record["status"] == "HOLDS"
    assert record["command"][0] == "{python}"
    assert all("raise" not in item for item in record["command"])


def test_corrupt_ledger_refuses_new_run(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "verdicts.jsonl").write_bytes(b"{broken\n")
    with pytest.raises(LedgerError):
        run_audit(cfg(), make_claims({"id": "x", "claim": "x"}), out)


def test_ledger_symlink_is_rejected(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("keep")
    (out / "verdicts.jsonl").symlink_to(outside)
    with pytest.raises(LedgerError):
        run_audit(cfg(), make_claims({"id": "x", "claim": "x"}), out)
    assert outside.read_text() == "keep"


def test_summary_symlink_is_rejected(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("keep")
    (out / "summary.json").symlink_to(outside)
    with pytest.raises(LedgerError):
        run_audit(cfg(), make_claims({"id": "x", "claim": "x"}), out)
    assert outside.read_text() == "keep"


def test_concurrent_processes_produce_valid_chain(tmp_path):
    path = tmp_path / "v.jsonl"
    ctx = multiprocessing.get_context("spawn")
    processes = [ctx.Process(target=_worker, args=(str(path), n)) for n in range(4)]
    for process in processes:
        process.start()
    for process in processes:
        process.join(20)
        assert process.exitcode == 0
    records, problems = check(path)
    assert len(records) == 48
    assert problems == []

@pytest.mark.parametrize("code,timeout_s,expected", [
    ("pass", 30, "HOLDS"), ("raise SystemExit(2)", 30, "MISSING"), ("import time; time.sleep(30)", 0.5, "MISSING")])
def test_arbiter_output_modes(tmp_path, code, timeout_s, expected):
    marker = "portable-test-sample"
    claims = make_claims({"id": "x", "claim": "x", "arbiter": {
        "argv": ["{python}", "-c", code, marker], "timeout_s": timeout_s}})
    result = run_audit(cfg(), claims, tmp_path)
    assert result.records[0]["arbiter"]["status"] == expected
    assert marker not in result.ledger_path.read_text() + result.summary_path.read_text()
    assert not check(result.ledger_path)[1]


def test_malformed_routes_refuse_append(tmp_path):
    path = tmp_path / "v.jsonl"
    writer = Ledger(path)
    rec = writer.append(_record(1, 1))
    rec["waived_routes"] = None
    path.write_text(json.dumps(rec) + "\n")
    before = path.read_bytes()
    assert check(path)[1]
    with pytest.raises(LedgerError):
        writer.append(_record(1, 2))
    assert path.read_bytes() == before


def test_no_linked_parent_or_unsafe_output(tmp_path):
    child = tmp_path / "alias"
    child.symlink_to(tmp_path, target_is_directory=True)
    claims = make_claims({"id": "x", "claim": "x"})
    with pytest.raises((LedgerError, OSError)):
        run_audit(cfg(), claims, child / "sub")
    assert not (tmp_path / "sub").exists()
    unsafe = tmp_path / "shared"
    unsafe.mkdir()
    unsafe.chmod(0o777)
    with pytest.raises(LedgerError):
        run_audit(cfg(), claims, unsafe)
    assert not list(unsafe.iterdir())


def test_offline_demo_default_temp_dir():
    from tana_audit_harness.demo import run_demo

    lines: list[str] = []
    assert run_demo(None, emit=lines.append) == 0
    assert any("demo OK" in line for line in lines)


def test_os_root_symlink_tempdir_allowed_while_user_symlink_rejected(tmp_path):
    import os
    import shutil
    import tempfile

    raw_dir = Path(tempfile.mkdtemp(prefix="tana-root-link-"))
    try:
        result = run_audit(cfg(), make_claims({"id": "x", "claim": "x"}), raw_dir / "run1")
        assert not check(result.ledger_path)[1]
    finally:
        shutil.rmtree(raw_dir, ignore_errors=True)

    user_link = tmp_path / "user-link"
    user_link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(LedgerError):
        run_audit(cfg(), make_claims({"id": "x", "claim": "x"}), user_link / "run2")
    assert not (tmp_path / "run2").exists()
    assert os.path.islink(user_link)
