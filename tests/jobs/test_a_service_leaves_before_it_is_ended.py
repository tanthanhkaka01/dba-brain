"""A service whose node lost the scheduler's lease is asked to stop, and finishes what it holds before it ends.

The link to dbabrain.dev is the one such service: people's calls are on it. Until 2.9 the daemon ended it the moment the
lease had gone, so each deploy of a two-node estate cut every call in flight - and the other node waited for the row to
close before it opened a link of its own. The operator, 2026-12-24: *it runs HA already, why is it cut? It should not be.*

Where this fails without anybody noticing:

- the service is asked and its process ends well, exit 0: closed as `done`, a command that runs once is never started
  again, and the estate is left with no link at all;
- the pass waits for the service: no renewal, no scan, for as long as one slow call takes;
- the signal goes to the whole group, as a stop does: the program is asked to finish its calls and what runs them is killed;
- the shell in front of the program is signalled instead of it: the shell is gone, the program runs on, and nobody watches it.

What the link itself does when it is asked is tests/mcp/test_a_link_that_moves_loses_no_call.py.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time

import pytest
from test_a_node_schedules_only_while_it_holds_the_lease import World, _record, _rows, estate, world  # noqa: F401

from dbabrain.jobs import daemon
from dbabrain.lib import app_timeout, process_liveness

LINK = "APP-MCP-CONNECT"


def _link(**more) -> dict:
    record = _record(LINK, on_standby=False, beside=True, timeout=0)
    record["time_window"].update(repeat_interval=0, retry_interval=60)
    return {**record, **more}


@pytest.fixture
def moved(world: World, estate, monkeypatch):  # noqa: F811
    """node-a ran the link and node-b has the lease now; the next scan of node-a learns it. ``asked``: whom it asked to stop."""
    (estate.data / "app_commands.json").write_text(json.dumps({"app_commands": [
        _link(), _record("APP-WEBHOST", on_standby=True, timeout=0)]}), encoding="utf-8")
    asked: list[int] = []
    monkeypatch.setattr(daemon, "ask_process_to_stop", lambda pid, *, started: asked.append(pid) or True)
    holder, standby = world.keeper("node-a"), world.keeper("node-b")
    holder.start()
    standby.start()
    running: dict = {}
    assert estate.scan(holder, running) == {LINK, "APP-WEBHOST"}
    link = next(one.process for one in running.values() if one.app_command.app_command_id == LINK)
    world.pass_time(10)
    holder.tick()
    world.store.scheduler_handover_ask(to_node="node-b", asked_by="test", lease_seconds=60)
    standby.tick()
    assert standby.holds()
    world.pass_time(10)
    estate.holder, estate.standby, estate.running, estate.link, estate.asked = holder, standby, running, link, asked
    return estate


def _link_rows(world) -> list[tuple[str, dict]]:  # noqa: F811
    return [(status, metadata) for code, status, metadata in _rows(world) if code == LINK]


def test_it_is_asked_once_and_the_pass_goes_on_with_its_row_open(world, moved):  # noqa: F811
    for _pass in range(3):
        assert LINK in moved.scan(moved.holder, moved.running)
        world.pass_time(1)

    assert moved.asked == [moved.link.pid], "asked once, not at every pass"
    assert moved.stopped == [], "and nothing was ended"
    assert _link_rows(world)[0][0] == "running", "a deploy that waits for this node's runs waits for its answers too"


def test_one_that_ended_by_itself_is_closed_as_a_run_the_schedule_starts_again(world, moved):  # noqa: F811
    moved.scan(moved.holder, moved.running)
    moved.link.returncode = 0
    world.pass_time(1)

    assert moved.scan(moved.holder, moved.running) == {"APP-WEBHOST"}

    status, metadata = _link_rows(world)[0]
    assert status == "timeout", "`done` is the word after which a command that runs once never starts again"
    assert metadata["outside_the_lease"] is True and metadata["left_by_itself"] is True
    assert "node-b" in metadata["reason"] and metadata["lease_number"] == 1


def test_one_still_there_when_its_stated_time_is_over_is_ended(world, moved):  # noqa: F811
    moved.scan(moved.holder, moved.running)
    world.pass_time(119)
    moved.scan(moved.holder, moved.running)
    assert moved.stopped == []

    world.pass_time(1)
    assert moved.scan(moved.holder, moved.running) == {"APP-WEBHOST"}

    assert moved.stopped == [moved.link.pid]
    status, metadata = _link_rows(world)[0]
    assert status == "timeout" and metadata["left_by_itself"] is False


def test_one_that_cannot_be_asked_is_ended_at_once_as_every_service_was(world, moved, monkeypatch):  # noqa: F811
    monkeypatch.setattr(daemon, "ask_process_to_stop", lambda pid, *, started: False)

    assert moved.scan(moved.holder, moved.running) == {"APP-WEBHOST"}

    assert moved.stopped == [moved.link.pid] and _link_rows(world)[0][0] == "timeout"


def test_a_node_that_gives_no_time_ends_it_at_once_and_asks_nothing(world, moved, monkeypatch):  # noqa: F811
    from dataclasses import replace

    moved.holder.settings = replace(moved.holder.settings, service_leave_seconds=0)

    moved.scan(moved.holder, moved.running)

    assert moved.stopped == [moved.link.pid] and moved.asked == []


def test_a_lease_that_comes_back_does_not_keep_a_service_that_is_leaving(world, estate, monkeypatch):  # noqa: F811
    """The holder could not reach the store, stopped believing, asked its link to stop - and the store answers again, the lease
    still its own under the same number. The link takes nothing any more: left running, it would be a link in name - so one that
    does not end by itself is ended when its time is over, though the lease is there."""
    (estate.data / "app_commands.json").write_text(json.dumps({"app_commands": [_link()]}), encoding="utf-8")
    monkeypatch.setattr(daemon, "ask_process_to_stop", lambda pid, *, started: True)
    alone = world.keeper("node-a")
    alone.start()
    running: dict = {}
    estate.scan(alone, running)
    (link,) = running.values()
    world.pass_time(70)
    alone._view.lost()
    daemon.stop_runs_outside_the_lease(lease=alone, store=world.store, logger=None, running_commands=running)
    assert link.asked_to_stop
    alone._next_tick = None

    assert estate.scan(alone, running) == {LINK} and alone.holds()
    assert estate.stopped == []
    for _renewal in range(12):   # the lease is renewed all the while; the link never ends by itself
        world.pass_time(10)
        alone.tick()
    assert alone.holds()
    with world.store.connect() as conn:   # it had run since long before: the retry is counted from its start
        conn.execute("UPDATE job_runs SET started_at = '2026-12-22T03:00:00Z'")

    assert estate.scan(alone, running) == {LINK}
    assert estate.stopped == [link.process.pid]
    assert next(iter(running.values())).process is not link.process, "a new one, on the same node"


def test_the_new_holder_opens_its_link_beside_the_one_that_leaves_and_waits_out_no_retry(world, moved, monkeypatch):  # noqa: F811
    """The run it finds began a moment ago and is open. A command that runs once is tried again `retry_interval` after its last
    start, here a minute: that is for one that fails, and it would have been a minute with no link."""
    monkeypatch.setattr(daemon.socket, "gethostname", lambda: "host-of-node-b")

    started = moved.scan(moved.standby, {})

    assert LINK in started
    assert [status for status, _metadata in _link_rows(world)] == ["running", "running"]


def test_only_a_service_of_the_lease_is_told_how_long_it_may_leave(world, estate):  # noqa: F811
    (estate.data / "app_commands.json").write_text(json.dumps({"app_commands": [
        _link(), _record("APP-METRICS", on_standby=False), _record("APP-WEBHOST", on_standby=True, timeout=0)]}), encoding="utf-8")
    alone = world.keeper("node-a")
    alone.start()

    estate.scan(alone, {})

    told = [child.env.get(app_timeout.APP_LEAVE_ENV_VAR) for child in estate.started]
    assert told == ["120", None, None], "the console is every node's and a command with a timeout is given handover_wait_seconds"
    assert app_timeout.leave_seconds({app_timeout.APP_LEAVE_ENV_VAR: "120"}) == 120
    assert app_timeout.leave_seconds({}) is None, "a process started by hand is given none"


def test_a_pid_that_is_somebody_elses_now_is_not_asked():
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], **process_liveness.own_group_kwargs())
    try:
        assert process_liveness.ask_process_to_stop(process.pid, started="another start") is False
        assert process_liveness.ask_process_to_stop(process.pid, started=None) is False
        time.sleep(0.2)
        assert process.poll() is None
    finally:
        process.kill()
        process.wait()


#: A service: it starts a worker of its own, writes both pids down, and on SIGTERM waits for the worker's end before its own.
SERVICE = """
import signal, subprocess, sys, time
worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2); open(r'{done}', 'w').write('finished')"])
asked = []
signal.signal(signal.SIGTERM, lambda *_a: asked.append(1))
open(r'{ready}', 'w').write('ready')
while not asked:
    time.sleep(0.05)
sys.exit(7 if worker.wait() == 0 else 9)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signal that asks a process to end")
@pytest.mark.parametrize("line", ["{python} {script}", "{python} {script}; exit $?"], ids=["the shell becomes the program", "the shell waits before it"])
def test_the_program_alone_is_asked_and_what_it_works_with_is_left_to_it(tmp_path, line):
    ready, done, script = tmp_path / "ready", tmp_path / "done", tmp_path / "service.py"
    script.write_text(SERVICE.format(ready=ready, done=done), encoding="utf-8")
    process = subprocess.Popen(line.format(python=sys.executable, script=script), shell=True, **process_liveness.own_group_kwargs())
    marker = process_liveness.child_start_marker(process.pid)
    deadline = time.monotonic() + 20
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.05)

    assert process_liveness.ask_process_to_stop(process.pid, started=marker) is True

    time.sleep(0.3)
    assert process.poll() is None, "it is still finishing, and the process the daemon watches says so"
    assert process.wait(20) == 7, "its worker was not killed under it, and its own end is what the daemon reads"
    assert done.read_text(encoding="utf-8") == "finished"
