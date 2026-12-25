"""One verdict from Claude, through the Claude Code command line.

The harness writes the prompt to standard input and reads the reply from standard output.
The model gets no tools, an empty working directory and none of the user's own instructions.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import tempfile

from tana_audit_harness.adapters import extract_first_json_object

MODEL = "claude-opus-5-6"
OPTIONS = [
    "-p", "--model", MODEL, "--effort", "high",
    "--safe-mode", "--tools", "", "--strict-mcp-config", "--no-session-persistence",
    "--system-prompt", "Follow the instructions in the user message.",
    "--output-format", "stream-json", "--verbose",
]


def main() -> int:
    command = shlex.split(os.environ.get("CLAUDE_COMMAND", "claude"))
    with tempfile.TemporaryDirectory() as empty:
        done = subprocess.run(command + OPTIONS, input=sys.stdin.read(), cwd=empty,
                              capture_output=True, text=True, check=False)
    served, reply = set(), None
    for line in done.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "assistant":
            served.add(event["message"]["model"])
        elif event.get("type") == "result" and not event.get("is_error"):
            reply = event.get("result")
    if done.returncode or not reply:
        # The command's own message can name an account or a server, so it is not passed on.
        print("claude did not answer", file=sys.stderr)
        return 1
    answer = extract_first_json_object(reply)
    if answer is not None:
        answer["model"] = " + ".join(sorted(served))  # what the command reports, not what the model says
        reply = json.dumps(answer)
    print(reply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
