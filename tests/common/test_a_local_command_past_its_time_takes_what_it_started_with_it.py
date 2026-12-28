"""A command that ran past its time on this machine is ended with everything it started, not alone.

A command of ``method: local`` is often a shell, and what works is under it: a database client, a script, a copy. Ended alone it left
that running for an answer nobody reads any more - the statement on the server, the files half written - and the message said the
command had timed out, as if it were over.

Real processes: a parent that starts a child, and a child that writes a line every tenth of a second for as long as it lives.
"""

from __future__ import annotations

import sys
import time

import pytest

from dbabrain.common import remote_exec
from dbabrain.lib import process_liveness

CHILD = "import sys,time\nwhile True:\n    open(sys.argv[1],'a').write('x'); time.sleep(0.1)"
PARENT = ("import subprocess,sys,time\nprint('started', flush=True)\n"
          "p=subprocess.Popen([sys.executable,'-c',sys.argv[2],sys.argv[1]])\nopen(sys.argv[1]+'.pid','w').write(str(p.pid))\n"
          "time.sleep(float(sys.argv[3]))\nprint('done', flush=True)\np.kill()")


def _session():
    return remote_exec.LocalSession(remote_exec.RemoteAccess(method="local", host="localhost"))


@pytest.mark.parametrize("on_output", [None, [].append], ids=["read whole", "read line by line"])
def test_what_it_started_ends_with_it_and_what_it_said_is_kept(tmp_path, on_output):
    alive = tmp_path / "alive"
    begun = time.monotonic()
    with pytest.raises(remote_exec.RemoteCommandTimeoutError, match="timed out after 3 seconds") as stopped:
        _session().run([sys.executable, "-c", PARENT, str(alive), CHILD, "60"], timeout_seconds=3, on_output=on_output)
    assert time.monotonic() - begun < 20, "its pipes, which the child holds too, are not waited for"
    assert "started" in stopped.value.stdout and "Still running" not in str(stopped.value)
    child = int((tmp_path / "alive.pid").read_text())
    assert not process_liveness.is_pid_alive(child)
    size = alive.stat().st_size
    time.sleep(0.5)
    assert alive.stat().st_size == size, "nothing writes on"


@pytest.mark.parametrize("on_output", [None, [].append], ids=["read whole", "read line by line"])
def test_a_command_that_ends_in_time_is_as_it_was(tmp_path, on_output):
    result = _session().run([sys.executable, "-c", "import sys; print(sys.stdin.read().upper()); print('bad', file=sys.stderr); sys.exit(4)"],
                            timeout_seconds=30, stdin="said", on_output=on_output)
    assert (result.exit_code, result.stdout.strip(), result.stderr.strip()) == (4, "SAID", "bad")


def test_one_that_could_not_be_ended_is_named():
    assert remote_exec._past_its_time(9, [41, 42]) == "Local command timed out after 9 seconds. Still running after it was stopped: pid 41, 42."
