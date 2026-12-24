"""Run route and arbiter commands."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import Callable

from .constants import PYTHON_PLACEHOLDER


def resolve_argv(argv: list[str]) -> list[str]:
    """Replace the exact token ``{python}`` with the running interpreter."""
    return [sys.executable if a == PYTHON_PLACEHOLDER else a for a in argv]


def kill_group(proc: subprocess.Popen) -> None:
    """Kill a command started by :func:`run_command` and everything it started."""
    if proc.returncode is not None:
        return  # already reaped: the group id may belong to someone else by now
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # only already finished processes are left in the group


def run_command(
    argv: list[str],
    *,
    timeout: float,
    input: str | None = None,
    text: bool = False,
    started: Callable[[subprocess.Popen], None] | None = None,
) -> subprocess.CompletedProcess:
    """Like ``subprocess.run`` with captured output and no shell.

    The command gets its own process group. ``subprocess.run`` kills only the command
    itself on a timeout; a wrapper script would leave the model call it started running.
    """
    proc = subprocess.Popen(  # noqa: S603 (argv list, shell=False)
        argv,
        stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=text,
        shell=False,
        start_new_session=True,
    )
    with proc:
        try:
            if started is not None:
                started(proc)
            stdout, stderr = proc.communicate(input, timeout=timeout)
        except BaseException:  # timeout or KeyboardInterrupt
            kill_group(proc)
            raise
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
