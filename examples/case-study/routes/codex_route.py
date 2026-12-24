"""One verdict from GPT, through the Codex command line.

The harness writes the prompt to standard input and reads the reply from standard output.
Codex normally gives the model a shell, files and the user's own instructions. Here it gets a
settings directory with nothing but the login, an empty working directory and a model
description without tools.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from tana_audit_harness.adapters import extract_first_json_object

MODEL = "gpt-6.3-astra"
INSTRUCTIONS = "Follow the instructions in the user message."
WITHOUT_TOOLS = {
    "shell_type": "disabled", "tool_mode": "direct", "multi_agent_version": "disabled",
    "experimental_supported_tools": [], "apply_patch_tool_type": None, "supports_search_tool": False,
    "include_skills_usage_instructions": False, "model_messages": None, "base_instructions": INSTRUCTIONS,
}
SETTINGS = [
    "model_reasoning_effort=high", 'web_search="disabled"', "project_doc_max_bytes=0", "notify=[]",
    "skills.include_instructions=false", "skills.bundled.enabled=false",
    "include_permissions_instructions=false", "include_environment_context=false",
    "include_apps_instructions=false", "tools.experimental_request_user_input.enabled=false",
]
FEATURES_OFF = [
    "shell_tool", "unified_exec", "apps", "plugins", "multi_agent", "multi_agent_v2", "memories",
    "image_generation", "view_image", "browser_use", "computer_use", "goals", "hooks", "sleep_tool",
    "tool_suggest",
]


def ask(prompt: str) -> str | None:
    command = shlex.split(os.environ.get("CODEX_COMMAND", "codex"))
    login = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser() / "auth.json"
    with tempfile.TemporaryDirectory() as temporary:
        home, empty, catalog = (Path(temporary) / name for name in ("home", "empty", "models.json"))
        home.mkdir()
        empty.mkdir()
        if login.exists():
            (home / "auth.json").symlink_to(login)
        environment = {**os.environ, "CODEX_HOME": str(home)}

        listed = subprocess.run([*command, "debug", "models"], cwd=empty, env=environment,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True)
        model = next(m for m in json.loads(listed.stdout)["models"] if m["slug"] == MODEL)
        catalog.write_text(json.dumps({"models": [{**model, **WITHOUT_TOOLS}]}))

        options = ["exec", "--json", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
                   "-C", str(empty), "-m", MODEL, "-c", f"model_catalog_json={json.dumps(str(catalog))}"]
        for setting in SETTINGS:
            options += ["-c", setting]
        for feature in FEATURES_OFF:
            options += ["--disable", feature]
        done = subprocess.run([*command, *options, "-"], cwd=empty, env=environment, input=prompt,
                              capture_output=True, text=True, check=False)
    reply = None
    for line in done.stdout.splitlines():
        try:
            item = json.loads(line).get("item") or {}
        except ValueError:
            continue
        if item.get("type") == "agent_message":
            reply = item["text"]
    return None if done.returncode else reply


def main() -> int:
    try:
        reply = ask(sys.stdin.read())
    except (OSError, ValueError, KeyError, StopIteration, subprocess.CalledProcessError):
        reply = None
    if not reply:
        # The command's own message can name an account or a server, so it is not passed on.
        print("codex did not answer", file=sys.stderr)
        return 1
    answer = extract_first_json_object(reply)
    if answer is not None:
        answer.pop("model", None)  # Codex does not report which model answered
        reply = json.dumps(answer)
    print(reply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
