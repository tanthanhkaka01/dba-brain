"""What an app prints reaches a file while it runs, and a run that is stopped keeps what it had said.

On 2026-12-24 a deploy whose output went to a file had moved the schedule to the new node, and that node had worked
for two minutes, before the file held a word: Python writes line by line to a terminal alone, and holds 8 KB back from
anything else. The same buffer is lost whole when a process is stopped, so the log of a run that ran past its timeout -
the one a person has to read - was empty wherever `PYTHONUNBUFFERED` is not set, which is every node but the image's.
"""

import importlib
import io
import subprocess
import sys
import time

import pytest

from dbabrain import cli
from dbabrain.lib.stdout_lines import line_by_line

#: `mcp serve` speaks the protocol on stdout, and `common.cli` prints one answer there: both say why in the module.
NOT_ASKED = {"mcp", "common"}


def _as_a_file() -> io.TextIOWrapper:
    """A stdout as Python makes it for a file or a pipe."""
    stream = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    assert not stream.line_buffering
    return stream


@pytest.mark.parametrize("app", sorted(set(cli.installed_apps()) - NOT_ASKED))
def test_an_app_writes_each_line_out_as_it_prints_it(app, monkeypatch):
    stream = _as_a_file()
    monkeypatch.setattr(sys, "stdout", stream)

    with pytest.raises(SystemExit):
        importlib.import_module(cli.installed_apps()[app]).main(["--help"])

    assert stream.line_buffering, f"{app}: its lines wait in a buffer when its output goes to a file"


def test_a_line_is_out_before_the_next_one_is_printed():
    stream = _as_a_file()
    line_by_line(stream)

    stream.write("node a stands by on the new image\n")

    assert stream.buffer.getvalue().split() == b"node a stands by on the new image".split()


def test_a_run_that_is_stopped_keeps_what_it_had_said(tmp_path):
    said = tmp_path / "run.log"
    program = ("import time; from dbabrain.lib.stdout_lines import line_by_line; line_by_line(); "
               "print('step 1 of 2'); time.sleep(60)")
    with said.open("w") as out:
        run = subprocess.Popen([sys.executable, "-c", program], stdout=out)
        try:
            until = time.monotonic() + 30
            while not said.read_text() and time.monotonic() < until:
                time.sleep(0.05)
        finally:
            run.kill()
            run.wait()

    assert said.read_text().strip() == "step 1 of 2"


def test_a_stream_that_cannot_be_told_is_left_as_it_is(monkeypatch):
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stream)

    line_by_line()

    assert sys.stdout is stream
