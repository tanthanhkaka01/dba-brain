"""The one place a process is started to reach ``common.cli`` or ``db.cli`` (rules R40).

Everything about the call was decided before it arrived here - the argv, the stdin bytes, the
deadline, whether stderr streams (``lib.common_cli.CommandSpec``) - and everything about the answer
is decided after it leaves (``lib.common_cli.read_answer``). What is left is the one thing that
cannot be pure.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from typing import Any

from dbabrain.lib.common_cli import CommandSpec, decode


@dataclass(frozen=True)
class ProcessResult:
    """What the process did. ``error`` is set, and ``returncode`` is None, when it could not start
    or ran past its deadline - a result the caller can say, not an exception it has to know the
    type of."""

    returncode: int | None
    stdout: str
    stderr: str
    error: str = ""
    #: Set only by ``execute(spec, stay=True)``: the process, started and left running. Its three
    #: pipes, its requests and its end are ``transport.standing``'s from here on.
    process: Any = None


def execute(spec: CommandSpec, *, stay: bool = False) -> ProcessResult:
    """Start the process the spec names - the one place a call to ``common`` or ``db`` starts one.

    A one-shot (the default) is handed its request, waited for and read: what ``subprocess.run`` did
    here until 2.7.0.34, step for step. ``stay=True`` returns as soon as the process is started, for
    a command's standing form (``lib.common_cli.build_standing_command``): nothing is written to it
    and nothing is waited for. Both in one function so that there is still one place to read to
    know how a process of this layer is started (R40) - the same pipes, the same inherited group,
    the same sentence when it cannot start.
    """
    try:
        process = subprocess.Popen(
            spec.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            # None = inherited: the child's progress reaches this process's stderr as it is written.
            stderr=None if spec.stream_stderr else subprocess.PIPE,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return ProcessResult(returncode=None, stdout="", stderr="", error=f"could not run: {exc}")
    if stay:
        return ProcessResult(returncode=None, stdout="", stderr="", process=process)
    with process:
        try:
            stdout, stderr = process.communicate(input=spec.stdin, timeout=spec.timeout_seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            # Windows reads the pipes on threads of its own and needs the second `communicate` to
            # collect them; on POSIX the output so far is already read and the child is only reaped.
            if sys.platform == "win32":
                process.communicate()
            else:
                process.wait()
            # Said as what it is: a command that ran and was stopped reads differently in an alert
            # from one that never started.
            return ProcessResult(returncode=None, stdout="", stderr="",
                                 error=f"ran past its deadline of {spec.timeout_seconds}s and was stopped")
        except BaseException:
            # A Ctrl-C or anything else while waiting: the child must not outlive the call that
            # was waiting for it. The `with` reaps it.
            process.kill()
            raise
        return ProcessResult(returncode=process.poll(), stdout=decode(stdout), stderr=decode(stderr))


def reap(process: Any, seconds: float | None) -> int | None:
    """Wait up to ``seconds`` for a started process to end: its exit code, or ``None`` while it runs.

    Here because the exception a timed wait raises is ``subprocess``'s, and this is the only module
    of the layer that imports it.
    """
    try:
        return process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return None
