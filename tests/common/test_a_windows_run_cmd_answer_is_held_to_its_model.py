"""A run-cmd on a Windows host answers the shell dialect it chose, and that answer passes its own model (2.2, 1.639).

``run-cmd`` says which PowerShell dialect a Windows host gets and who decided it - ``{tool, chosen_by, reason}``,
``lib.target_profile.ToolChoice`` - so an operator can tell a Server 2012 fact script from a Server 2003 refusal.
``output_run_cmd`` declared that field a string. Until 2.2 nothing held an answer to its declaration; from 1.635 every
answer is held to its strict model, and every run-cmd on a Windows host was refused as an internal defect: the image
build on LAB-HOST01, a WinRM call through dbabrain, stopped at it on 2026-12-16. The declaration names the object now
(``output_tool_choice``); a host of another platform answers null.
"""

from __future__ import annotations

from dbabrain.common import host_ops
from dbabrain.lib import response


def _answer(target) -> dict:
    """The answer ``common.cli run-cmd`` builds for ``target`` (``cli_host``), with a run's own fields."""
    data = {"server_id": target.server_id, "host": target.host, "host_profile": target.to_dict().get("profile"),
            "shell": str(target.access.get("shell") or ""), "shell_dialect": target.to_dict().get("shell_dialect"),
            "method": target.method, "command": "hostname", "exit_code": 0, "stdout": "LAB-HOST01\n", "stderr": "",
            "duration_ms": 120, "backend": "pypsrp" if target.method == "winrm" else ""}
    return response.ok("run-cmd", message="ran", data=data)


def test_a_windows_hosts_dialect_is_an_object_its_answer_model_accepts():
    target = host_ops.resolve_host({"access": {"method": "winrm", "host": "10.0.0.7", "username": "svc",
                                               "password": "p", "platform": "windows"}})
    answer = response.held_to_its_answer(_answer(target))

    assert answer["success"], answer.get("message")
    assert set(answer["data"]["shell_dialect"]) == {"tool", "chosen_by", "reason"}


def test_a_dialect_chosen_by_someone_not_declared_is_still_refused():
    target = host_ops.resolve_host({"access": {"method": "winrm", "host": "10.0.0.7", "username": "svc",
                                               "password": "p", "platform": "windows"}})
    broken = _answer(target)
    broken["data"]["shell_dialect"] = {**broken["data"]["shell_dialect"], "chosen_by": "guess"}

    answer = response.held_to_its_answer(broken)

    assert not answer["success"] and "shell_dialect" in answer["message"]


def test_a_linux_host_answers_no_dialect():
    target = host_ops.resolve_host({"access": {"method": "ssh", "host": "10.0.0.8", "username": "dev",
                                               "password": "p", "platform": "linux"}})
    answer = response.held_to_its_answer(_answer(target))

    assert answer["success"], answer.get("message")
    assert answer["data"]["shell_dialect"] is None


def test_a_wmi_command_run_from_the_worker_answers_impacket_and_its_model_accepts_it():
    """2.2, 1.647: over WMI (the Windows 2003 hosts) a Linux node runs the command with impacket, and the answer said
    so while its declaration knew only pypsrp and powershell - ORACLE-042-KILL-IDLE-LTR-SESSIONS stopped at its
    oracle_pid step on both 8i hosts, 2026-12-16 07:30Z, "backend: Input should be 'pypsrp', 'powershell' or ''"."""
    target = host_ops.resolve_host({"access": {"method": "wmi", "host": "10.0.0.9", "username": "svc",
                                               "password": "p", "platform": "windows"}})
    said = _answer(target)
    said["data"]["backend"] = "impacket"

    answer = response.held_to_its_answer(said)

    assert answer["success"], answer.get("message")
    assert answer["data"]["backend"] == "impacket"
