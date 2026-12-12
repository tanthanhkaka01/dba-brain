"""``host-updates`` - the operating system updates a host is waiting for: list them, install them, say what is left.

On 2026-12-11 the operator asked to bring a SQL Server host up to date once its databases were stopped. Nothing in
dbabrain did it: a session searched Windows Update over ``run-cmd-adhoc``, found the install refused over WinRM
(the Windows Update Agent will not install from a network logon: ``E_ACCESSDENIED``), wrote an install script
into a scheduled task running as SYSTEM, polled its log by hand, removed the task, and restarted the host with a
hand-made request. Five scripts for one routine job; this is the command.

``operation: "list"`` (the default) reads only: the pending software updates, each with its size and whether it
asks for a reboot. ``operation: "install"`` is gated like ``host-restart`` (``confirm``, ``reason``, the typed yes,
the maintenance window), installs every pending software update - drivers are left out, as Windows Update's own
``Type='Software'`` leaves them - and reports each one's result. A reboot the updates need is said; with
``restart: true`` the host is restarted by ``host-restart`` itself, which asks its own question.

Windows: the search runs in the session; the install runs as SYSTEM in a one-off scheduled task
(``dbabrain_wu_install``) writing a log under ``C:\\Windows\\Temp\\dbabrain_wu``, polled until it says DONE or the
policy's ``patch_timeout_seconds`` passes; the task is removed after, the log kept as evidence. Linux: ``apt`` or
``dnf``, through ``sudo`` with the password on stdin. A PowerShell 2.0 host (no ScheduledTasks module) and a
WMI-only login are refused with the reason.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from dbabrain.common import host_ops
from dbabrain.common.evidence import FAIL, OK, WARN, GateReport

OPERATIONS = ("list", "install")

TASK_NAME = "dbabrain_wu_install"
WINDOWS_DIR = r"C:\Windows\Temp\dbabrain_wu"

#: Windows Update's OperationResultCode: what each update's install came to.
RESULT_NAMES = {0: "not started", 1: "in progress", 2: "succeeded", 3: "succeeded with errors",
                4: "failed", 5: "aborted"}

_WINDOWS_LIST_PS = r"""
$ErrorActionPreference = 'Stop'
try {
  $s = New-Object -ComObject Microsoft.Update.Session
  $r = $s.CreateUpdateSearcher().Search("IsInstalled=0 and IsHidden=0 and Type='Software'")
  "COUNT`t$($r.Updates.Count)"
  foreach ($u in $r.Updates) {
    "UPD`tKB$($u.KBArticleIDs -join ',KB')`t$($u.Title -replace '\t',' ')`t$([math]::Round($u.MaxDownloadSize/1MB))`t$($u.InstallationBehavior.RebootBehavior)`t$($u.IsDownloaded)"
  }
} catch { "ERROR`t$($_.Exception.Message)" }
"""

#: The installer, run as SYSTEM by the task. Its log is the only channel back: one line a step, DONE or FAILED last.
_WINDOWS_INSTALLER_PS = r"""
$log = '__LOG__'
function W($m) { "$(Get-Date -Format s)`t$m" | Out-File -Append -Encoding utf8 $log }
try {
  W 'START'
  $s = New-Object -ComObject Microsoft.Update.Session
  $r = $s.CreateUpdateSearcher().Search("IsInstalled=0 and IsHidden=0 and Type='Software'")
  $c = New-Object -ComObject Microsoft.Update.UpdateColl
  foreach ($u in $r.Updates) { if (-not $u.EulaAccepted) { $u.AcceptEula() }; [void]$c.Add($u) }
  if ($c.Count -eq 0) { W "DONE`t2`tFalse"; exit 0 }
  $d = $s.CreateUpdateDownloader(); $d.Updates = $c; $dr = $d.Download(); W "DOWNLOAD`t$($dr.ResultCode)"
  $i = $s.CreateUpdateInstaller(); $i.Updates = $c; $ir = $i.Install()
  for ($k = 0; $k -lt $c.Count; $k++) {
    $one = $ir.GetUpdateResult($k)
    W "RESULT`t$($one.ResultCode)`t$('{0:X}' -f $one.HResult)`t$($c.Item($k).Title -replace '\t',' ')"
  }
  W "DONE`t$($ir.ResultCode)`t$($ir.RebootRequired)"
} catch { W "FAILED`t$($_.Exception.Message)" }
"""

_WINDOWS_START_PS = r"""
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force '__DIR__' | Out-Null
Set-Content -Path '__SCRIPT__' -Value @'
__INSTALLER__
'@ -Encoding UTF8
$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -ExecutionPolicy Bypass -File "__SCRIPT__"'
$p = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$st = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Seconds __LIMIT__) -AllowStartIfOnBatteries
Register-ScheduledTask -TaskName '__TASK__' -Action $a -Principal $p -Settings $st -Force | Out-Null
Start-ScheduledTask -TaskName '__TASK__'
'STARTED'
"""

_WINDOWS_POLL_PS = r"""
$t = Get-ScheduledTask -TaskName '__TASK__' -ErrorAction SilentlyContinue
"STATE`t$(if ($t) { $t.State } else { 'missing' })"
Get-Content '__LOG__' -ErrorAction SilentlyContinue
"""

_WINDOWS_REMOVE_PS = r"""
Unregister-ScheduledTask -TaskName '__TASK__' -Confirm:$false -ErrorAction SilentlyContinue
"REMOVED`t$($null -eq (Get-ScheduledTask -TaskName '__TASK__' -ErrorAction SilentlyContinue))"
"""

_LINUX_LIST_SH = r"""
if command -v apt-get >/dev/null 2>&1; then
  printf 'MANAGER\tapt\n'
  apt list --upgradable 2>/dev/null | tail -n +2 | while read -r name version rest; do
    printf 'UPD\t\t%s %s\t\t\t\n' "${name%%/*}" "$version"; done
elif command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then
  pm=$(command -v dnf >/dev/null 2>&1 && echo dnf || echo yum); printf 'MANAGER\t%s\n' "$pm"
  $pm -q check-update 2>/dev/null | awk 'NF==3 && $1 !~ /^Obsoleting/ {printf "UPD\t\t%s %s\t\t\t\n", $1, $2}'
else
  printf 'ERROR\tno apt-get, dnf or yum on this host\n'
fi
"""

_LINUX_INSTALL = {
    "apt": "DEBIAN_FRONTEND=noninteractive apt-get update -q && DEBIAN_FRONTEND=noninteractive "
           "apt-get -y -q -o Dpkg::Options::=--force-confold upgrade",
    "dnf": "dnf -y -q upgrade",
    "yum": "yum -y -q upgrade",
}


def _fill(template: str, **values: Any) -> str:
    for name, value in values.items():
        template = template.replace(f"__{name.upper()}__", str(value))
    return template


def parse_updates(stdout: str) -> tuple[list[dict[str, Any]], str, str]:
    """``(updates, manager, error)`` from the list script's tab-separated lines."""
    updates: list[dict[str, Any]] = []
    manager = error = ""
    for line in (stdout or "").splitlines():
        parts = line.rstrip("\r").split("\t")
        if parts[0] == "UPD" and len(parts) >= 6:
            updates.append({"kb": parts[1], "title": parts[2],
                            "size_mb": int(parts[3]) if parts[3].isdigit() else None,
                            "reboot": parts[4] not in ("", "0"), "downloaded": parts[5] == "True"})
        elif parts[0] == "MANAGER" and len(parts) > 1:
            manager = parts[1].strip()
        elif parts[0] == "ERROR":
            error = "\t".join(parts[1:]).strip() or "the search failed"
    return updates, manager, error


def parse_install_log(text: str) -> dict[str, Any]:
    """What the installer's log says: each update's result, and whether it finished and asks for a reboot."""
    results: list[dict[str, Any]] = []
    state = {"done": False, "failed": "", "result": None, "reboot": False, "task": "", "results": results}
    for line in (text or "").splitlines():
        parts = line.rstrip("\r").split("\t")
        if parts[0] == "STATE" and len(parts) > 1:
            state["task"] = parts[1]
            continue
        if len(parts) >= 2 and parts[1] in ("RESULT", "DONE", "FAILED"):
            parts = parts[1:]  # the installer's lines start with their time
        if parts[0] == "RESULT" and len(parts) >= 4:
            code = int(parts[1]) if parts[1].isdigit() else -1
            results.append({"title": parts[3], "result": RESULT_NAMES.get(code, parts[1]),
                            "code": code, "hresult": parts[2]})
        elif parts[0] == "DONE":
            state["done"] = True
            state["result"] = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None
            state["reboot"] = len(parts) > 2 and parts[2].strip() == "True"
        elif parts[0] == "FAILED":
            state["failed"] = "\t".join(parts[1:]).strip() or "the installer stopped"
    return state


def _is_windows(target: host_ops.HostTarget) -> bool:
    return bool(target.is_windows)


def _refuse_unsupported(report: GateReport, session: Any, target: host_ops.HostTarget) -> bool:
    if host_ops.over_wmi(session):
        report.add("updates.supported", FAIL, "the login is WMI only: Windows Update cannot be searched or "
                   "installed through it; state a WinRM or SSH login for this host")
        return True
    if (_is_windows(target) and target.profile is not None
            and host_ops.select_powershell_dialect(target.profile).tool == "wmi"):
        report.add("updates.supported", FAIL, "PowerShell 2.0 host: it has no ScheduledTasks module to install "
                   "as SYSTEM; install its updates on the host itself")
        return True
    return False


def _list(session: Any, target: host_ops.HostTarget, policy: dict[str, Any]) -> tuple[list[dict[str, Any]], str, str]:
    timeout = int(policy["facts_timeout_seconds"])
    if _is_windows(target):
        result = session.run_script(_WINDOWS_LIST_PS, shell="powershell", timeout_seconds=timeout)
    else:
        result = session.run_script(_LINUX_LIST_SH, shell="bash", timeout_seconds=timeout)
    updates, manager, error = parse_updates(result.stdout)
    if not error and not updates and getattr(result, "returncode", 0) not in (0, None) and not manager:
        error = (result.stderr or result.stdout or "the search answered nothing").strip()[:500]
    return updates, manager, error


def host_updates(request: dict[str, Any], *, echo: Callable[[str], None] | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """List, or install, the operating system updates a host is waiting for."""
    operation = str(request.get("operation") or "list").strip().lower()
    if operation not in OPERATIONS:
        raise host_ops.HostOpsError(f"host-updates: operation must be one of {', '.join(OPERATIONS)}; got '{operation}'.")
    target, policy, overrides = host_ops._prepare(request)
    report = GateReport(f"updates-{operation}", target=target.describe(), echo=echo)
    report.note("target", target.to_dict())
    if operation == "install":
        host_ops.check_maintenance_window(report, request.get("window"), ignore=bool(request.get("ignore_window")))

    with host_ops.open_host_session(target, connect_timeout_seconds=int(policy["connect_timeout_seconds"])) as session:
        if _refuse_unsupported(report, session, target):
            return host_ops._finish(report, request, overrides)
        updates, manager, error = _list(session, target, policy)
        report.note("updates", updates)
        if manager:
            report.note("manager", manager)
        if error:
            report.add("updates.search", FAIL, f"the search failed: {error}")
            return host_ops._finish(report, request, overrides)
        needs_reboot = [item["title"] for item in updates if item["reboot"]]
        report.add("updates.pending", OK if not updates else WARN,
                   "no pending software update" if not updates else
                   f"{len(updates)} pending: " + "; ".join(item["title"] for item in updates[:10])
                   + (f" and {len(updates) - 10} more" if len(updates) > 10 else "")
                   + (f" ({len(needs_reboot)} may ask for a reboot)" if needs_reboot else ""),
                   blocking=False, data={"count": len(updates)})
        if operation == "list" or not updates or report.blockers(overrides):
            if operation == "install" and report.blockers(overrides):
                report.add("updates.aborted", FAIL, "blocking gates failed; nothing was installed")
            return host_ops._finish(report, request, overrides)
        if request.get("dry_run"):
            report.add("updates.dry_run", OK, f"would install {len(updates)} update(s) on {target.host} and wait up "
                       f"to {policy['patch_timeout_seconds']}s", blocking=False)
            return host_ops._finish(report, request, overrides)
        if not host_ops._authorized(report, request, operation="host-updates", target=target, effects=[
                f"{len(updates)} operating system update(s) are downloaded and installed now",
                *(f"  {item['title']}" for item in updates[:10]),
                "an update may restart services; a reboot it needs is said, and done only with restart: true"]):
            return host_ops._finish(report, request, overrides)
        if _is_windows(target):
            ok = _install_windows(session, target, policy, report, sleep=sleep)
        else:
            ok = _install_linux(session, manager, policy, report)

    if ok:
        _after_install(request, target, policy, report, echo=echo)
    return host_ops._finish(report, request, overrides)


def _install_windows(session: Any, target: host_ops.HostTarget, policy: dict[str, Any], report: GateReport,
                     *, sleep: Callable[[float], None]) -> bool:
    run_id = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    log = rf"{WINDOWS_DIR}\{run_id}.log"
    script = rf"{WINDOWS_DIR}\install_{run_id}.ps1"
    limit = int(policy["patch_timeout_seconds"])
    started = session.run_script(_fill(_WINDOWS_START_PS, dir=WINDOWS_DIR, script=script, task=TASK_NAME, limit=limit,
                                       installer=_fill(_WINDOWS_INSTALLER_PS, log=log)),
                                 shell="powershell", timeout_seconds=int(policy["facts_timeout_seconds"]))
    if "STARTED" not in (started.stdout or ""):
        report.add("updates.install_started", FAIL, "the install task did not start: "
                   + ((started.stderr or started.stdout or "").strip()[:500] or "no answer"))
        return False
    report.add("updates.install_started", OK, f"task {TASK_NAME} runs the install as SYSTEM; log {log}")
    report.say(f"Installing on {target.host}; waiting up to {limit}s...")

    poll = max(int(policy["poll_seconds"]), 1)
    waited, state = 0, parse_install_log("")
    while waited <= limit:
        sleep(poll)
        waited += poll
        try:
            seen = session.run_script(_fill(_WINDOWS_POLL_PS, task=TASK_NAME, log=log), shell="powershell",
                                      timeout_seconds=int(policy["facts_timeout_seconds"]))
        except Exception as exc:  # noqa: BLE001 - one poll lost is not the install lost; the next one says.
            report.say(f"poll failed ({exc}); polling again")
            continue
        state = parse_install_log(seen.stdout)
        if state["done"] or state["failed"] or state["task"] == "missing":
            break
    removed = session.run_script(_fill(_WINDOWS_REMOVE_PS, task=TASK_NAME), shell="powershell",
                                 timeout_seconds=int(policy["facts_timeout_seconds"]))
    report.note("install", {**state, "log": log, "waited_seconds": waited})
    report.add("updates.task_removed", OK if "REMOVED\tTrue" in (removed.stdout or "") else WARN,
               f"task {TASK_NAME} removed" if "REMOVED\tTrue" in (removed.stdout or "")
               else f"task {TASK_NAME} may still be registered: remove it on the host", blocking=False)
    return _judge(report, state, waited=waited, limit=limit, log=log)


def _judge(report: GateReport, state: dict[str, Any], *, waited: int, limit: int, log: str) -> bool:
    if state["failed"]:
        report.add("updates.installed", FAIL, f"the installer stopped: {state['failed']} (log {log})")
        return False
    if not state["done"]:
        report.add("updates.installed", FAIL, f"not finished after {waited}s (limit {limit}s): the install may still be "
                   f"running on the host - read {log} before anything else")
        return False
    bad = [item for item in state["results"] if item["code"] not in (2, 3)]
    partial = [item for item in state["results"] if item["code"] == 3]
    for item in state["results"]:
        report.add("updates.result", OK if item["code"] == 2 else WARN if item["code"] == 3 else FAIL,
                   f"{item['title']}: {item['result']}" + (f" (0x{item['hresult']})" if item["code"] not in (2,) else ""),
                   blocking=item["code"] not in (2, 3))
    report.add("updates.installed", FAIL if bad else WARN if partial else OK,
               f"{len(state['results']) - len(bad)} of {len(state['results'])} installed"
               + (f", {len(bad)} failed" if bad else ""))
    report.note("reboot_required", bool(state["reboot"]))
    return not bad


def _install_linux(session: Any, manager: str, policy: dict[str, Any], report: GateReport) -> bool:
    command = _LINUX_INSTALL.get(manager)
    if not command:
        report.add("updates.installed", FAIL, f"no install command for package manager '{manager}'")
        return False
    result = host_ops.run_privileged(session, command, timeout_seconds=int(policy["patch_timeout_seconds"]))
    if getattr(result, "returncode", 0) not in (0, None):
        report.add("updates.installed", FAIL, f"{manager} upgrade exited {result.returncode}: "
                   + (result.stderr or result.stdout or "").strip()[-500:])
        return False
    report.add("updates.installed", OK, f"{manager} upgrade finished")
    reboot = session.run_script("if [ -f /var/run/reboot-required ]; then echo REBOOT; "
                                "elif command -v needs-restarting >/dev/null 2>&1; then "
                                "needs-restarting -r >/dev/null 2>&1 || echo REBOOT; fi",
                                shell="bash", timeout_seconds=int(policy["facts_timeout_seconds"]))
    report.note("reboot_required", "REBOOT" in (reboot.stdout or ""))
    return True


def _after_install(request: dict[str, Any], target: host_ops.HostTarget, policy: dict[str, Any], report: GateReport,
                   *, echo: Callable[[str], None] | None) -> None:
    """Say what is left: the updates still pending, a reboot needed - and restart when the request asked for it."""
    with host_ops.open_host_session(target, connect_timeout_seconds=int(policy["connect_timeout_seconds"])) as session:
        left, _manager, error = _list(session, target, policy)
        facts = host_ops.read_facts(session, platform=target.platform,
                                    timeout_seconds=int(policy["facts_timeout_seconds"]))
    pending = facts.get("reboot_pending") or {}
    reboot = bool(report.facts.get("reboot_required")) or bool(pending.get("required"))
    report.add("updates.left", OK if not left and not error else WARN,
               f"the search failed after the install: {error}" if error else
               "no software update left" if not left else
               f"{len(left)} still pending (an update that needs the reboot first): "
               + "; ".join(item["title"] for item in left[:10]), blocking=False, data={"count": len(left)})
    if not reboot:
        report.add("updates.reboot", OK, "no reboot needed", blocking=False)
        return
    if not request.get("restart"):
        report.add("updates.reboot", WARN, "a reboot is needed to finish: "
                   + ("; ".join(pending.get("reasons") or []) or "the installer said so")
                   + " - run host-restart, or host-updates again with restart: true", blocking=False)
        return
    report.say("A reboot is needed; handing over to host-restart...")
    restarted = host_ops.restart_host({key: value for key, value in request.items() if key != "operation"}, echo=echo)
    report.note("restart", {"ok": restarted.get("ok"), "status": restarted.get("status"),
                            "evidence_file": restarted.get("evidence_file")})
    report.add("updates.reboot", OK if restarted.get("ok") else FAIL,
               "restarted by host-restart: " + str(restarted.get("status") or ("ok" if restarted.get("ok") else "failed")))
