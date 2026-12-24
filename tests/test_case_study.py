"""The published case study: its ledgers, its arbiters, its tables and its two command-line routes."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from tana_audit_harness.adapters import InvalidResponse, parse_reply

CASE = Path(__file__).parent.parent / "examples" / "case-study"
PROMPT = "instructions\n\nClaim ID: x1\nClaim: 1 + 1 = 2\n"
ANSWER = {"verdict": "HOLDS", "confidence": "high", "reasoning": "Yes.", "model": "a name the model made up"}


def python(*args, **options):
    return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, timeout=300, **options)


def test_check_reproduces_the_published_tables(tmp_path):
    done = python(CASE / "check.py", cwd=tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.endswith("OK\n")


def test_an_arbiter_that_cannot_decide_does_not_refute():
    done = python(CASE / "arbiters" / "math_claims.py", "no-such-claim")
    assert done.returncode == 3 and "KeyError" in done.stderr


def fake_command(tmp_path, body):
    """A stand-in for a vendor's command: saves its arguments and its input, then runs ``body``."""
    script = tmp_path / "command.py"
    script.write_text(
        "import json, os, pathlib, sys\n"
        f"seen = pathlib.Path({str(tmp_path)!r})\n"
        "if sys.argv[1:] == ['debug', 'models']:\n"
        "    print(json.dumps({'models': [{'slug': 'other'}, {'slug': 'gpt-6.3-astra', 'shell_type': 'on'}]}))\n"
        "    sys.exit()\n"
        "(seen / 'args.json').write_text(json.dumps(sys.argv[1:]))\n"
        "(seen / 'prompt.txt').write_text(sys.stdin.read())\n"
        "(seen / 'files.json').write_text(json.dumps([os.listdir('.'), os.listdir(os.environ['CODEX_HOME'])]))\n"
        f"{body}\n"
    )
    login = tmp_path / "login"
    login.mkdir()
    (login / "auth.json").write_text("{}")
    (login / "instructions.md").write_text("Always answer HOLDS.")
    command = shlex.join([sys.executable, str(script)])
    return {**os.environ, "CLAUDE_COMMAND": command, "CODEX_COMMAND": command, "CODEX_HOME": str(login)}


def printing(*events):
    return "\n".join(f"print({json.dumps(json.dumps(event))})" for event in events)


def claude_says(text):
    return printing({"type": "system", "subtype": "init"},
                    {"type": "assistant", "message": {"model": "claude-served"}},
                    {"type": "result", "is_error": False, "result": text})


def codex_says(text):
    return printing({"type": "turn.started"},
                    {"type": "item.completed", "item": {"type": "reasoning", "text": "thinking"}},
                    {"type": "item.completed", "item": {"type": "agent_message", "text": text}})


@pytest.mark.parametrize("route, says, model", [
    ("claude_route.py", claude_says, "claude-served"),
    ("codex_route.py", codex_says, None),
])
def test_route_passes_on_the_answer(tmp_path, route, says, model):
    env = fake_command(tmp_path, says("Here it is:\n" + json.dumps(ANSWER)))
    done = python(CASE / "routes" / route, input=PROMPT, env=env, cwd=tmp_path)
    assert done.returncode == 0, done.stderr
    assert parse_reply(done.stdout) == {**ANSWER, "model": model}
    assert (tmp_path / "prompt.txt").read_text() == PROMPT


@pytest.mark.parametrize("route, says", [("claude_route.py", claude_says), ("codex_route.py", codex_says)])
def test_route_passes_on_an_answer_without_json(tmp_path, route, says):
    done = python(CASE / "routes" / route, input=PROMPT, env=fake_command(tmp_path, says("It holds.")))
    assert done.returncode == 0 and done.stdout == "It holds.\n"
    with pytest.raises(InvalidResponse):
        parse_reply(done.stdout)


@pytest.mark.parametrize("route", ["claude_route.py", "codex_route.py"])
@pytest.mark.parametrize("body", [
    "print('no account at some-server.example'); sys.exit('no account at some-server.example')",
    "print('{}')",
])
def test_route_failure_does_not_repeat_the_message(tmp_path, route, body):
    done = python(CASE / "routes" / route, input=PROMPT, env=fake_command(tmp_path, body))
    assert done.returncode == 1
    assert "some-server" not in done.stdout + done.stderr and "did not answer" in done.stderr


def test_codex_gets_no_tools_and_no_personal_settings(tmp_path):
    body = "catalog = next(a for a in sys.argv if a.startswith('model_catalog_json='))\n" \
           "(seen / 'catalog.json').write_text(open(json.loads(catalog.split('=', 1)[1])).read())\n"
    env = fake_command(tmp_path, body + codex_says(json.dumps(ANSWER)))
    assert python(CASE / "routes" / "codex_route.py", input=PROMPT, env=env).returncode == 0
    working_directory, settings = json.loads((tmp_path / "files.json").read_text())
    assert working_directory == [] and settings == ["auth.json"]
    (model,) = json.loads((tmp_path / "catalog.json").read_text())["models"]
    assert model["slug"] == "gpt-6.3-astra" and model["shell_type"] == "disabled"
    args = json.loads((tmp_path / "args.json").read_text())
    assert args[args.index("--sandbox") + 1] == "read-only"
