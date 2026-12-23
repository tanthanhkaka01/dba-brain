"""Standing processes of a ``common.cli`` command: kept, handed one request at a time, replaced (2.7.0.34).

A collect pass sent each of its batches to ``common.cli metric-batch`` in a process of its own:
about two hundred thousand interpreters a day on the worker, each started to run one statement. Here
the owner - one pass - keeps a few processes of the command's standing form
(``lib.common_cli.build_standing_command``, served by ``common.cli_standing``) and hands them its
requests one after another, over the pipes a one-shot uses and nothing else.

What a caller sees is what :mod:`dbabrain.transport.common_cli` gives it - the same answer, the same
:class:`~dbabrain.lib.common_cli.CommonCliError` in the same words - and four things hold that the
one-shot held by being one process a request:

* **A request goes to one process, once.** A process is either free or held by one caller. A request
  that reached a process is never given to another: whatever happens next is that request's answer.
* **A request's failure costs that request.** Past its deadline, on a process that ended, or on an
  answer that cannot be read, the caller gets the one-shot's sentence, the process and everything it
  started is ended (``lib.process_liveness``), and the next caller that finds none free starts another.
* **Nothing is carried over.** The process says after every answer whether it may be given another
  (``common.cli_standing`` knows why not); one that has served ``max_requests`` is ended whatever it
  says, so what a leak can cost has a bound that is stated, not hoped for.
* **Nothing is left behind.** :meth:`Standing.close` ends every process; a process whose owner dies
  reads the end of its stdin and ends itself.

**Three numbers, all the owner's to state, none with a default here:** how many processes exist at
once, how many requests one serves before it is ended, and ``leave_seconds`` - how long a process
that was asked to leave, or was ended, is waited for before it is ended by force or given up on. It
is the only length of time this module holds: a request's deadline is its caller's, and a caller
waiting for a free process waits for the process, not for a clock.

**Started on demand, one at a time.** A caller that finds no process free starts one only while
fewer than ``processes`` exist and no other is being started; otherwise it waits for whichever comes
first - a process given back, or the turn to start the next. A burst of short requests is then served
by the few processes that were ready in time (a kept process answers several while the next one
imports), and a burst of long ones still gets a process each, a start apart. The pace is the start
itself: no number decides it.

``lib`` builds the command line and reads the lines; :func:`dbabrain.transport.process.execute`
starts the process (R40) - this module starts none and imports no ``subprocess``.
"""

from __future__ import annotations

import atexit
import queue
import threading
import time
from typing import Any

from dbabrain.lib import errors, process_liveness, standing_form
from dbabrain.lib.common_cli import (
    DEFAULT_MODULE, Answer, CommonCliError, build_standing_command, data_or_raise, decode, quoted, read_answer)
from dbabrain.transport.process import execute, reap

#: Why a process was ended before its owner closed - the keys of :meth:`Standing.report`'s ``ended``.
#: A process may add its own (``common.cli_standing.RETIRE_*``).
ENDED_LIMIT = "it served its stated number of requests"
ENDED_DEADLINE = "a request ran past its deadline"
ENDED_NO_ANSWER = "it ended, or answered nothing readable"
ENDED_NO_STATE = "it said nothing readable about itself"
ENDED_WHILE_FREE = "it ended while it was free"
ENDED_NOT_READY = "it never said it was ready"


class NothingKept(errors.DbaBrainError, RuntimeError):
    """A request was sent to a command's standing processes where none are kept.

    Not a :class:`CommonCliError` on purpose: the command did not fail to answer - the code that
    called never opened the processes (:func:`keep`), and that is a defect to see, not a result to
    record. There is no falling back to a process a request here.
    """


class _Kept:
    """One standing process, and the two threads that are the only ones to touch its pipes."""

    def __init__(self, command: str, process: Any, leave_seconds: int) -> None:
        self.process = process
        self.leave_seconds = leave_seconds
        self.pid = int(process.pid)
        # Read now, while the process is certainly this one's child: it is what lets the whole tree
        # under it be ended later, and never somebody else's process that got the number since.
        self.marker = process_liveness.child_start_marker(self.pid)
        self.served = 0
        self._asks: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()
        self._said: queue.SimpleQueue[tuple[bytes, bytes]] = queue.SimpleQueue()
        self._stderr = bytearray()
        self._stderr_lock = threading.Lock()
        self._talker = threading.Thread(target=self._talk, name=f"standing-{command}-{self.pid}", daemon=True)
        self._talker.start()
        self._drainer: threading.Thread | None = None
        if process.stderr is not None:
            self._drainer = threading.Thread(target=self._drain, name=f"standing-{command}-{self.pid}-stderr",
                                             daemon=True)
            self._drainer.start()

    def _talk(self) -> None:
        """Write each request and read its two lines. On a thread of its own so that the caller can
        stop waiting at its deadline: a write to a process that reads nothing, and a read from one
        that says nothing, both block for good."""
        try:
            self._said.put((self.process.stdout.readline(), b""))
            while True:
                payload = self._asks.get()
                if payload is None:
                    return
                self.process.stdin.write(payload)
                self.process.stdin.flush()
                answer = self.process.stdout.readline()
                self._said.put((answer, self.process.stdout.readline() if answer.endswith(b"\n") else b""))
        except (OSError, ValueError):
            # The pipe broke: the process is gone. Said to the caller as an answer that never came.
            self._said.put((b"", b""))

    def _drain(self) -> None:
        """Keep what the process writes on stderr since its last request - all of it, as a one-shot's
        is kept until it ends; :meth:`ask` empties it, so it is one request's and never the last one's."""
        try:
            while True:
                chunk = self.process.stderr.read1()
                if not chunk:
                    return
                with self._stderr_lock:
                    self._stderr += chunk
        except (OSError, ValueError):
            return

    def said(self, seconds: float | None) -> tuple[bytes, bytes] | None:
        """The next thing the process said - its hello, or an answer and its state line - or ``None``
        when ``seconds`` passed first."""
        try:
            return self._said.get(timeout=seconds)
        except queue.Empty:
            return None

    def ask(self, payload: bytes, seconds: float | None) -> tuple[bytes, bytes] | None:
        with self._stderr_lock:
            self._stderr.clear()
        self._asks.put(payload)
        return self.said(seconds)

    def stderr_text(self) -> str:
        if self._drainer is not None and self.process.poll() is not None:
            # It ended: give its last words the moment they need to arrive.
            self._drainer.join(self.leave_seconds)
        with self._stderr_lock:
            return decode(bytes(self._stderr))

    def let_go(self) -> None:
        """Close the stdin of a process that is free: it leaves on its own at the end of its stdin."""
        self._asks.put(None)
        try:
            self.process.stdin.close()
        except (OSError, ValueError):
            pass

    def end(self) -> None:
        """End the process and everything it started, now."""
        if self.process.poll() is None:
            process_liveness.stop_process_and_children(self.pid, started=self.marker,
                                                       grace_seconds=self.leave_seconds)
        if self.process.poll() is None:
            # No marker could be read, so no tree was walked: the head at least, through its own handle.
            try:
                self.process.kill()
            except OSError:
                pass
        reap(self.process, self.leave_seconds)

    def bury(self) -> None:
        """Close the pipes of a process that has ended. A pipe a thread is still reading - a
        grandchild that outlived the tree walk holds its other end - is left to the thread: closing
        it under a blocked read can block for good on Windows."""
        self._asks.put(None)
        for thread, pipes in ((self._talker, (self.process.stdin, self.process.stdout)),
                              (self._drainer, (self.process.stderr,))):
            if thread is not None:
                thread.join(self.leave_seconds)
                if thread.is_alive():
                    continue
            for pipe in pipes:
                try:
                    if pipe is not None:
                        pipe.close()
                except (OSError, ValueError):
                    pass


class Standing:
    """The standing processes of one command, for as long as their owner keeps them.

    Made by :func:`keep`; a context manager. ``processes`` is the most that exist at once,
    ``max_requests`` how many requests one of them serves before it is ended, ``leave_seconds`` how
    long one that was asked to leave, or was ended, is waited for - all three are the caller's to
    state, and none has a default here.
    """

    def __init__(self, command: str, *, processes: int, max_requests: int, leave_seconds: int,
                 module: str = DEFAULT_MODULE) -> None:
        for name, value in (("processes", processes), ("max_requests", max_requests),
                            ("leave_seconds", leave_seconds)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a whole number, 1 or more; got {value!r}.")
        self.command = command
        self.processes = processes
        self.max_requests = max_requests
        self.leave_seconds = leave_seconds
        self._module = module
        self._condition = threading.Condition()
        self._free: list[_Kept] = []
        self._alive: set[_Kept] = set()
        self._starting = False
        self._closed = False
        self._started = 0
        self._served = 0
        self._ended: dict[str, int] = {}
        self._detail: dict[str, str] = {}

    def __enter__(self) -> "Standing":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ one request
    def run_allowing_failure(self, request: dict[str, Any], *,
                             timeout_seconds: int | None = None) -> tuple[bool, dict[str, Any], str]:
        """``(success, data, error)`` from one kept process; a request no process answered raises."""
        payload = standing_form.request_line(request)
        kept, began = self._take(timeout_seconds)
        said = kept.ask(payload, _left(timeout_seconds, began))
        if said is None:
            self._end(kept, ENDED_DEADLINE)
            raise CommonCliError(f"{self.command} {_past(timeout_seconds)}", kind=errors.KIND_INTERNAL)
        answer_line, state_line = said
        try:
            answer = self._read(kept, answer_line)
        except CommonCliError:
            self._end(kept, ENDED_NO_ANSWER)
            raise
        kept.served += 1
        state = standing_form.read_state(decode(state_line))
        with self._condition:
            self._served += 1
        if state is None:
            self._end(kept, ENDED_NO_STATE)
        elif state.get("retire"):
            self._end(kept, str(state["retire"]), detail=str(state.get("detail") or ""))
        elif kept.served >= self.max_requests:
            self._retire(kept)
        else:
            with self._condition:
                self._free.append(kept)
                self._condition.notify()
        return answer

    def run(self, request: dict[str, Any], *, timeout_seconds: int | None = None) -> dict[str, Any]:
        """The response's ``data``; a failed command raises :class:`CommonCliError`."""
        return data_or_raise(self.command, self.run_allowing_failure(request, timeout_seconds=timeout_seconds))

    def _read(self, kept: _Kept, line: bytes) -> Answer:
        """The answer on ``line``, read as a one-shot's stdout is - or the one-shot's sentence for none."""
        text = decode(line)
        if line.endswith(b"\n"):
            try:
                return read_answer(self.command, returncode=None, stdout=text, stderr="")
            except CommonCliError:
                pass
        # No whole line, or a line that is no response. A process that ended is said with its exit
        # code, as the one-shot's is; one still running said something else on its answer pipe.
        code = reap(kept.process, self.leave_seconds if not line.endswith(b"\n") else 0)
        stderr = kept.stderr_text()
        if code is None:
            raise CommonCliError(
                f"{self.command} answered without a JSON response and was stopped: {quoted(stderr, text)}",
                kind=errors.KIND_INTERNAL)
        return read_answer(self.command, returncode=code, stdout=text, stderr=stderr)

    # ------------------------------------------------------------------ taking and starting
    def _take(self, timeout_seconds: int | None) -> tuple[_Kept, float]:
        """A process to send one request to, and when the request's deadline began to run."""
        with self._condition:
            while True:
                if self._closed:
                    raise CommonCliError(f"{self.command} could not run: its standing processes are closed",
                                         kind=errors.KIND_INTERNAL)
                while self._free:
                    kept = self._free.pop()
                    if kept.process.poll() is None:
                        return kept, time.monotonic()
                    # Ended with nothing asked of it: nothing was lost, so nothing is failed for it.
                    self._forget(kept, ENDED_WHILE_FREE)
                    kept.bury()
                if len(self._alive) < self.processes and not self._starting:
                    self._starting = True
                    break
                self._condition.wait()
        began = time.monotonic()
        try:
            return self._start(timeout_seconds, began), began
        finally:
            with self._condition:
                self._starting = False
                self._condition.notify_all()

    def _start(self, timeout_seconds: int | None, began: float) -> _Kept:
        result = execute(build_standing_command(self.command, module=self._module), stay=True)
        if result.error:
            raise CommonCliError(f"{self.command} {result.error}", kind=errors.KIND_INTERNAL)
        kept = _Kept(self.command, result.process, self.leave_seconds)
        with self._condition:
            self._alive.add(kept)
            self._started += 1
        said = kept.said(_left(timeout_seconds, began))
        if said is None:
            self._end(kept, ENDED_DEADLINE)
            raise CommonCliError(f"{self.command} {_past(timeout_seconds)}", kind=errors.KIND_INTERNAL)
        hello = decode(said[0])
        if standing_form.read_state(hello) is not None:
            return kept
        # It ended before it was ready - an import that failed, an interpreter that would not start -
        # or its first line was not a hello: the one-shot's sentence for a process with no answer.
        code = reap(kept.process, self.leave_seconds if not said[0].endswith(b"\n") else 0)
        stderr = kept.stderr_text()
        self._end(kept, ENDED_NOT_READY)
        if code is None:
            raise CommonCliError(
                f"{self.command} answered without a JSON response and was stopped: {quoted(stderr, hello)}",
                kind=errors.KIND_INTERNAL)
        return read_answer(self.command, returncode=code, stdout="", stderr=stderr or hello)  # raises

    # ------------------------------------------------------------------ ending
    def _forget(self, kept: _Kept, why: str, detail: str = "") -> None:
        """Called with the condition held."""
        self._alive.discard(kept)
        self._ended[why] = self._ended.get(why, 0) + 1
        if detail:
            self._detail[why] = detail
        self._condition.notify_all()

    def _end(self, kept: _Kept, why: str, *, detail: str = "") -> None:
        kept.end()
        kept.bury()
        with self._condition:
            self._forget(kept, why, detail)

    def _retire(self, kept: _Kept) -> None:
        """A healthy process that has served its number: asked to leave, ended if it does not."""
        kept.let_go()
        if reap(kept.process, self.leave_seconds) is None:
            kept.end()
        kept.bury()
        with self._condition:
            self._forget(kept, ENDED_LIMIT)

    def close(self) -> None:
        """End every process. The free ones are asked to leave, all at once, and what has not left in
        ``leave_seconds`` is ended; one still at work is ended at once, with what it started - nobody
        is left to read its answer."""
        with self._condition:
            if self._closed:
                return
            self._closed = True
            free, self._free = self._free, []
            at_work = [kept for kept in self._alive if kept not in free]
            self._alive.clear()
            self._condition.notify_all()
        _forget_kept(self)
        for kept in free:
            kept.let_go()
        leave_by = time.monotonic() + self.leave_seconds
        for kept in free:
            if reap(kept.process, max(0.0, leave_by - time.monotonic())) is None:
                kept.end()
            kept.bury()
        for kept in at_work:
            kept.end()
            kept.bury()

    # ------------------------------------------------------------------ what it did
    def report(self) -> dict[str, Any]:
        """``{"started", "served", "ended": {why: count}, "detail": {why: the last detail said}}`` so far.
        ``ended`` counts only the processes ended before :meth:`close`."""
        with self._condition:
            return {"command": self.command, "started": self._started, "served": self._served,
                    "ended": dict(self._ended), "detail": dict(self._detail)}


def _left(timeout_seconds: int | None, began: float) -> float | None:
    return None if timeout_seconds is None else max(0.0, timeout_seconds - (time.monotonic() - began))


def _past(timeout_seconds: int | None) -> str:
    # The one-shot's words (transport.process.execute): a reader of an alert tells the two apart by
    # nothing, because nothing differs for them.
    return f"ran past its deadline of {timeout_seconds}s and was stopped"


# --------------------------------------------------------------------------- one owner per command
_KEPT: dict[str, Standing] = {}
_KEPT_LOCK = threading.Lock()


def keep(command: str, *, processes: int, max_requests: int, leave_seconds: int,
         module: str = DEFAULT_MODULE) -> Standing:
    """Keep standing processes of ``command`` in this process until the result is closed.

    Starts nothing: a process is started by the first request that needs one. One owner per command -
    a second ``keep`` while the first is open is refused, because :func:`run` could not tell whose
    processes a request is for.
    """
    standing = Standing(command, processes=processes, max_requests=max_requests, leave_seconds=leave_seconds,
                        module=module)
    with _KEPT_LOCK:
        if command in _KEPT:
            raise errors.Refused(f"standing processes of {command} are already kept in this process.")
        _KEPT[command] = standing
    # An owner that ends without closing still leaves nothing behind.
    atexit.register(standing.close)
    return standing


def _forget_kept(standing: Standing) -> None:
    with _KEPT_LOCK:
        if _KEPT.get(standing.command) is standing:
            del _KEPT[standing.command]
    atexit.unregister(standing.close)


def kept(command: str) -> Standing:
    """The standing processes kept for ``command`` in this process; :class:`NothingKept` when none are."""
    with _KEPT_LOCK:
        standing = _KEPT.get(command)
    if standing is None:
        raise NothingKept(
            f"no standing process of {command} is kept in this process: the code that sends a request "
            f"opens them first (dbabrain.transport.standing.keep). Nothing was run.")
    return standing


def run_allowing_failure(command: str, request: dict[str, Any], *,
                         timeout_seconds: int | None = None) -> tuple[bool, dict[str, Any], str]:
    """``(success, data, error)``, from one of the processes kept for ``command``."""
    return kept(command).run_allowing_failure(request, timeout_seconds=timeout_seconds)


def run(command: str, request: dict[str, Any], *, timeout_seconds: int | None = None) -> dict[str, Any]:
    """The response's ``data``, from one of the processes kept for ``command``; as
    :func:`dbabrain.transport.common_cli.run`, a failed command raises :class:`CommonCliError`."""
    return kept(command).run(request, timeout_seconds=timeout_seconds)
