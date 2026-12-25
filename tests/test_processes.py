"""Timeouts and interrupts must also stop what a route or arbiter command started."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path

import pytest

from conftest import make_claims, mock_route, verdict
from tana_audit_harness.adapters import build_adapter
from tana_audit_harness.arbiter import run_arbiter
from tana_audit_harness.config import ArbiterSpec, parse_config
from tana_audit_harness.engine import dispatch
from tana_audit_harness.process import Call, current_call, run_command, stop_like_ctrl_c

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


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_interrupt_stops_running_routes_and_returns(tmp_path, number):
    def default_signals():  # a test run started with `&` or `nohup` has some of them ignored
        for each in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(each, signal.SIG_DFL)

    (tmp_path / "audit.json").write_text(json.dumps(cli_config(WRAPPER, 300)))
    (tmp_path / "claims.jsonl").write_text(json.dumps({"id": "c1", "claim": "x"}) + "\n")
    proc = subprocess.Popen(
        [sys.executable, "-m", "tana_audit_harness", "run", "--config", "audit.json",
         "--claims", "claims.jsonl", "--out", "out"],
        cwd=tmp_path, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=default_signals)
    try:
        pid = child_pid(tmp_path)
        proc.send_signal(number)
        assert proc.wait(timeout=20) != 0
        assert gone(pid)
    finally:
        proc.kill()
        proc.wait()


def test_interrupt_while_the_next_route_is_being_started(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    class Executor(ThreadPoolExecutor):
        def submit(self, fn, adapter, *args):
            if adapter.name == "m":
                child_pid(tmp_path)  # the first route runs by now
                raise KeyboardInterrupt
            return super().submit(fn, adapter, *args)

    monkeypatch.setattr("tana_audit_harness.engine.ThreadPoolExecutor", Executor)
    routes = parse_config(cli_config(WRAPPER, 60)).routes
    with pytest.raises(KeyboardInterrupt):
        dispatch({route.name: build_adapter(route) for route in routes}, CLAIM, [])
    assert gone(child_pid(tmp_path))


def test_stop_reaches_a_command_that_is_just_being_started():
    def stopped_call():
        call = Call()
        current_call.set(call)
        call.stop()  # before run_command has started anything
        return run_command(["sleep", "60"], timeout=30)

    assert copy_context().run(stopped_call).returncode == -signal.SIGKILL


def test_signal_handlers_are_put_back():
    before = signal.getsignal(signal.SIGTERM)
    with stop_like_ctrl_c():
        assert signal.getsignal(signal.SIGTERM) is signal.default_int_handler
    assert signal.getsignal(signal.SIGTERM) == before


def test_cli_route_can_name_the_running_interpreter():
    code = "import json, sys; print(json.dumps({'verdict': 'HOLDS', 'confidence': 'low', 'reasoning': sys.executable}))"
    route = parse_config(cli_config(["{python}", "-c", code], 60)).routes[0]
    out = dispatch({"c": build_adapter(route)}, CLAIM, [])
    assert out["c"]["error"] is None
    assert out["c"]["reasoning"] == sys.executable
