"""``dbabrain daemon --print-service``: what a host's service manager needs to keep the daemon up, printed and written nowhere.

A systemd unit on Linux, a scheduled task on Windows, each with this node's own folder, interpreter and account in it. The guide named the
two managers and left the rest to its reader, and Task Scheduler's own settings stop a daemon: a task ends after 72 hours, its *restart on
failure* looks at no exit code, and a second start waits behind the first (tried 2026-12-26 on Windows 11).
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path
from xml.sax.saxutils import escape

SYSTEMD, TASK = "systemd", "task"
KINDS = (SYSTEMD, TASK)

#: Where the unit reads the passphrase: a file only root reads.
SECRET_FILE = "/etc/dbabrain/secret.env"


def for_this_host() -> str:
    return TASK if os.name == "nt" else SYSTEMD


def account() -> str:
    """The account that runs this, as its service manager names it."""
    domain = os.environ.get("USERDOMAIN", "").strip() if os.name == "nt" else ""
    return f"{domain}\\{getpass.getuser()}" if domain else getpass.getuser()


def _quoted(path: str | Path) -> str:
    """One word of ``ExecStart``: systemd splits at spaces, and reads ``%`` and ``$`` in it."""
    text = str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{text}"' if any(char.isspace() for char in text) else text


def systemd_unit(*, root: Path, config: Path, python: str, user: str) -> str:
    return f"""\
[Unit]
Description=dbabrain daemon ({str(root).replace('%', '%%')})
Wants=network-online.target
After=network-online.target

[Service]
User={user}
WorkingDirectory={str(root).replace('%', '%%')}
EnvironmentFile={SECRET_FILE}
ExecStart={_quoted(python)} -m dbabrain.jobs.daemon --config {_quoted(config)}
# Whatever it ended with, it is started again; a stop ends the web host and the runs it started as well.
Restart=always
RestartSec=10
KillMode=control-group
TimeoutStopSec=60

[Install]
WantedBy=multi-user.target
"""


def scheduled_task(*, root: Path, config: Path, python: str, user: str) -> str:
    # No XML declaration: Register-ScheduledTask takes the text itself, and one that names an encoding is refused for it.
    return f"""\
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>dbabrain daemon ({escape(str(root))})</Description>
  </RegistrationInfo>
  <Triggers>
    <BootTrigger>
      <Enabled>true</Enabled>
      <Delay>PT1M</Delay>
    </BootTrigger>
    <TimeTrigger>
      <Repetition>
        <Interval>PT5M</Interval>
        <StopAtDurationEnd>false</StopAtDurationEnd>
      </Repetition>
      <StartBoundary>2026-01-01T00:00:00</StartBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>S4U</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(python)}</Command>
      <Arguments>{escape(f'-m dbabrain.jobs.daemon --config "{config}"')}</Arguments>
      <WorkingDirectory>{escape(str(root))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def steps(kind: str, *, user: str | None = None) -> str:
    """How the text is put in place, for the terminal: beside it and never in it, so that what is redirected to a file is the unit alone."""
    if (kind or for_this_host()) == SYSTEMD:
        folder = SECRET_FILE.rsplit("/", 1)[0]
        return f"""\
Save it as /etc/systemd/system/dbabrain.service, and before it starts:
  1. The passphrase in a file only root reads - typed, not shown:
       sudo install -d -m 700 {folder}
       read -rsp 'Passphrase: ' P; echo
       printf '%s\\n' "$P" | sed 's/[\\\\"]/\\\\&/g; s/^/DBABRAIN_SECRET_KEY="/; s/$/"/' | sudo install -m 600 /dev/stdin {SECRET_FILE}; unset P
  2. sudo systemctl daemon-reload && sudo systemctl enable --now dbabrain
  3. systemctl status dbabrain; dbabrain self-status '{{"format": "txt"}}'"""
    return f"""\
In an elevated PowerShell, in the tool root, as {user or account()}:
  1. The passphrase in that account's environment - typed, not shown (the account and the administrators can read it):
       [Environment]::SetEnvironmentVariable('DBABRAIN_SECRET_KEY', [Net.NetworkCredential]::new('', (Read-Host 'Passphrase' -AsSecureString)).Password, 'User')
  2. Register-ScheduledTask -TaskName dbabrain -Xml ((dbabrain daemon --print-service task) -join "`n"); Start-ScheduledTask dbabrain
  3. dbabrain self-status
To stop it: Disable-ScheduledTask dbabrain; Stop-ScheduledTask dbabrain - left enabled, it is started again within five minutes.
The account signs in without its password (S4U), so a share on another machine is not reached as that account: for that, give step 2
-User and -Password."""


def text(kind: str, *, root: Path, config: Path, python: str | None = None, user: str | None = None) -> str:
    """The unit or the task of ``kind`` (``systemd``, ``task``; empty: this host's)."""
    write = {SYSTEMD: systemd_unit, TASK: scheduled_task}[kind or for_this_host()]
    return write(root=root, config=config, python=python or sys.executable, user=user or account())
