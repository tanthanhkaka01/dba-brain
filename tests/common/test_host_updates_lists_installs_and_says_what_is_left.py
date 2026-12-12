"""`host-updates` - the OS updates a host is waiting for: list them, install them, say what is left.

On 2026-12-11 bringing a SQL Server host up to date took five hand-written scripts: a Windows Update search over
run-cmd-adhoc, an install refused over WinRM (the agent will not install from a network logon), an installer
in a SYSTEM scheduled task, a log polled by hand, the task removed, a restart by a hand-made request.

What is held here, with a fake session and no host: list reads only and starts nothing; install asks the
host-restart question and installs nothing without it; a dry run lists and installs nothing; on Windows the
install runs in the SYSTEM task, is polled until DONE, each update's result is a gate, the task is removed
and what is left is listed; a reboot needed is said, and done by host-restart only with restart: true;
an installer that stops, and one that does not finish in time, fail and say where the log is; a WMI-only
login is refused; on Linux the package manager's upgrade runs through the privileged path.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.common import host_ops, host_updates

WINDOWS = {"method": "winrm", "host": "192.0.2.10", "platform": "windows", "username": "u", "password": "p"}
LINUX = {"method": "ssh", "host": "192.0.2.11", "platform": "linux", "username": "u", "password": "p"}
POLICY = {"poll_seconds": 1, "patch_timeout_seconds": 3, "facts_timeout_seconds": 5, "connect_timeout_seconds": 5}

LISTED = ("COUNT\t2\n"
          "UPD\tKB5143580\t2026-12 Cumulative Update for Windows Server 2025\t812\t1\tFalse\n"
          "UPD\tKB890830\tWindows Malicious Software Removal Tool\t70\t0\tTrue\n")
DONE_LOG = ("STATE\tRunning\n"
            "2026-12-11T08:10:00\tSTART\n"
            "2026-12-11T08:30:00\tRESULT\t2\t0\t2026-12 Cumulative Update for Windows Server 2025\n"
            "2026-12-11T08:30:01\tRESULT\t2\t0\tWindows Malicious Software Removal Tool\n"
            "2026-12-11T08:30:02\tDONE\t2\tTrue\n")


class FakeSession:
    """Answers each script by what it is; records what ran."""

    def __init__(self, access, answers):
        self.access = SimpleNamespace(**access)
        self.answers = answers
        self.ran: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        pass

    def _answer(self, script):
        self.ran.append(script)
        for marker, reply in self.answers.items():
            if marker in script:
                reply = reply.pop(0) if isinstance(reply, list) and len(reply) > 1 else (
                    reply[0] if isinstance(reply, list) else reply)
                return SimpleNamespace(stdout=reply, stderr="", returncode=0)
        return SimpleNamespace(stdout="", stderr="", returncode=0)

    def run_script(self, script, **_kwargs):
        return self._answer(script)

    def run(self, command, **_kwargs):
        return self._answer(command)

    def run_sudo(self, command, **_kwargs):
        return self._answer(command)


@pytest.fixture
def host(monkeypatch):
    state = {"authorized": True, "restarted": [], "facts": {"reboot_pending": {"required": False, "reasons": []}}}

    def open_session(target, **_kwargs):
        return state["session"]

    monkeypatch.setattr(host_ops, "open_host_session", open_session)
    monkeypatch.setattr(host_ops, "_authorized", lambda report, request, **_kw: state["authorized"])
    monkeypatch.setattr(host_ops, "read_facts", lambda session, **_kw: state["facts"])
    monkeypatch.setattr(host_ops, "restart_host",
                        lambda request, **_kw: state["restarted"].append(request) or {"ok": True, "status": "OK"})
    return state


def windows(state, *, listed=(LISTED, ""), log=DONE_LOG):
    state["session"] = FakeSession(WINDOWS, {
        "CreateUpdateSearcher().Search(\"IsInstalled=0 and IsHidden=0 and Type='Software'\")\n  \"COUNT": list(listed),
        "Unregister-ScheduledTask": "REMOVED\tTrue\n",  # before the poll's marker: it reads the task too
        "Register-ScheduledTask": "STARTED\n",
        "Get-ScheduledTask -TaskName": log,
    })
    return state["session"]


def run(**request):
    return host_updates.host_updates({"target": "LAB-HOST", "access": WINDOWS, "policy": POLICY,
                                      "evidence": False, **request}, sleep=lambda _s: None)


def gate(result, name):
    return [g for g in result["gates"] if g["name"] == name]


def started(session) -> bool:
    return any("Register-ScheduledTask" in script for script in session.ran)


def test_list_reads_the_pending_updates_and_starts_nothing(host) -> None:
    session = windows(host)
    result = run()
    [pending] = gate(result, "updates.pending")
    assert pending["status"] == "WARN" and "2 pending" in pending["detail"] and "may ask for a reboot" in pending["detail"]
    assert result["facts"]["updates"][0]["kb"] == "KB5143580"
    assert not started(session)


def test_a_host_with_nothing_pending_is_ok(host) -> None:
    windows(host, listed=("COUNT\t0\n",))
    assert gate(run(), "updates.pending")[0]["status"] == "OK"


def test_install_without_the_answer_installs_nothing(host) -> None:
    session = windows(host)
    host["authorized"] = False
    run(operation="install", confirm=True)
    assert not started(session)


def test_a_dry_run_lists_what_it_would_install_and_installs_nothing(host) -> None:
    session = windows(host)
    result = run(operation="install", confirm=True, dry_run=True)
    assert "would install 2 update(s)" in gate(result, "updates.dry_run")[0]["detail"]
    assert not started(session)


def test_install_runs_the_system_task_reports_each_update_and_removes_the_task(host) -> None:
    session = windows(host, listed=(LISTED, "COUNT\t0\n"))
    result = run(operation="install", confirm=True)

    assert started(session)
    assert [g["status"] for g in gate(result, "updates.result")] == ["OK", "OK"]
    assert gate(result, "updates.installed")[0]["detail"] == "2 of 2 installed"
    assert gate(result, "updates.task_removed")[0]["status"] == "OK"
    assert gate(result, "updates.left")[0]["status"] == "OK"
    assert result["ok"] is True


def test_a_reboot_needed_is_said_and_not_done_without_restart(host) -> None:
    windows(host, listed=(LISTED, "COUNT\t0\n"))
    result = run(operation="install", confirm=True)
    [reboot] = gate(result, "updates.reboot")
    assert reboot["status"] == "WARN" and "host-restart" in reboot["detail"]
    assert host["restarted"] == []


def test_restart_true_hands_the_reboot_to_host_restart(host) -> None:
    windows(host, listed=(LISTED, "COUNT\t0\n"))
    result = run(operation="install", confirm=True, restart=True, reason="monthly patch")
    [handed] = host["restarted"]
    assert handed["reason"] == "monthly patch" and "operation" not in handed
    assert gate(result, "updates.reboot")[0]["status"] == "OK"


def test_an_installer_that_stops_fails_and_names_its_log(host) -> None:
    windows(host, log="STATE\tReady\n2026-12-11T08:10:00\tFAILED\tAccess is denied\n")
    result = run(operation="install", confirm=True)
    [installed] = gate(result, "updates.installed")
    assert installed["status"] == "FAIL" and "Access is denied" in installed["detail"]
    assert host["restarted"] == []


def test_an_install_not_done_in_time_fails_and_says_it_may_still_run(host) -> None:
    windows(host, log="STATE\tRunning\n2026-12-11T08:10:00\tSTART\n")
    result = run(operation="install", confirm=True)
    [installed] = gate(result, "updates.installed")
    assert installed["status"] == "FAIL" and "may still be running" in installed["detail"]
    assert gate(result, "updates.task_removed"), "the task is removed either way"


def test_a_failed_update_is_a_blocking_failure(host) -> None:
    windows(host, log=("STATE\tReady\n2026-12-11T08:30:00\tRESULT\t4\t80240022\tSome update\n"
                       "2026-12-11T08:30:02\tDONE\t4\tFalse\n"))
    result = run(operation="install", confirm=True)
    assert gate(result, "updates.result")[0]["status"] == "FAIL"
    assert result["ok"] is False


def test_a_wmi_only_login_is_refused(host) -> None:
    host["session"] = FakeSession({**WINDOWS, "method": "wmi"}, {})
    result = run(access={**WINDOWS, "method": "wmi"})
    assert gate(result, "updates.supported")[0]["status"] == "FAIL"


def test_an_unknown_operation_is_refused(host) -> None:
    windows(host)
    with pytest.raises(host_ops.HostOpsError, match="list, install"):
        run(operation="remove")


def test_on_linux_the_package_managers_upgrade_runs_privileged(host) -> None:
    host["session"] = session = FakeSession(LINUX, {
        "apt list --upgradable": ["MANAGER\tapt\nUPD\t\topenssl 3.0.13-0ubuntu3.5\t\t\t\n", "MANAGER\tapt\n"],
        "apt-get -y": "",
        "reboot-required": "REBOOT\n",
    })
    result = host_updates.host_updates({"target": "LAB-LNX", "access": LINUX, "policy": POLICY, "evidence": False,
                                        "operation": "install", "confirm": True}, sleep=lambda _s: None)
    assert any("apt-get -y" in script for script in session.ran)
    assert gate(result, "updates.installed")[0]["status"] == "OK"
    assert gate(result, "updates.reboot")[0]["status"] == "WARN"


def test_the_install_log_is_read_line_by_line() -> None:
    state = host_updates.parse_install_log(DONE_LOG)
    assert state["done"] and state["reboot"] and state["task"] == "Running"
    assert [item["result"] for item in state["results"]] == ["succeeded", "succeeded"]
