"""Timeouts and interrupts must also stop what a route or arbiter command started."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from conftest import make_claims, mock_route, verdict
from tana_audit_harness.adapters import build_adapter
from tana_audit_harness.arbiter import run_arbiter
from tana_audit_harness.config import ArbiterSpec, parse_config
from tana_audit_harness.engine import dispatch

CLAIM = make_claims({"id": "c1", "claim": "x holds"})[0]

# Runs a second process and waits for it, as a wrapper around a model command line tool does.
WRAPPER = ["sh", "-c", "sleep 60 & echo $! > pid; wait"]


def child_pid(directory: Path, timeout: float = 60.0) -> int:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        path = directory / "pid"
        if path.exists() and path.read_text().strip():
            return int(path.read_text())
        time.sleep(0.05)
    raise AssertionError("the wrapper did not start its child")


def gone(pid: int, timeout: float = 10.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def cli_config(argv: list[str], timeout_s: float) -> dict:
    route = {"name": "c", "type": "cli", "argv": argv, "timeout_s": timeout_s}
    return {"routes": [route, mock_route("m", default=verdict())]}


def test_route_timeout_stops_the_process_a_wrapper_started(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    route = parse_config(cli_config(WRAPPER, 2)).routes[0]
    out = dispatch({"c": build_adapter(route)}, CLAIM, [])
    assert out["c"]["verdict"] == "MISSING" and "timeout" in out["c"]["error"].lower()
    assert gone(child_pid(tmp_path))


def test_arbiter_timeout_stops_the_process_it_started(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    res = run_arbiter(ArbiterSpec(argv=WRAPPER, timeout_s=2))
    assert res["status"] == "MISSING" and res["timed_out"] is True
    assert gone(child_pid(tmp_path))


def test_interrupt_stops_running_routes_and_returns(tmp_path):
    (tmp_path / "audit.json").write_text(json.dumps(cli_config(WRAPPER, 300)))
    (tmp_path / "claims.jsonl").write_text(json.dumps({"id": "c1", "claim": "x"}) + "\n")
    proc = subprocess.Popen(
        [sys.executable, "-m", "tana_audit_harness", "run", "--config", "audit.json",
         "--claims", "claims.jsonl", "--out", "out"],
        cwd=tmp_path, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        pid = child_pid(tmp_path)
        proc.send_signal(signal.SIGINT)
        assert proc.wait(timeout=20) != 0
        assert gone(pid)
    finally:
        proc.kill()
        proc.wait()


def test_cli_route_can_name_the_running_interpreter():
    code = "import json, sys; print(json.dumps({'verdict': 'HOLDS', 'confidence': 'low', 'reasoning': sys.executable}))"
    route = parse_config(cli_config(["{python}", "-c", code], 60)).routes[0]
    out = dispatch({"c": build_adapter(route)}, CLAIM, [])
    assert out["c"]["error"] is None
    assert out["c"]["reasoning"] == sys.executable
