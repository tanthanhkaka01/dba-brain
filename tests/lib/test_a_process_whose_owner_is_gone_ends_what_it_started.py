"""A process that learns nobody is waiting for it ends what it started - and only that.

A standing `metric-batch` process (2.7.0.34) may be in the middle of a batch when the pass that owns
it is killed alone. The batch's answer has no reader any more, so the process ends itself rather than
finish it - and before it does, it ends what the batch started: a collector script, and whatever that
script started. Left running, they would outlive both the pass and the process, which is the kind of
leftover a deploy or a restart must never leave.

`lib.process_liveness.stop_own_children` is that step. It runs here in a process of its own, because
what it ends is "everything this process started" - and the process running this suite has started
things too.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from dbabrain.lib import process_liveness

REPO = Path(__file__).resolve().parents[2]

#: Starts a child that starts a child of its own, ends them, and says what it ended - still alive to say it.
OWNER = r'''
import json, os, subprocess, sys, time

from dbabrain.lib import process_liveness

grandchild_file = sys.argv[1]
child = subprocess.Popen([sys.executable, "-c",
                          "import subprocess, sys, time;"
                          "inner = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)']);"
                          f"open({grandchild_file!r}, 'w').write(str(inner.pid));"
                          "time.sleep(120)"])
deadline = time.monotonic() + 30
while not (os.path.exists(grandchild_file) and open(grandchild_file).read().strip()):
    if time.monotonic() > deadline:
        sys.exit("the child never started its own")
    time.sleep(0.02)
ended = process_liveness.stop_own_children()
print(json.dumps({"own": os.getpid(), "child": child.pid, "grandchild": int(open(grandchild_file).read()),
                  "ended": ended}))
'''


def _gone(pid: int, within: float = 10.0) -> bool:
    deadline = time.monotonic() + within
    while process_liveness.is_pid_alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _run(tmp_path, code: str) -> dict:
    script = tmp_path / "owner.py"
    script.write_text(code, encoding="utf-8")
    completed = subprocess.run([sys.executable, str(script), str(tmp_path / "grandchild.pid")],
                               capture_output=True, text=True, cwd=REPO, timeout=120)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_it_ends_what_it_started_and_what_that_started_and_not_itself(tmp_path):
    said = _run(tmp_path, OWNER)

    assert said["grandchild"] in said["ended"], "the script's own child is found by who started whom"
    assert said["own"] not in said["ended"], "the process itself lived to say what it ended"
    assert _gone(said["child"]) and _gone(said["grandchild"])


def test_a_process_that_started_nothing_ends_nothing(tmp_path):
    said = _run(tmp_path, "import json\n"
                          "from dbabrain.lib import process_liveness\n"
                          "print(json.dumps({'ended': process_liveness.stop_own_children()}))\n")

    assert said == {"ended": []}
