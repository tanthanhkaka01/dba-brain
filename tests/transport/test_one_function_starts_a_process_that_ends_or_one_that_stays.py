"""One function of the transport starts a process - the kind that answers and ends, and the kind that stays.

`transport/process.py::execute` is the one place a call to `common` or `db` becomes a process (R40):
one place to read to know which pipes it gets, what it inherits, and what is said when it cannot
start. Since 2.7.0.34 a collect pass keeps `metric-batch` processes that stay, and they are started
by that same function - with `stay=True` - rather than by a second one beside it. So the function
now has two endings, and each is held here:

* a one-shot is handed its request, waited for and read, as it always was;
* a process that stays is returned running, with nothing written to it and no deadline on it:
  its requests and its end belong to `transport.standing`;
* either way, a process that cannot be started is a result that says so, never an exception.
"""

from __future__ import annotations

import sys
from pathlib import Path

from dbabrain.lib.common_cli import CommandSpec
from dbabrain.transport import process as transport_process

ECHO = "import sys; data = sys.stdin.buffer.read(); sys.stdout.buffer.write(data.upper()); sys.stderr.write('noted')"
WAITS = "import sys; sys.stdout.write('ready\\n'); sys.stdout.flush(); sys.stdin.read()"


def _spec(code: str, *, stdin: bytes = b"", timeout: int | None = None, executable: str = sys.executable):
    return CommandSpec(command="probe", executable=executable, args=("-c", code), stdin=stdin,
                       timeout_seconds=timeout)


def test_a_one_shot_is_handed_its_request_waited_for_and_read():
    result = transport_process.execute(_spec(ECHO, stdin=b"a request"))

    assert (result.returncode, result.stdout, result.stderr, result.error) == (0, "A REQUEST", "noted", "")
    assert result.process is None, "it has ended: there is nothing to hand on"


def test_a_process_that_stays_is_returned_running_and_unasked():
    result = transport_process.execute(_spec(WAITS, stdin=b"never written by execute", timeout=1), stay=True)
    process = result.process
    try:
        assert (result.returncode, result.error) == (None, "")
        assert process.stdout.readline().strip() == b"ready"
        # The spec's deadline is a one-shot's: a process that stays is not ended by it.
        assert transport_process.reap(process, 1.5) is None, "it is still running, waiting for its owner"
        process.stdin.close()
        assert transport_process.reap(process, 30) == 0, "the end of its stdin is its end"
        assert process.stderr.read() == b""
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(10)
        process.stdout.close()
        process.stderr.close()


def test_a_process_that_cannot_be_started_is_a_result_that_says_so_in_either_form():
    nowhere = str(Path(sys.executable).parent / "no-such-interpreter")

    for stay in (False, True):
        result = transport_process.execute(_spec(ECHO, executable=nowhere), stay=stay)

        assert result.returncode is None and result.process is None
        assert result.error.startswith("could not run: ")
