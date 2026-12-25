"""The published case study: its ledgers, its arbiters, its tables and its two command-line routes."""

from __future__ import annotations

import json
import os
import shlex
import shutil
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


def test_check_notices_a_number_that_the_ledgers_do_not_give(tmp_path):
    shutil.copytree(CASE, tmp_path / "examples" / "case-study")
    text = (CASE.parent.parent / "README.md").read_text(encoding="utf-8")
    row = "| majority of the three | 39 / 39 / 39 |"
    assert row in text
    (tmp_path / "README.md").write_text(text.replace(row, "| majority of the three | 39 / 38 / 39 |"), encoding="utf-8")
    done = python(tmp_path / "examples" / "case-study" / "check.py")
    assert done.returncode == 1 and "PROBLEM README.md: the part 'results' is not up to date" in done.stdout


def test_check_notices_a_missing_summary(tmp_path):
    shutil.copytree(CASE, tmp_path / "examples" / "case-study")
    shutil.copy(CASE.parent.parent / "README.md", tmp_path)
    (tmp_path / "examples" / "case-study" / "ledgers" / "run-2" / "summary.json").unlink()
    done = python(tmp_path / "examples" / "case-study" / "check.py")
    assert done.returncode == 1 and "PROBLEM run-2: no summary.json for this ledger" in done.stdout


def test_published_table_agrees_with_a_separate_count():
    expected = json.loads((CASE / "expected.json").read_text(encoding="utf-8"))
    runs = [[json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            for path in sorted(CASE.glob("ledgers/run-*/verdicts.jsonl"))]
    published = (CASE / "README.md").read_text(encoding="utf-8")
    for route, name in ("claude", "Claude Opus 5.6"), ("gpt", "GPT-6.3 Astra"), ("gemma", "Gemma 4 26B, 4-bit"):
        votes = [[(r["route_verdicts"][route]["verdict"], expected[r["claim_id"]]["expected"]) for r in run] for run in runs]
        right = " / ".join(str(sum(said == truth for said, truth in run)) for run in votes)
        wrong = " / ".join(str(sum({said, truth} == {"HOLDS", "REFUTED"} for said, truth in run)) for run in votes)
        assert f"| {name} | {right} | {wrong} |" in published
    errors = [a["error"] for run in runs for r in run for a in r["route_verdicts"].values() if a["error"]]
    assert f" {sum('invalid_response' in e for e in errors)} had a wrong format " in published


def test_published_gemma_replies_are_read_as_the_page_says():
    lines = (CASE / "gemma-replies.jsonl").read_text(encoding="utf-8").splitlines()
    seen = []
    for reply in map(json.loads, lines):
        try:
            seen.append((reply["claim_id"], parse_reply(reply["reply"])["verdict"]))
        except InvalidResponse as exc:
            seen.append((reply["claim_id"], "two verdicts" if "different verdicts" in str(exc) else "unreadable"))
        assert (reply["finish_reason"] == "length") == (reply["claim_id"] == "r01")
    assert sorted(seen) == [
        ("a09", "HOLDS"), ("a09", "HOLDS"), ("m04", "two verdicts"), ("m04", "two verdicts"),
        ("m05", "REFUTED"), ("m05", "REFUTED"), ("m09", "two verdicts"), ("r01", "unreadable"),
        ("r02", "HOLDS"), ("r04", "HOLDS"), ("r08", "HOLDS"), ("s06", "unreadable"), ("s07", "HOLDS"),
    ]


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
