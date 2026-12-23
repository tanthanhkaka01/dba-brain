"""A command's standing form: the process stays and answers one request a line (2.7.0.34).

A collect pass sent every batch to a process of its own - an interpreter, this package, the answer
models and a driver, started some two hundred thousand times a day to run one statement each. A
standing process is started once and handed its requests one after another by its owner
(``transport.standing``), on the pipes a one-shot uses:

* **stdin** - one request a line, the JSON a one-shot reads whole. The end of stdin is the end of the
  process: it has no other way to stop, and needs none.
* **stdout** - first a hello (``{"standing": {...}}``), when everything is imported; then, for each
  request, the response the one-shot would have printed - the same function builds it, the same
  request model (R49) and answer model hold it - on one line, and a line about the process itself:
  how many requests it has served, and why it must be given no other (``retire``).

**What a process that stays must not do is remember.** Each request runs in a copy of the context the
process started with, so no ContextVar outlives it. After each one the environment, the working
directory and the socket default timeout are compared with what the process started with and put
back; a thread the request started and left running is looked for. Any of these retires the process:
its owner ends it and starts another, which is what every request got before this form existed.

**What it starts must not reach its pipes.** A script a batch runs inherits descriptors 0 and 1. On
the request pipe it could read the next request; on the answer pipe it could write into an answer.
So both pipes are moved to private descriptors that are not inherited, and 0 and 1 become the null
device and stderr for the life of the process - what a one-shot's child saw too: a stdin already at
its end.

**When its owner is gone it does not finish the batch for nobody.** The end of stdin while a request
is running means the owner closed the pipe or died: the process ends what it started and itself.
"""

from __future__ import annotations

import contextvars
import os
import queue
import socket
import sys
import threading
from typing import Any, BinaryIO, Callable

from dbabrain.lib import errors, process_liveness, response, standing_form
from dbabrain.lib.json_io import parse_json_request

#: Why a process must be given no other request - said in its state line, counted in its owner's report.
RETIRE_THREAD = "a thread a request started is still running"
RETIRE_ENVIRONMENT = "a request changed the environment"
RETIRE_DIRECTORY = "a request changed the working directory"
RETIRE_SOCKET_TIMEOUT = "a request changed the socket default timeout"

#: The exit code of a process that ended itself because its owner went away mid-request.
OWNER_GONE_EXIT = 3


def serve(command: str, answer: Callable[[dict[str, Any]], dict[str, Any]]) -> int:
    """Answer requests for ``command`` until stdin ends. ``answer`` turns one request into its response -
    the function the one-shot form of the command prints the result of."""
    requests, answers = _private_pipes()
    started_with = _StartedWith()
    waiting = _Waiting()
    threading.Thread(target=_read_requests, args=(requests, waiting), name="standing-requests",
                     daemon=True).start()
    _say(answers, _state(0))
    served = 0
    while True:
        line = waiting.lines.get()
        if line is None:
            return 0
        before = set(threading.enumerate())
        # A copy of the context `main` set the command in, and nothing a request before this one set.
        result = contextvars.copy_context().run(_one, command, answer, line)
        text = response.one_line(result)
        served += 1
        retire, detail = started_with.put_back()
        if not retire:
            retire, detail = _threads_left(before)
        # Before the answer leaves: once it has, the owner may close stdin, and that must read as the
        # end of an idle process, not as an owner gone in the middle of a request.
        waiting.done()
        _say(answers, text)
        _say(answers, _state(served, retire, detail))


def _state(served: int, retire: str = "", detail: str = "") -> str:
    return standing_form.state_line(pid=os.getpid(), served=served, retire=retire, detail=detail)


def _one(command: str, answer: Callable[[dict[str, Any]], dict[str, Any]], line: bytes) -> dict[str, Any]:
    """One request from its line to its response - every step the one-shot's ``main`` takes, in its words."""
    try:
        try:
            # `utf-8-sig`, as the one-shot decodes its stdin; a byte that is not UTF-8 is a ValueError too.
            # Without the newline that ended the line: it is the frame, not the request, and with it an
            # empty request would be refused at another position than the one-shot names.
            request = parse_json_request(line[:-1].decode("utf-8-sig"))
        except ValueError as exc:
            return response.fail("", str(exc), kind=errors.KIND_REQUEST)
        from dbabrain.common import cli_request

        return cli_request.refused(command, request) or answer(request)
    except Exception as exc:  # noqa: BLE001 - every request is answered in the envelope (rules R15).
        return response.fail(command, f"{type(exc).__name__}: {exc}", kind=errors.kind_of(exc))


class _Waiting:
    """The requests read and not yet answered - and so whether the end of stdin found the process at work."""

    def __init__(self) -> None:
        self.lines: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._unanswered = 0

    def add(self, line: bytes) -> None:
        with self._lock:
            self._unanswered += 1
        self.lines.put(line)

    def done(self) -> None:
        with self._lock:
            self._unanswered -= 1

    def at_work(self) -> bool:
        with self._lock:
            return self._unanswered > 0


def _read_requests(requests: BinaryIO, waiting: _Waiting) -> None:
    """Hand each request line to the loop; at the end of stdin, end the process - at once if it is at work.

    On a thread of its own because the loop is busy for as long as a request runs, and that is exactly
    when the end of stdin has to be noticed.
    """
    while True:
        try:
            line = requests.readline()
        except (OSError, ValueError):
            line = b""
        # A last line with no newline is a request its owner did not finish writing: never run.
        if not line.endswith(b"\n"):
            break
        waiting.add(line)
    if waiting.at_work():
        _owner_gone()
    waiting.lines.put(None)


def _owner_gone() -> None:
    """Nobody will read the answer: end what this process started, then the process, without unwinding."""
    process_liveness.stop_own_children()
    os._exit(OWNER_GONE_EXIT)


def _say(answers: BinaryIO, text: str) -> None:
    try:
        # `replace`, as the one-shot's stdout is configured: a character that cannot be encoded costs
        # itself, never the answer.
        answers.write(text.encode("utf-8", errors="replace") + b"\n")
    except (OSError, ValueError):
        _owner_gone()


def _private_pipes() -> tuple[BinaryIO, BinaryIO]:
    """The request and answer pipes on descriptors nothing inherits; 0 and 1 the null device and stderr."""
    sys.stdout.flush()
    requests_fd, answers_fd = os.dup(0), os.dup(1)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    os.dup2(2, 1)
    if sys.platform == "win32":
        import msvcrt

        # A text-mode descriptor would turn the newline that ends an answer into two bytes.
        msvcrt.setmode(requests_fd, os.O_BINARY)
        msvcrt.setmode(answers_fd, os.O_BINARY)
    return os.fdopen(requests_fd, "rb"), os.fdopen(answers_fd, "wb", buffering=0)


class _StartedWith:
    """What the process started with and a request may not leave changed."""

    def __init__(self) -> None:
        self._environment = dict(os.environ)
        self._directory = os.getcwd()
        self._socket_timeout = socket.getdefaulttimeout()

    def put_back(self) -> tuple[str, str]:
        """``(why, detail)`` for the first thing a request left changed - everything is put back - or
        ``("", "")``. The detail names a variable, never its value: a value may be a password."""
        found: list[tuple[str, str]] = []
        now = dict(os.environ)
        if now != self._environment:
            changed = sorted(name for name in set(now) | set(self._environment)
                             if now.get(name) != self._environment.get(name))
            for name in changed:
                if name in self._environment:
                    os.environ[name] = self._environment[name]
                else:
                    del os.environ[name]
            found.append((RETIRE_ENVIRONMENT, ", ".join(changed)))
        try:
            directory = os.getcwd()
        except OSError:
            directory = ""
        if directory != self._directory:
            os.chdir(self._directory)
            found.append((RETIRE_DIRECTORY, ""))
        if socket.getdefaulttimeout() != self._socket_timeout:
            socket.setdefaulttimeout(self._socket_timeout)
            found.append((RETIRE_SOCKET_TIMEOUT, ""))
        return found[0] if found else ("", "")


def _threads_left(before: set[threading.Thread]) -> tuple[str, str]:
    """A thread the request started that outlived it - a remote call abandoned at its timeout is one.
    In a one-shot it died with the process a moment later; here it would run on under the next request."""
    left = sorted(thread.name for thread in threading.enumerate() if thread not in before and thread.is_alive())
    return (RETIRE_THREAD, ", ".join(left)) if left else ("", "")
