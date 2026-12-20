"""SQL task 42 KILLs and orakills one session at a time and stops at the first doubt - from a spec, not code.

What 2026-12-12 proved by hand on .236 (50 of 50, ``processes`` 541 -> 482) and what August proved the other way:
``KILL SESSION`` alone leaves the session's thread in oracle.exe holding a ``processes`` slot until a restart. The
task's work is a spec (``042_kill_idle_sessions.steps.json``: a list query, then per row a KILL block, the thread
before, orakill, the thread after) run by the generic ``assets/tasks/python/sql_and_host_steps.py`` - the operator,
2026-12-12: *no hard-coding; a similar SQL task that runs WMI and SQL must need no code change*. So what is held here
is both: the generic runner's rules (values stated, never guessed; a row's value inlined only as a plain token; the
first failed step stops the run) and task 42's spec under them (never orakill a session whose KILL did not pass,
never go on past a thread that did not leave, never two sessions at once, the list read before anything is killed).
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "assets" / "tasks" / "python" / "sql_and_host_steps.py"
SPEC = ROOT / "assets" / "tasks" / "oracle" / "oracle8i_lbr_idle_ltr" / "042_kill_idle_sessions.steps.json"
if not (SCRIPT.exists() and SPEC.exists()):
    pytest.skip("the program and the spec are the operator's own SQL task (assets/) and do not ship",
                allow_module_level=True)

VALUES = {"username": "LTR", "min_idle_seconds": "86400", "max_sessions": "50", "exclude_machine": "LAB-HOST01",
          "instance": "LBR", "oracle_home": "d:\\oracle\\ora81", "wait_pings": "4", "dry_run": "0"}
COLUMNS = ["SID", "SERIAL_NO", "PID", "SPID", "PADDR", "USERNAME", "OSUSER", "MACHINE", "TERMINAL", "PROGRAM",
           "CLIENT_PROCESS", "LOGON_TIME", "IDLE_SECONDS", "IDLE_DAYS"]
LISTED = [[74, 9, 77, "17536", "1C344090", "LTR", "u1", "DOMAIN\\F1-PPC06", "T1", "cut.exe", "9352:2752",
           "2026-11-19 10:15:19", 1930831, 22.35],
          [73, 9, 75, "17004", "1C343A40", "LTR", "u1", "DOMAIN\\F1-PPC06", "T1", "cut.exe", "17164:915",
           "2026-11-19 10:14:40", 1930779, 22.35]]
HANDED = {"connection": {"server_id": "ORA8", "username": "sys", "password": "pw",
                         "sql_access": {"method": "api", "secret_ref": "BRIDGE"}},
          "sql_secrets": {"BRIDGE": "s"},
          "host_connection": {"server_id": "ORA8", "method": "wmi", "username": "dba", "password": "hpw"}}


def _load():
    spec = importlib.util.spec_from_file_location("sql_and_host_steps", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _spid_of(text: str) -> str:
    return text.split(" and Handle='")[1].split("'")[0]


class Host:
    """The bridge and the host, as the program reaches them through run-sql and run-cmd."""

    def __init__(self, *, listed=LISTED, pids="ProcessId\r\n2016\r\n", kill_fails=(), thread_stays=(),
                 thread_missing=(), rpc_failures=0):
        self.listed, self.pids, self.rpc_failures = listed, pids, rpc_failures
        self.kill_fails, self.thread_stays, self.thread_missing = set(kill_fails), set(thread_stays), set(thread_missing)
        self.calls: list[tuple[str, str]] = []
        self.killed: set[str] = set()

    def _thread(self, spid: str) -> str:
        present = spid not in self.thread_missing and (spid not in self.killed or spid in self.thread_stays)
        return f"Handle  ThreadState\r\r\n{spid}   5\r\r\n" if present else "No Instance(s) Available.\r\r\n"

    def __call__(self, command, request, timeout_seconds=None):
        if command == "run-sql":
            text = request["sql_text"]
            self.calls.append(("sql", text))
            assert request["secrets"] == {"BRIDGE": "s"} and request["connection"]["password"] == "pw"
            if "ROWNUM" in text:
                return True, {"columns": COLUMNS, "rows": self.listed}, ""
            spid = text.split("p.spid = '")[1].split("'")[0]
            if spid in self.kill_fails:
                return False, {}, "ORA-20001: precheck failed"
            return True, {"columns": [], "rows": []}, ""
        text = request["command"]
        self.calls.append(("cmd", text))
        if self.rpc_failures and "Win32_Thread" in text and "ping" not in text:
            self.rpc_failures -= 1
            return False, {}, "WMI query failed: The remote procedure call failed and did not execute. (0x800706BF)"
        assert request["access"]["password"] == "hpw" and request["assume_yes"] is True
        if "name='oracle.exe'" in text:
            return True, {"stdout": self.pids}, ""
        if "orakill.exe" in text:
            spid = text.rsplit(" ", 1)[1]
            self.killed.add(spid)
            return True, {"stdout": f"ORAKILL_AT Sat 12/12/2026 11:29:47.10 \r\n\r\nKill of thread id {spid} in "
                                    "instance LBR successfully signalled.\r\n"}, ""
        return True, {"stdout": self._thread(_spid_of(text))}, ""


def _main(host, spec=SPEC, **values):
    out = io.StringIO()
    argv = ["--spec", str(spec), *[item for name, value in {**VALUES, **values}.items()
                                   for item in ("--set", f"{name}={value}")]]
    with contextlib.redirect_stdout(out):
        code = _load().main(argv, stdin=io.StringIO(json.dumps(HANDED)), call=host)
    return code, (json.loads(out.getvalue()) if out.getvalue() else None)


def _steps(host):
    named = []
    for kind, text in host.calls:
        if kind == "sql":
            named.append("list" if "ROWNUM" in text else "kill " + text.split("p.spid = '")[1][:5])
        elif "name='oracle.exe'" in text:
            named.append("pid")
        elif "orakill.exe" in text:
            named.append("orakill " + text.rsplit(" ", 1)[1])
        else:
            named.append(("after " if "ping" in text else "before ") + _spid_of(text))
    return named


# ------------------------------------------------------------------ task 42, under its spec

def test_each_session_is_killed_and_orakilled_before_the_next_is_touched():
    host = Host()

    code, document = _main(host)

    assert code == 0
    assert _steps(host) == ["list", "pid", "kill 17536", "before 17536", "orakill 17536", "after 17536",
                            "kill 17004", "before 17004", "orakill 17004", "after 17004"]
    first = document["data"][0]
    assert first["result"] == "done" and document["data"][1]["result"] == "done"
    assert (first["machine"], first["program"], first["idle_days"]) == ("DOMAIN\\F1-PPC06", "cut.exe", 22.35)
    assert (first["kill"], first["thread_before"], first["thread_after"]) == ("pass", "present", "gone")
    assert first["thread_state_before"] == "5"
    assert "successfully signalled" in first["orakill_said"] and "12/12/2026" in first["orakill_at"]


def test_the_values_reach_the_sql_and_the_commands_and_nothing_else_is_written_in():
    host = Host(pids="ProcessId\r\n1616\r\n")

    _main(host, username="APP", min_idle_seconds="7200", instance="ORCL", oracle_home="e:\\ora\\home")

    listing = host.calls[0][1]
    assert "s.username = 'APP'" in listing and "last_call_et >= 7200" in listing and "ROWNUM <= 50" in listing
    commands = [text for kind, text in host.calls if kind == "cmd"]
    assert any("e:\\ora\\home\\bin\\orakill.exe ORCL 17536" in text for text in commands)
    assert all("ProcessHandle='1616'" in text for text in commands if "Win32_Thread" in text)


def test_a_kill_that_does_not_pass_stops_the_run_and_nothing_is_orakilled():
    host = Host(kill_fails={"17536"})

    code, document = _main(host)

    assert code == 2
    assert _steps(host) == ["list", "pid", "kill 17536"]
    assert document["data"][0]["result"].startswith("STOPPED") and len(document["data"]) == 1


def test_a_thread_that_stays_after_orakill_is_read_again_then_stops_the_run():
    host = Host(thread_stays={"17536"})

    code, _ = _main(host)

    assert code == 2
    assert _steps(host)[-2:] == ["after 17536", "after 17536"]
    assert "kill 17004" not in _steps(host)


def test_a_wmi_call_that_fails_between_the_kill_and_the_orakill_is_tried_again(monkeypatch):
    """.236, 2026-12-12: an RPC error on the thread check stopped the run with session 75,317 KILLed and its thread
    not orakilled - the orphan the task exists to clear (orakilled by hand at 14:39)."""
    module = _load()
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    host = Host(rpc_failures=2)
    out = io.StringIO()
    argv = ["--spec", str(SPEC), *[item for name, value in VALUES.items() for item in ("--set", f"{name}={value}")]]
    with contextlib.redirect_stdout(out):
        code = module.main(argv, stdin=io.StringIO(json.dumps(HANDED)), call=host)

    assert code == 0
    assert [row["result"] for row in json.loads(out.getvalue())["data"]] == ["done", "done"]
    assert _steps(host)[2:6] == ["kill 17536", "before 17536", "before 17536", "before 17536"]


def test_a_killed_session_whose_thread_is_not_there_is_not_orakilled():
    host = Host(thread_missing={"17536"})

    code, _ = _main(host)

    assert code == 2
    assert not [step for step in _steps(host) if step.startswith("orakill")]


def test_two_oracle_processes_stop_the_run_before_any_kill():
    host = Host(pids="ProcessId\r\n2016\r\n3100\r\n")

    code, _ = _main(host)

    assert code == 2 and _steps(host) == ["list", "pid"]


def test_none_listed_is_a_run_with_nothing_to_do():
    host = Host(listed=[])

    code, document = _main(host)

    assert code == 0 and document["data"] == [] and _steps(host) == ["list"]


def test_a_dry_run_reads_the_threads_and_kills_nothing():
    host = Host()

    code, document = _main(host, dry_run="1")

    assert code == 0
    assert _steps(host) == ["list", "pid", "before 17536", "before 17004"]
    assert [row["result"] for row in document["data"]] == ["dry run", "dry run"]


def test_the_list_takes_only_idle_sessions_with_no_transaction_and_never_the_bridges_own():
    listing = (SPEC.parent / "042_01_list_idle_sessions.sql").read_text(encoding="utf-8")

    for clause in ("s.status = 'INACTIVE'", "s.taddr IS NULL", "s.lockwait IS NULL", "s.type = 'USER'",
                   "NOT LIKE '%{exclude_machine}%'"):
        assert clause in listing


def test_the_kill_block_reads_the_session_again_checks_the_orphan_and_ends_in_a_comment():
    block = (SPEC.parent / "042_02_kill_session.sql").read_text(encoding="utf-8").strip()

    assert block.index("s.sid = {sid} AND s.serial# = {serial_no}") < block.index("KILL SESSION")
    assert block.index("KILL SESSION") < block.index("v$bgprocess")
    assert block.endswith("*/"), "the bridge drops a trailing ';', which would cut END; short"


# ------------------------------------------------------------------ the generic runner's own rules

@pytest.mark.parametrize("values", [{"username": "LTR'; DROP"}, {"oracle_home": "d:\\x & del"},
                                    {"max_sessions": "fifty"}])
def test_a_value_that_is_not_its_kind_runs_nothing(values):
    host = Host()

    code, _ = _main(host, **values)

    assert code == 1 and host.calls == []


def test_a_value_the_spec_names_must_be_set_none_is_guessed(tmp_path):
    host = Host()
    argv = ["--spec", str(SPEC), "--set", "username=LTR"]

    with contextlib.redirect_stdout(io.StringIO()):
        code = _load().main(argv, stdin=io.StringIO(json.dumps(HANDED)), call=host)

    assert code == 1 and host.calls == []


def test_a_rows_value_that_is_not_a_plain_token_is_never_put_into_sql():
    listed = [[74, 9, 77, "175 36; DROP", "1C", "LTR", "u", "M", "T", "p", "1:2", "2026-11-19", 90000, 1.04]]
    host = Host(listed=listed)

    code, _ = _main(host)

    assert code == 2
    assert not [text for kind, text in host.calls if "KILL SESSION" in text]


def test_a_similar_task_is_a_new_spec_and_needs_no_code(tmp_path):
    """A made-up task of the same kind - one host command per listed row - runs from its spec alone."""
    (tmp_path / "list.sql").write_text("SELECT name FROM jobs WHERE ROWNUM <= {limit}", encoding="utf-8")
    (tmp_path / "s.json").write_text(json.dumps({
        "values": {"limit": "number"}, "list": {"sql": "list.sql"},
        "each": [{"name": "touch", "cmd": "echo {name}", "expect": "^{name}$"}]}), encoding="utf-8")

    def call(command, request, timeout_seconds=None):
        if command == "run-sql":
            return True, {"columns": ["NAME"], "rows": [["a1"], ["b2"]]}, ""
        return True, {"stdout": request["command"].split(" ", 1)[1] + "\r\n"}, ""

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = _load().main(["--spec", str(tmp_path / "s.json"), "--set", "limit=5"],
                            stdin=io.StringIO(json.dumps(HANDED)), call=call)

    assert code == 0
    assert [row["touch"] for row in json.loads(out.getvalue())["data"]] == ["pass", "pass"]
