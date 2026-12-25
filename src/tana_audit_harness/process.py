"""Run route and arbiter commands."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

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


class Call:
    """One call of a route. Another thread can stop the command that the call runs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._stopped = False

    def started(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._proc = proc
            if self._stopped:  # stop() came while the command was being started
                kill_group(proc)

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            if self._proc is not None:
                kill_group(self._proc)


current_call: ContextVar[Call | None] = ContextVar("current_call", default=None)


def run_command(
    argv: list[str], *, timeout: float, input: str | None = None, text: bool = False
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
            call = current_call.get()
            if call is not None:
                call.started(proc)
            stdout, stderr = proc.communicate(input, timeout=timeout)
        except BaseException:  # timeout or KeyboardInterrupt
            kill_group(proc)
            raise
    return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)


@contextmanager
def stop_like_ctrl_c() -> Iterator[None]:
    """Let SIGTERM and SIGHUP end a run the way Ctrl-C does, so that running commands are killed.

    Commands have their own process group. Closing the terminal does not reach them there.
    """
    before = {}
    try:
        if threading.current_thread() is threading.main_thread():
            for number in (signal.SIGTERM, signal.SIGHUP):
                if signal.getsignal(number) == signal.SIG_DFL:  # `nohup` ignores SIGHUP: leave that
                    before[number] = signal.signal(number, signal.default_int_handler)
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
