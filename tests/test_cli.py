from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import mock_route, verdict
from tana_audit_harness import ledger
from tana_audit_harness.cli import main
from tana_audit_harness.demo import DEMO_CLAIMS, DEMO_CONFIG

REPO = Path(__file__).resolve().parent.parent


def write_case(tmp_path, routes, claims, waivers=None):
    cfg = {"routes": routes}
    if waivers is not None:
        cfg["waivers"] = waivers
    (tmp_path / "audit.json").write_text(json.dumps(cfg))
    (tmp_path / "claims.jsonl").write_text("".join(json.dumps(c) + "\n" for c in claims))
    return ["--config", str(tmp_path / "audit.json"), "--claims", str(tmp_path / "claims.jsonl"),
            "--out", str(tmp_path / "out")]


def three(c_default):
    return [mock_route("a", default=verdict()), mock_route("b", default=verdict()),
            mock_route("c", default=c_default)]


def test_run_converged_exit_0(tmp_path, capsys):
    args = write_case(tmp_path, three(verdict()), [{"id": "c1", "claim": "x"}])
    assert main(["run", *args]) == 0
    out = capsys.readouterr().out
    assert "status=CONVERGED" in out
    s = json.loads((tmp_path / "out" / "summary.json").read_text())
    assert s["status"] == "CONVERGED"
    assert (tmp_path / "out" / "verdicts.jsonl").exists()


def test_run_disputed_exit_2(tmp_path):
    args = write_case(tmp_path, three(verdict("REFUTED")), [{"id": "c1", "claim": "x"}])
    assert main(["run", *args]) == 2


def test_run_incomplete_exit_3_then_waiver_exit_0(tmp_path, capsys):
    args = write_case(tmp_path, three({"error": "down"}), [{"id": "c1", "claim": "x"}])
    assert main(["run", *args]) == 3
    out2 = str(tmp_path / "out2")
    args[-1] = out2
    assert main(["run", *args, "--waive", "c=provider outage", "--approved-by", "lead"]) == 0
    s = json.loads(Path(out2, "summary.json").read_text())
    assert s["status"] == "CONVERGED_WITH_WAIVERS"
    assert s["waived"] == [{"route": "c", "reason": "provider outage", "approved_by": "lead"}]
    assert "waived=['c']" in capsys.readouterr().out


def test_run_json_flag(tmp_path, capsys):
    args = write_case(tmp_path, three(verdict()), [{"id": "c1", "claim": "x"}])
    assert main(["run", *args, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "CONVERGED"


def test_run_rejects_literal_key_exit_64(tmp_path, capsys):
    routes = three(verdict())
    routes[0]["api_key"] = "literal"
    args = write_case(tmp_path, routes, [{"id": "c1", "claim": "x"}])
    assert main(["run", *args]) == 64
    err = capsys.readouterr().err
    assert "literal credentials" in err and "literal\n" not in err
    assert not (tmp_path / "out").exists()


def test_bad_waive_and_usage_errors(tmp_path):
    args = write_case(tmp_path, three(verdict()), [{"id": "c1", "claim": "x"}])
    assert main(["run", *args, "--waive", "nosuchroute=x"]) == 64
    assert main(["run", *args, "--waive", "noequals"]) == 64
    with pytest.raises(SystemExit) as ei:
        main(["run", "--config"])  # argparse usage error must not collide with DISPUTED(2)
    assert ei.value.code == 64
    assert main([]) == 64


def test_verify_ledger(tmp_path, capsys):
    args = write_case(tmp_path, three(verdict()), [{"id": "c1", "claim": "x"}])
    main(["run", *args])
    assert main(["verify-ledger", str(tmp_path / "out" / "verdicts.jsonl")]) == 0
    assert main(["verify-ledger", str(tmp_path / "out")]) == 0  # directory form
    assert main(["verify-ledger", str(tmp_path / "out"), "--routes", "a,b,c,d"]) == 1
    p = tmp_path / "out" / "verdicts.jsonl"
    rec = json.loads(p.read_text())
    del rec["route_verdicts"]["b"]
    p.write_text(json.dumps(rec) + "\n")
    assert main(["verify-ledger", str(p)]) == 1
    assert "INVALID" in capsys.readouterr().out
    assert main(["verify-ledger", str(tmp_path / "missing.jsonl")]) == 1


def test_verify_ledger_incomplete_nonzero(tmp_path):
    args = write_case(tmp_path, three({"error": "down"}), [{"id": "c1", "claim": "x"}])
    main(["run", *args])
    assert main(["verify-ledger", str(tmp_path / "out")]) == 3
    # The waived ledger has no INCOMPLETE claim -> 0.
    args[-1] = str(tmp_path / "w")
    main(["run", *args, "--waive", "c=outage"])
    assert main(["verify-ledger", str(tmp_path / "w")]) == 0


def test_demo_in_process(tmp_path, capsys):
    assert main(["demo", "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "status=INCOMPLETE exit_code=3" in out
    assert "status=CONVERGED_WITH_WAIVERS exit_code=0" in out
    assert "[arbiter overruled model majority]" in out
    assert "demo OK" in out
    r1 = ledger.validate(tmp_path / "run1-no-waiver" / "verdicts.jsonl", ["route-a", "route-b", "route-c"])
    finals = {r["claim_id"]: r["final_verdict"] for r in r1}
    assert finals == {"c1-agreed": "HOLDS", "c2-disagreement": "HOLDS",
                      "c3-wrong-majority": "REFUTED", "c4-route-failure": "INCOMPLETE"}
    s2 = json.loads((tmp_path / "run2-with-waiver" / "summary.json").read_text())
    assert s2["status"] == "CONVERGED_WITH_WAIVERS" and s2["waived"][0]["route"] == "route-c"
    assert s2["model_mismatch_routes"] == ["route-b"]


def test_demo_as_subprocess_offline(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    # Point proxies at a closed port: any network attempt would fail loudly.
    env.update(HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9", NO_PROXY="")
    proc = subprocess.run([sys.executable, "-m", "tana_audit_harness", "demo", "--out", str(tmp_path)],
                          capture_output=True, text=True, env=env, timeout=120)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "demo OK" in proc.stdout


def test_console_script_installed():
    exe = shutil.which("tana-audit", path=str(Path(sys.executable).parent))
    if exe is None:
        pytest.skip("console script not installed in this environment")
    proc = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0 and "tana-audit" in proc.stdout


def test_examples_match_demo_data():
    cfg = json.loads((REPO / "examples" / "demo" / "audit.json").read_text())
    claims = [json.loads(l) for l in (REPO / "examples" / "demo" / "claims.jsonl").read_text().splitlines() if l]
    assert cfg == DEMO_CONFIG and claims == DEMO_CLAIMS


def test_examples_run_via_cli(tmp_path):
    ex = REPO / "examples" / "demo"
    code = main(["run", "--config", str(ex / "audit.json"), "--claims", str(ex / "claims.jsonl"),
                 "--out", str(tmp_path)])
    assert code == 3


def test_example_template_config_is_valid():
    from tana_audit_harness.config import load_claims, load_config

    cfg = load_config(REPO / "examples" / "audit.example.json")
    assert {r.type for r in cfg.routes} == {"openai", "anthropic", "cli"}
    assert load_claims(REPO / "examples" / "claims.example.jsonl")


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not available")
def test_leak_check_script_clean_and_detects_plants(tmp_path):
    proc = subprocess.run(["bash", str(REPO / "scripts" / "leak_check.sh")], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # Copy the script into a scratch tree (not a git checkout) and plant a leak.
    (tmp_path / "scripts").mkdir()
    shutil.copy(REPO / "scripts" / "leak_check.sh", tmp_path / "scripts" / "leak_check.sh")
    (tmp_path / "ok.txt").write_text("http://localhost:8000 https://api.example.com 127.0.0.1\n")
    proc = subprocess.run(["bash", str(tmp_path / "scripts" / "leak_check.sh")], capture_output=True, text=True,
                          cwd=tmp_path)
    assert proc.returncode == 0, proc.stdout
    planted = "/" + "Users" + "/someone/x\n" + "10." + "1.2.3\n"
    (tmp_path / "bad.txt").write_text(planted)
    proc = subprocess.run(["bash", str(tmp_path / "scripts" / "leak_check.sh")], capture_output=True, text=True,
                          cwd=tmp_path)
    assert proc.returncode == 1
    assert "bad.txt" in proc.stdout and "someone" not in proc.stdout


# --------------------------------------------------------------------------- ledger against summary.json


def finished_run(tmp_path):
    args = write_case(tmp_path, three(verdict()), [{"id": f"c{i}", "claim": "x"} for i in range(1, 4)])
    assert main(["run", *args]) == 0
    return tmp_path / "out" / "verdicts.jsonl"


def test_verify_ledger_detects_records_removed_from_the_end(tmp_path, capsys):
    ledger_file = finished_run(tmp_path)
    lines = ledger_file.read_bytes().splitlines(keepends=True)
    ledger_file.write_bytes(b"".join(lines[:-1]))
    assert ledger.check(ledger_file)[1] == []  # the hash chain alone cannot see this
    assert main(["verify-ledger", str(ledger_file)]) == 1
    assert main(["verify-ledger", str(tmp_path / "out")]) == 1
    assert "summary.json" in capsys.readouterr().out


def test_verify_ledger_detects_an_edited_last_record(tmp_path):
    ledger_file = finished_run(tmp_path)
    lines = ledger_file.read_bytes().splitlines(keepends=True)
    lines[-1] = lines[-1].replace(b'"reasoning":"because"', b'"reasoning":"I never said this"')
    ledger_file.write_bytes(b"".join(lines))
    assert ledger.check(ledger_file)[1] == []
    assert main(["verify-ledger", str(tmp_path / "out")]) == 1


def test_verify_ledger_reports_a_later_run_that_did_not_finish(tmp_path, capsys):
    ledger_file = finished_run(tmp_path)
    summary = ledger_file.with_name("summary.json")
    first = summary.read_bytes()
    args = write_case(tmp_path, three(verdict()), [{"id": "d1", "claim": "y"}])
    assert main(["run", *args]) == 0
    assert main(["verify-ledger", str(tmp_path / "out")]) == 0
    summary.write_bytes(first)  # as if the second run had stopped before writing its summary
    capsys.readouterr()
    assert main(["verify-ledger", str(tmp_path / "out")]) == 3
    assert "1 record(s) after the last finished run" in capsys.readouterr().out


def test_verify_ledger_without_a_summary_says_what_it_cannot_see(tmp_path, capsys):
    ledger_file = finished_run(tmp_path)
    ledger_file.with_name("summary.json").unlink()
    assert main(["verify-ledger", str(ledger_file)]) == 0
    assert "no summary.json" in capsys.readouterr().out


@pytest.mark.parametrize("content", ["{", "[]", "{}", '{"ledger_sha256": 1}'])
def test_verify_ledger_rejects_an_unusable_summary(tmp_path, content):
    ledger_file = finished_run(tmp_path)
    ledger_file.with_name("summary.json").write_text(content)
    assert main(["verify-ledger", str(tmp_path / "out")]) == 1
