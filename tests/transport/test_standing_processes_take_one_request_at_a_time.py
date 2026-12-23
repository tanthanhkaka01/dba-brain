"""A kept process is handed one request at a time, and a request that goes wrong costs only itself.

A collect pass used to start a process for every batch - an interpreter, the tool's imports and a
driver, about two hundred thousand times a day on the worker, most of them to run one statement.
Since 2.7.0.34 the pass keeps a few processes (``transport.standing``) and hands them its batches one
after another. That only replaces the old way if everything a process a request gave for free still
holds, and those are the things pinned here, against real processes speaking the protocol over real
pipes:

* a request reaches one process, and its caller gets that request's answer - never a neighbour's;
* a request is run once: after a deadline, a dead process or an unreadable answer nothing sends it
  again, and the caller is told in the words the one-shot used;
* the process that failed is ended with everything it started, and the next request gets a new one;
* no more processes exist than the owner stated, none is started that no request needed, and one
  that has served its stated number of requests is ended;
* when the owner closes, nothing is left running - a process that does not leave is ended when the
  seconds its owner stated have passed, and that number too is the owner's: the layer has none.

The process on the other end here is a small script that speaks the protocol and misbehaves on
request, so each failure is the one the test names. The real one -
``common.cli metric-batch - --standing`` - has its own tests in ``tests/common``.
"""

from __future__ import annotations

import inspect
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path

import pytest

from dbabrain.lib import process_liveness
from dbabrain.lib.common_cli import CommandSpec
from dbabrain.transport import common_cli, standing

#: Not ``metric-batch``: the suite answers that command in the test's own process (``conftest.py``), and
#: these tests are about the real thing. The layer does not care which command its processes serve.
COMMAND = "stand-in"

#: A stand-in for a command's standing form. It writes ``ran <id> <pid>`` for every request it runs,
#: so a test can count how often a request ran and where.
SCRIPT = r'''
import json, os, subprocess, sys, time

log, behaviour = sys.argv[1], sys.argv[2]


def say(value):
    sys.stdout.write((value if isinstance(value, str) else json.dumps(value)) + "\n")
    sys.stdout.flush()


def note(text):
    with open(log, "a", encoding="utf-8") as handle:
        handle.write(text + "\n")


def state(served, retire="", detail=""):
    return {"standing": {"pid": os.getpid(), "served": served, "retire": retire, "detail": detail}}


if behaviour == "ends-before-it-is-ready":
    sys.stderr.write("ImportError: No module named boom\n")
    sys.exit(3)
if behaviour == "never-ready":
    time.sleep(120)
note(f"started {os.getpid()}")
say(state(0))
served = 0
for line in sys.stdin:
    request = json.loads(line)
    do = request.get("do", "")
    note(f"ran {request['id']} {os.getpid()}")
    if do == "start-a-child":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        note(f"child {request['id']} {child.pid}")
    if do == "wait-for-file" or request.get("then") == "wait-for-file":
        while not os.path.exists(request["path"]):
            time.sleep(0.02)
    if do == "sleep" or request.get("then") == "sleep":
        time.sleep(120)
    if do == "die":
        sys.stderr.write("Fatal: the driver took the process with it\n")
        sys.stderr.flush()
        os._exit(7)
    if do == "say-something-else":
        say("this line is no response")
        say(state(served))
        continue
    if do == "refuse":
        served += 1
        say({"success": False, "operation": "metric-batch", "error": "the request names no target",
             "error_kind": "request", "data": {}})
        say(state(served))
        continue
    served += 1
    say({"success": True, "operation": "metric-batch", "error": None,
         "data": {"id": request["id"], "pid": os.getpid()}})
    if do == "say-nothing-about-itself":
        say("and this line is no state")
        continue
    say(state(served, request.get("retire", ""), request.get("detail", "")))
if behaviour == "stays-after-its-stdin-ends":
    note(f"stayed {os.getpid()}")
    time.sleep(120)
'''


@pytest.fixture
def kept(tmp_path, monkeypatch):
    """``keep(processes=, max_requests=, leave_seconds=, behaves=)`` - standing processes of the stand-in
    script. The numbers a test does not state are this fixture's, never the layer's: it has none."""
    script = tmp_path / "standing_stand_in.py"
    script.write_text(SCRIPT, encoding="utf-8")
    log = tmp_path / "ran.log"
    log.write_text("", encoding="utf-8")
    opened: list[standing.Standing] = []
    behaviour = {"now": "well"}

    def spec(command, *, module=standing.DEFAULT_MODULE):
        return CommandSpec(command=command, executable=sys.executable,
                           args=(str(script), str(log), behaviour["now"]), stdin=b"")

    monkeypatch.setattr(standing, "build_standing_command", spec)

    def keep(*, processes: int, max_requests: int = 1000, leave_seconds: int = 5,
             behaves: str = "well") -> standing.Standing:
        behaviour["now"] = behaves
        opened.append(standing.keep(COMMAND, processes=processes, max_requests=max_requests,
                                    leave_seconds=leave_seconds))
        return opened[-1]

    keep.log = log  # type: ignore[attr-defined]
    keep.behaviour = behaviour  # type: ignore[attr-defined]
    yield keep
    for one in opened:
        one.close()


def _lines(log: Path, word: str) -> list[list[str]]:
    return [line.split()[1:] for line in log.read_text(encoding="utf-8").splitlines() if line.startswith(word + " ")]


def _ran(log: Path, request_id: str) -> list[int]:
    """The processes that ran the request - one, if it ran once."""
    return [int(pid) for ran_id, pid in _lines(log, "ran") if ran_id == request_id]


def _gone(pid: int, within: float = 10.0) -> bool:
    deadline = time.monotonic() + within
    while process_liveness.is_pid_alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _wait_for(condition, within: float = 20.0) -> None:
    deadline = time.monotonic() + within
    while not condition():
        assert time.monotonic() < deadline, "the stand-in process never got there"
        time.sleep(0.02)


# --------------------------------------------------------------------------- reuse
def test_one_process_answers_request_after_request(kept):
    pool = kept(processes=4)

    answers = [standing.run(COMMAND, {"id": f"r{n}"}, timeout_seconds=30) for n in range(5)]

    assert [answer["id"] for answer in answers] == ["r0", "r1", "r2", "r3", "r4"]
    assert len({answer["pid"] for answer in answers}) == 1, "requests one after another need one process"
    assert pool.report()["started"] == 1 and pool.report()["served"] == 5


def test_a_second_process_is_started_only_when_a_request_finds_none_free(kept, tmp_path):
    pool = kept(processes=4)
    gate = tmp_path / "let-the-first-finish"
    first: dict = {}
    thread = threading.Thread(target=lambda: first.update(
        standing.run(COMMAND, {"id": "held", "do": "wait-for-file", "path": str(gate)}, timeout_seconds=60)))
    thread.start()
    _wait_for(lambda: _ran(kept.log, "held"))

    second = standing.run(COMMAND, {"id": "meanwhile"}, timeout_seconds=30)
    gate.write_text("go", encoding="utf-8")
    thread.join(30)

    assert first["id"] == "held" and second["id"] == "meanwhile"
    assert second["pid"] != first["pid"], "the first process was at work: the second request got its own"
    assert pool.report()["started"] == 2
    again = standing.run(COMMAND, {"id": "after"}, timeout_seconds=30)
    assert again["pid"] in {first["pid"], second["pid"]} and pool.report()["started"] == 2, (
        "both are free again: nothing new is started")


def test_no_more_processes_exist_than_the_owner_stated(kept, tmp_path):
    """With one process stated, a second request waits for the first - it is not given a process of
    its own, and it is not sent to the one that is at work."""
    pool = kept(processes=1)
    gate = tmp_path / "let-the-first-finish"
    answers: dict[str, dict] = {}

    def send(request):
        answers[request["id"]] = standing.run(COMMAND, request, timeout_seconds=60)

    held = threading.Thread(target=send, args=({"id": "held", "do": "wait-for-file", "path": str(gate)},))
    held.start()
    _wait_for(lambda: _ran(kept.log, "held"))
    waiting = threading.Thread(target=send, args=({"id": "waiting"},))
    waiting.start()
    time.sleep(0.5)

    assert _ran(kept.log, "waiting") == [], "the request reached a process that was still at work"
    gate.write_text("go", encoding="utf-8")
    held.join(30)
    waiting.join(30)

    assert answers["held"]["pid"] == answers["waiting"]["pid"]
    assert pool.report()["started"] == 1


def test_every_caller_gets_the_answer_to_its_own_request(kept):
    """Sixteen callers, three processes: a process handed to two callers at once would cross their
    answers on its one pipe."""
    pool = kept(processes=3)
    answers: dict[str, dict] = {}

    def send(request_id):
        answers[request_id] = standing.run(COMMAND, {"id": request_id}, timeout_seconds=60)

    threads = [threading.Thread(target=send, args=(f"r{n}",)) for n in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert {request_id: answer["id"] for request_id, answer in answers.items()} == {
        f"r{n}": f"r{n}" for n in range(16)}
    assert all(len(_ran(kept.log, f"r{n}")) == 1 for n in range(16)), "each request ran once"
    assert 1 <= pool.report()["started"] <= 3
    assert len({answer["pid"] for answer in answers.values()}) == pool.report()["started"]


def test_a_process_is_ended_after_its_stated_number_of_requests(kept):
    pool = kept(processes=1, max_requests=2)

    pids = [standing.run(COMMAND, {"id": f"r{n}"}, timeout_seconds=30)["pid"] for n in range(5)]

    assert pids[0] == pids[1] and pids[2] == pids[3], pids
    assert len(set(pids)) == 3, "two requests each, then another process"
    assert _gone(pids[0]) and _gone(pids[2])
    report = pool.report()
    assert report["started"] == 3 and report["ended"] == {standing.ENDED_LIMIT: 2}


def test_the_three_numbers_are_the_owners_to_state():
    """No default in the layer: how many processes a node keeps, for how many requests, and how long one
    is waited for on its way out, is its config - and the layer holds no number of seconds of its own."""
    for function in (standing.keep, standing.Standing.__init__):
        parameters = inspect.signature(function).parameters
        for name in ("processes", "max_requests", "leave_seconds"):
            assert parameters[name].default is inspect.Parameter.empty, (function.__qualname__, name)
    numbers = {"processes": 1, "max_requests": 10, "leave_seconds": 5}
    for name in numbers:
        for wrong in (0, -1, True, "4", 1.5, None):
            with pytest.raises(ValueError, match=name):
                standing.Standing(COMMAND, **{**numbers, name: wrong})
    assert not [name for name, value in vars(standing).items()
                if name.isupper() and isinstance(value, (int, float)) and not isinstance(value, bool)], (
        "a wait, a size or a count written into the layer is a setting nobody can read or change")


# --------------------------------------------------------------------------- a request that goes wrong
def test_a_request_past_its_deadline_costs_that_request_and_ends_the_process_with_what_it_started(kept):
    pool = kept(processes=2)
    first = standing.run(COMMAND, {"id": "fine"}, timeout_seconds=30)

    started = time.monotonic()
    with pytest.raises(common_cli.CommonCliError) as raised:
        standing.run(COMMAND, {"id": "hangs", "do": "start-a-child", "then": "sleep"}, timeout_seconds=2)

    assert str(raised.value) == f"{COMMAND} ran past its deadline of 2s and was stopped", (
        "the sentence a one-shot past its deadline is said with")
    assert raised.value.kind == "internal"
    assert time.monotonic() - started < 15
    [[_, child]] = [entry for entry in _lines(kept.log, "child") if entry[0] == "hangs"]
    assert _gone(first["pid"]), "the process that hung was ended"
    assert _gone(int(child)), "and so was the script it had started"
    after = standing.run(COMMAND, {"id": "next"}, timeout_seconds=30)
    assert after["pid"] != first["pid"], "the next request got a new process"
    assert _ran(kept.log, "hangs") == [first["pid"]], "the request that hung was run once, and never again"
    assert pool.report()["ended"] == {standing.ENDED_DEADLINE: 1}


def test_a_process_that_dies_under_a_request_is_said_as_a_one_shot_that_died(kept):
    pool = kept(processes=2)
    first = standing.run(COMMAND, {"id": "fine"}, timeout_seconds=30)

    with pytest.raises(common_cli.CommonCliError) as raised:
        standing.run(COMMAND, {"id": "fatal", "do": "die"}, timeout_seconds=30)

    assert str(raised.value) == (f"{COMMAND} exited 7 without a JSON response: "
                                 "Fatal: the driver took the process with it")
    assert raised.value.kind == "internal"
    after = standing.run(COMMAND, {"id": "next"}, timeout_seconds=30)
    assert after["id"] == "next" and after["pid"] != first["pid"]
    assert _ran(kept.log, "fatal") == [first["pid"]], "nothing sent the request that died to another process"
    assert pool.report()["ended"] == {standing.ENDED_NO_ANSWER: 1}


def test_an_answer_that_cannot_be_read_costs_that_request_and_its_process(kept):
    kept(processes=2)
    first = standing.run(COMMAND, {"id": "fine"}, timeout_seconds=30)

    with pytest.raises(common_cli.CommonCliError) as raised:
        standing.run(COMMAND, {"id": "odd", "do": "say-something-else"}, timeout_seconds=30)

    assert "without a JSON response" in str(raised.value) and "this line is no response" in str(raised.value)
    assert _gone(first["pid"]), "a process that wrote something else on its answer pipe is not asked again"
    assert standing.run(COMMAND, {"id": "next"}, timeout_seconds=30)["pid"] != first["pid"]
    assert _ran(kept.log, "odd") == [first["pid"]]


def test_a_command_that_answers_failure_is_a_failed_command_and_the_process_stays(kept):
    """``success: false`` is an answer. The caller gets the failure the one-shot would raise, and the
    process that gave it did nothing wrong."""
    pool = kept(processes=1)
    first = standing.run(COMMAND, {"id": "fine"}, timeout_seconds=30)

    with pytest.raises(common_cli.CommonCliError) as raised:
        standing.run(COMMAND, {"id": "refused", "do": "refuse"}, timeout_seconds=30)
    success, data, error = standing.run_allowing_failure(COMMAND, {"id": "again", "do": "refuse"}, timeout_seconds=30)

    assert str(raised.value) == f"{COMMAND} failed: the request names no target"
    assert (success, data, error) == (False, {}, "the request names no target"), (
        "and handed back as data to the caller that reads failures")
    assert raised.value.kind == "request"
    assert standing.run(COMMAND, {"id": "next"}, timeout_seconds=30)["pid"] == first["pid"]
    assert pool.report()["ended"] == {}


# --------------------------------------------------------------------------- a process that must go
def test_a_process_that_says_it_must_not_be_asked_again_is_ended(kept):
    pool = kept(processes=1)

    first = standing.run(COMMAND, {"id": "leaves-a-thread", "retire": "a thread a request started is still running",
                                   "detail": "winrm-192.0.2.7"}, timeout_seconds=30)
    second = standing.run(COMMAND, {"id": "next"}, timeout_seconds=30)

    assert first["id"] == "leaves-a-thread", "its own answer is good and is kept"
    assert second["pid"] != first["pid"] and _gone(first["pid"])
    report = pool.report()
    assert report["ended"] == {"a thread a request started is still running": 1}
    assert report["detail"] == {"a thread a request started is still running": "winrm-192.0.2.7"}


def test_a_process_that_says_nothing_readable_about_itself_is_ended_and_its_answer_kept(kept):
    pool = kept(processes=1)

    first = standing.run(COMMAND, {"id": "answered", "do": "say-nothing-about-itself"}, timeout_seconds=30)
    second = standing.run(COMMAND, {"id": "next"}, timeout_seconds=30)

    assert first["id"] == "answered", "the batch ran and answered: failing it would run nothing again and lose a result"
    assert second["pid"] != first["pid"] and _gone(first["pid"])
    assert pool.report()["ended"] == {standing.ENDED_NO_STATE: 1}


def test_a_process_found_dead_while_free_is_replaced_and_no_request_fails_for_it(kept):
    pool = kept(processes=1)
    first = standing.run(COMMAND, {"id": "fine"}, timeout_seconds=30)
    os.kill(first["pid"], signal.SIGTERM)
    assert _gone(first["pid"])
    # On Windows the venv's launcher stands in front of the interpreter and follows it a moment later.
    _wait_for(lambda: all(one.process.poll() is not None for one in pool._free))

    second = standing.run(COMMAND, {"id": "next"}, timeout_seconds=30)

    assert second["id"] == "next" and second["pid"] != first["pid"]
    assert pool.report()["ended"] == {standing.ENDED_WHILE_FREE: 1}, (
        "it was sent nothing, so nothing was lost and nothing is said as a failure")


# --------------------------------------------------------------------------- starting
def test_a_process_that_cannot_be_started_is_said_and_no_process_a_request_is_tried(kept, monkeypatch):
    kept(processes=2)
    stays: list[bool] = []
    real = standing.execute

    def no_interpreter(spec, *, stay=False):
        stays.append(stay)
        return real(CommandSpec(command=spec.command, executable=str(Path(sys.executable).parent / "no-such-python"),
                                args=spec.args, stdin=b""), stay=stay)

    monkeypatch.setattr(standing, "execute", no_interpreter)

    with pytest.raises(common_cli.CommonCliError) as raised:
        standing.run(COMMAND, {"id": "r0"}, timeout_seconds=30)

    assert str(raised.value).startswith(f"{COMMAND} could not run: ")
    assert stays == [True], "one start of a standing process, and nothing after it - no one-shot in its place"
    assert _ran(kept.log, "r0") == []


def test_a_process_that_ends_before_it_is_ready_is_said_with_its_exit_code(kept):
    pool = kept(processes=2, behaves="ends-before-it-is-ready")

    with pytest.raises(common_cli.CommonCliError) as raised:
        standing.run(COMMAND, {"id": "r0"}, timeout_seconds=30)

    assert str(raised.value) == (f"{COMMAND} exited 3 without a JSON response: "
                                 "ImportError: No module named boom")
    assert pool.report()["ended"] == {standing.ENDED_NOT_READY: 1}
    kept.behaviour["now"] = "well"
    assert standing.run(COMMAND, {"id": "r1"}, timeout_seconds=30)["id"] == "r1", "the next request starts another"


def test_a_process_that_never_says_it_is_ready_is_ended_at_the_requests_deadline(kept):
    kept(processes=2, behaves="never-ready")

    started = time.monotonic()
    with pytest.raises(common_cli.CommonCliError) as raised:
        standing.run(COMMAND, {"id": "r0"}, timeout_seconds=2)

    assert str(raised.value) == f"{COMMAND} ran past its deadline of 2s and was stopped"
    assert time.monotonic() - started < 15
    assert _ran(kept.log, "r0") == []


def test_processes_are_started_one_at_a_time(kept, monkeypatch):
    """Eight callers at once: while one process is starting nobody starts another, so a burst of
    short requests is served by the processes that were ready in time, not by one each."""
    pool = kept(processes=8)
    real = standing.execute
    starting = {"now": 0, "most": 0}
    lock = threading.Lock()
    real_said = standing._Kept.said

    def counted(spec, *, stay=False):
        with lock:
            starting["now"] += 1
            starting["most"] = max(starting["most"], starting["now"])
        return real(spec, stay=stay)

    def said(self, seconds):
        answer = real_said(self, seconds)
        if not getattr(self, "_counted_ready", False):
            self._counted_ready = True
            with lock:
                starting["now"] -= 1
        return answer

    monkeypatch.setattr(standing, "execute", counted)
    monkeypatch.setattr(standing._Kept, "said", said)
    threads = [threading.Thread(target=standing.run, args=(COMMAND, {"id": f"r{n}"}),
                                kwargs={"timeout_seconds": 60}) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert starting["most"] == 1, "two processes were being started at once"
    assert all(len(_ran(kept.log, f"r{n}")) == 1 for n in range(8))
    assert pool.report()["served"] == 8


# --------------------------------------------------------------------------- the owner
def test_a_request_where_no_process_is_kept_raises_and_starts_nothing(monkeypatch):
    """The code that sends a batch opens the processes first. Where it did not, the request is a
    defect to see - not a reason to go back to a process a request."""
    started: list = []
    monkeypatch.setattr(standing, "execute", lambda *args, **kwargs: started.append(args))

    with pytest.raises(standing.NothingKept, match=f"no standing process of {COMMAND} is kept"):
        standing.run(COMMAND, {"id": "r0"}, timeout_seconds=30)

    assert started == []
    assert not issubclass(standing.NothingKept, common_cli.CommonCliError), (
        "a caller that records a command's failure as a result must not record this as one")


def test_one_owner_keeps_the_processes_of_a_command(kept):
    kept(processes=1)

    with pytest.raises(RuntimeError, match="already kept"):
        standing.keep(COMMAND, processes=1, max_requests=10, leave_seconds=5)


def test_keeping_starts_nothing(kept):
    pool = kept(processes=4)

    assert pool.report()["started"] == 0 and _lines(kept.log, "started") == []


def test_closing_leaves_no_process_behind_free_or_at_work(kept, tmp_path):
    pool = kept(processes=3)
    free = standing.run(COMMAND, {"id": "free"}, timeout_seconds=30)
    failures: list[Exception] = []

    def at_work():
        try:
            standing.run(COMMAND, {"id": "busy", "do": "start-a-child", "then": "sleep"}, timeout_seconds=120)
        except common_cli.CommonCliError as exc:
            failures.append(exc)

    thread = threading.Thread(target=at_work)
    thread.start()
    _wait_for(lambda: [entry for entry in _lines(kept.log, "child") if entry[0] == "busy"])
    [[_, child]] = [entry for entry in _lines(kept.log, "child") if entry[0] == "busy"]
    busy = _ran(kept.log, "busy")[0]

    pool.close()
    thread.join(30)

    assert _gone(free["pid"]) and _gone(busy) and _gone(int(child))
    assert len(failures) == 1, "the request that was running is told it got no answer"
    with pytest.raises(standing.NothingKept):
        standing.run(COMMAND, {"id": "late"}, timeout_seconds=5)
    assert _ran(kept.log, "busy") == [busy] and _ran(kept.log, "late") == []


def test_a_process_that_does_not_leave_is_ended_when_the_stated_seconds_have_passed_and_not_before(kept):
    """Asked to leave - its stdin closed - it stays. The owner waits the seconds its node stated, no
    fewer, and then ends it: the wait is the node's number, and the process is not left behind."""
    pool = kept(processes=1, leave_seconds=2, behaves="stays-after-its-stdin-ends")
    pid = standing.run(COMMAND, {"id": "r0"}, timeout_seconds=30)["pid"]

    began = time.monotonic()
    pool.close()
    waited = time.monotonic() - began

    assert _lines(kept.log, "stayed") == [[str(pid)]], "it read the end of its stdin and stayed"
    assert waited >= 2, f"ended after {waited:.2f}s: sooner than the 2 seconds stated"
    assert _gone(pid)


def test_a_process_that_leaves_when_asked_is_not_waited_for(kept):
    """The stated seconds are the most a process is waited for, not a pause every close pays."""
    pool = kept(processes=1, leave_seconds=120)
    pid = standing.run(COMMAND, {"id": "r0"}, timeout_seconds=30)["pid"]

    began = time.monotonic()
    pool.close()

    assert time.monotonic() - began < 60 and _gone(pid)


def test_a_closed_owner_can_be_followed_by_another(kept):
    kept(processes=1).close()

    pool = kept(processes=1)

    assert standing.run(COMMAND, {"id": "r0"}, timeout_seconds=30)["id"] == "r0"
    assert pool.report()["started"] == 1


#: An owner that is killed: two real ``metric-batch`` processes kept, one in the middle of a batch whose
#: script is running, one free - and then gone, with no close, no ``atexit`` and no ``finally``.
OWNER_THAT_DIES = r'''
import json, os, sys, threading, time

from dbabrain.transport import standing

script, script_pid = sys.argv[1], sys.argv[2]
kept = standing.keep("metric-batch", processes=2, max_requests=100, leave_seconds=5)
slow = {"target": {"target_id": "THIS-NODE"}, "items": [
    {"id": "SLOW", "kind": "local", "path": script, "argv": [sys.executable, script, script_pid],
     "timeout_seconds": 300}]}
threading.Thread(target=lambda: kept.run(slow, timeout_seconds=300), daemon=True).start()
deadline = time.monotonic() + 60
while not (os.path.exists(script_pid) and open(script_pid).read().strip()):
    if time.monotonic() > deadline:
        sys.exit("the batch never started its script")
    time.sleep(0.02)
kept.run({"target": {"target_id": "THIS-NODE"}, "items": []}, timeout_seconds=60)  # a second process, left free
print(json.dumps({"kept": sorted(one.pid for one in kept._alive), "report": kept.report()}), flush=True)
os._exit(1)
'''


def test_an_owner_that_dies_without_closing_leaves_no_process_behind(tmp_path):
    """A pass can be killed alone - by a person, by the kernel. Its kept processes are then nobody's:
    the free one reads the end of its stdin and leaves, and the one in the middle of a batch ends the
    script it started and itself rather than finish the batch for a pass that is gone."""
    repo = Path(__file__).resolve().parents[2]
    script = tmp_path / "slow_collector.py"
    script.write_text("import os, sys, time\n"
                      "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
                      "time.sleep(120)\n", encoding="utf-8")
    owner = tmp_path / "owner.py"
    owner.write_text(OWNER_THAT_DIES, encoding="utf-8")
    script_pid = tmp_path / "script.pid"

    import subprocess

    died = subprocess.run([sys.executable, str(owner), str(script), str(script_pid)], capture_output=True,
                          text=True, cwd=repo, env={**os.environ, "PYTHONPATH": str(repo)}, timeout=180)

    assert died.returncode == 1, died.stderr
    said = json.loads(died.stdout)
    assert len(said["kept"]) == 2 and said["report"]["started"] == 2, "one at work and one free, as the test means"
    for pid in said["kept"]:
        assert _gone(pid, within=20), "a kept process outlived the owner that died"
    assert _gone(int(script_pid.read_text()), within=20), "the script of the batch it was running outlived it too"


# --------------------------------------------------------------------------- the layer
def test_the_standing_command_line_carries_no_request():
    """What a standing process is asked reaches it on its stdin, a line at a time - never argv,
    which anyone who can list processes can read (R14)."""
    from dbabrain.lib import common_cli as built

    spec = built.build_standing_command("metric-batch")

    assert spec.argv == [sys.executable, "-m", "dbabrain.common.cli", "metric-batch", "-", "--standing"]
    assert spec.stdin == b"" and spec.timeout_seconds is None
    with pytest.raises(ValueError):
        built.build_standing_command("metric-batch", module="dbabrain.metrics.cli")


def test_a_request_is_one_line_whatever_it_holds():
    from dbabrain.lib import standing_form

    line = standing_form.request_line({"sql": "SELECT 1\nFROM dual\r\n", "note": "an em dash — and a line\u2028separator"})

    assert line.endswith(b"\n") and line.count(b"\n") == 1 and b"\r" not in line
    assert json.loads(line) == {"sql": "SELECT 1\nFROM dual\r\n", "note": "an em dash — and a line\u2028separator"}
    with pytest.raises(UnicodeEncodeError):
        standing_form.request_line({"note": "a lone surrogate \udc97"})
