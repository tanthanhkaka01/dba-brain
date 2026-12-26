"""What ``sre`` does on the lab: ansible and scripts on the bastion, checks on the nodes behind it.

It reaches those machines through ``common run-cmd`` (rules R10), not an ``ssh`` of its own. Until
0.24.0 every function here built an ``ssh`` argv and ran it, so the one thing ``common`` exists to
own - how a host is reached - had a second copy that answered to nobody: its own options, its own
idea of a timeout, and every password it carried on this machine's process list. ``run-cmd``
takes the request on stdin, so none of that is visible here any more.

The one process still started here is :func:`run_powershell_script`: the operator's VMware scripts,
run on this machine. They are not a host this app reaches; they are the tool it drives.
"""

from __future__ import annotations

import base64
import json
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

from dbabrain.lib import pg_names
from dbabrain.lib.shell import powershell_executable
from dbabrain.sre.config import SreOperationalConfig
from dbabrain.transport.common_cli import CommonCliError, run_allowing_failure

#: What ``ssh`` itself exits with when it never ran the command - no route, refused, no login.
#: Kept for a ``run-cmd`` that answered without an exit code, because that is the same fact and
#: :func:`_wait_for_bastion_ssh` tells "not up yet" from "the command failed" by it.
SSH_DID_NOT_RUN = 255

#: A remote step's result, or - on a dry run - the ``run-cmd`` request that would be sent.
RemoteOutcome = subprocess.CompletedProcess[str] | dict



#: How an SSH hop run ON the bastion treats a node's host key: pinned on first use in the bastion's
#: ~/.ssh/known_hosts, refused when it changes (OpenSSH 7.6+). Shared with the lab AG helper.
HOP_HOST_KEY_OPTIONS = "-o StrictHostKeyChecking=accept-new"

def run_ssh_command(
    sre_config: SreOperationalConfig,
    *,
    host: str,
    command_args: list[str],
    dry_run: bool = False,
    script_text: str | None = None,
) -> RemoteOutcome:
    """Run a command on ``host``. ``script_text`` sends it as a script, on stdin all the way.

    Arguments are the process table's: a command that carries a password - the lab AG tool's
    ``SSHPASS=...`` - sat in the local and the bastion's argv for as long as it ran. ``sre ssh
    --stdin`` reads the command from stdin and hands it on here.
    """
    if script_text is not None:
        return _remote(sre_config, script_text, host=host, dry_run=dry_run, script=True)
    remote_command = (
        command_args[0] if len(command_args) == 1
        else " ".join(shlex.quote(arg) for arg in command_args)
    )
    return _remote(sre_config, remote_command, host=host, dry_run=dry_run)


def run_bastion_ansible(
    sre_config: SreOperationalConfig,
    *,
    target: str,
    inventory: str | None = None,
    args: list[str] | None = None,
    dry_run: bool = False,
) -> RemoteOutcome:
    parts = ["ANSIBLE_CONFIG=automation/ansible/ansible.cfg", "ansible"]
    if inventory:
        parts.extend(["-i", shlex.quote(inventory)])
    parts.append(shlex.quote(target))
    parts.extend(shlex.quote(arg) for arg in (args or []))
    return _remote(sre_config, _join_remote(["cd /opt/db-sre/repo", " ".join(parts)]), dry_run=dry_run)


def run_bastion_ansible_playbook(
    sre_config: SreOperationalConfig,
    *,
    playbook: str,
    inventory: str | None = None,
    args: list[str] | None = None,
    dry_run: bool = False,
) -> RemoteOutcome:
    parts = ["ANSIBLE_CONFIG=automation/ansible/ansible.cfg", "ansible-playbook"]
    if inventory:
        parts.extend(["-i", shlex.quote(inventory)])
    parts.append(shlex.quote(playbook))
    parts.extend(shlex.quote(arg) for arg in (args or []))
    return _remote(sre_config, _join_remote(["cd /opt/db-sre/repo", " ".join(parts)]), dry_run=dry_run)


def run_bastion_script(
    sre_config: SreOperationalConfig,
    *,
    script_name: str,
    args: list[str] | None = None,
    dry_run: bool = False,
) -> RemoteOutcome:
    bash_dir = sre_config.bash_dir()
    if not bash_dir:
        raise ValueError("SRE config 'sre.automation.bash_dir' is required to run bastion scripts.")
    script_path = _resolve_script(bash_dir, script_name, ".sh")
    try:
        relative_script = script_path.relative_to(sre_config.root_dir).as_posix()
    except ValueError:
        relative_script = f"automation/bash/{script_path.name}"
    guest_pass = sre_config.guest_password()
    env_prefix = f"GUEST_BECOME_PASS={shlex.quote(guest_pass)} " if guest_pass else ""
    # Inject target node IPs so bootstrap scripts use config IPs instead of hardcoded defaults.
    # The first non-flag arg is the group name (e.g. "mysql").
    script_group = next((a for a in (args or []) if not a.startswith("-")), None)
    if script_group:
        nodes = sre_config.inventory.get("groups", {}).get(script_group, [])
        if nodes:
            nodes_str = " ".join(f"{n['name']}:{n['ip']}" for n in nodes)
            env_prefix += f"DB_SRE_TARGET_NODES={shlex.quote(nodes_str)} "
    remote_command = _join_remote([
        "cd /opt/db-sre/repo",
        f"chmod +x {shlex.quote(relative_script)}",
        env_prefix + " ".join([shlex.quote(f"./{relative_script}"), *(shlex.quote(a) for a in (args or []))]),
    ])
    # As a script, on stdin: `GUEST_BECOME_PASS=...` in a command line was in `ps` on the bastion
    # for the whole playbook.
    if dry_run:
        return _remote(sre_config, remote_command, dry_run=True, secrets=[guest_pass], script=True)
    # Retry on TCP-level SSH failures (rc=255) — bastion may be briefly unreachable
    # right after heavy VMware Tools operations (repo sync, key distribution).
    _wait_for_bastion_ssh(sre_config, timeout=120)
    return _remote(sre_config, remote_command, script=True)


def _wait_for_bastion_ssh(sre_config: SreOperationalConfig, *, timeout: int = 120) -> None:
    """Block until bastion's SSH port accepts connections, up to `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        result = _remote(sre_config, "true")
        if result.returncode == 0:
            return
        # rc=255 → the command never ran (refused, timed out, no login); anything else is the
        # remote command's own answer — the bastion is up, stop waiting.
        if result.returncode != SSH_DID_NOT_RUN:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        print(f"[sre] bastion SSH not yet ready (rc=255), retrying in 10s "
              f"({int(remaining)}s remaining) ...", flush=True)
        time.sleep(10)


def run_powershell_script(
    sre_config: SreOperationalConfig,
    *,
    script_name: str,
    args: list[str] | None = None,
    dry_run: bool = False,
) -> subprocess.CompletedProcess[str] | list[str]:
    ps_dir = sre_config.powershell_dir()
    if not ps_dir:
        raise ValueError("SRE config 'sre.automation.powershell_dir' is required to run PowerShell scripts.")
    script_path = _resolve_script(ps_dir, script_name, ".ps1")
    script_args = list(args or [])
    if script_args[:1] == ["--"]:
        script_args = script_args[1:]
    command = [
        powershell_executable(),
        "-NoProfile",
        "-ExecutionPolicy", "Bypass",
        "-File", str(script_path),
        "-DbSrePayloadJsonBase64", _build_powershell_payload(sre_config),
        *script_args,
    ]
    if dry_run:
        return command
    return _run_streaming(command)


def check_shared_vms(
    sre_config: SreOperationalConfig,
    *,
    vm_names: list[str] | None = None,
    dry_run: bool = False,
) -> list[RemoteOutcome]:
    results: list[RemoteOutcome] = []
    net_interface = shlex.quote(sre_config.net_interface())
    nodes = sre_config.inventory_group("shared")
    if vm_names:
        nodes = [n for n in nodes if n.get("name") in vm_names]
    for node in nodes:
        name = str(node["name"])
        ip = str(node["ip"])
        remote_command = (
            "set -e; "
            f"test \"$(hostname)\" = {shlex.quote(name)}; "
            f"ip -4 addr show {net_interface} | grep -q {shlex.quote(ip + '/')}; "
            "systemctl is-system-running --wait >/tmp/db-sre-system-state.txt 2>&1 || "
            "grep -Eq '^(running|degraded)$' /tmp/db-sre-system-state.txt; "
            f"echo {shlex.quote(name + ' OK hostname ip system')}"
        )
        results.append(_remote(sre_config, remote_command, host=ip, dry_run=dry_run))
    return results


def check_mysql_cluster(
    sre_config: SreOperationalConfig,
    *,
    dry_run: bool = False,
) -> list[RemoteOutcome]:
    # Resolved, not raw: the admin password may be a `cluster_admin_password_ref` naming an
    # entry in the secret store rather than a literal in the config file.
    mysql_defaults = dict(sre_config.resolved_database_defaults().get("mysql") or {})
    primary = sre_config.first_node("mysql")
    cluster_name = str(mysql_defaults.get("cluster_name", "mysql-lab"))
    admin_user = str(mysql_defaults.get("cluster_admin_user", "clusteradmin"))
    admin_password = str(mysql_defaults.get("cluster_admin_password", ""))
    port = int(mysql_defaults.get("classic_port", 3306))
    results: list[RemoteOutcome] = [
        run_bastion_ansible(sre_config, target="mysql", args=["-m", "ping"], dry_run=dry_run),
        run_bastion_ansible(sre_config, target="mysql", args=["-m", "shell", "-a", "systemctl is-active mysql"], dry_run=dry_run),
    ]
    status_js = (
        "var s=dba.getCluster("
        f"{json.dumps(cluster_name)}"
        ").status();"
        "print(JSON.stringify(s,null,2));"
        "var t=s.defaultReplicaSet.topology;"
        "var members=Object.keys(t);"
        "var primary=0;var secondary=0;"
        "members.forEach(function(k){"
        "if(t[k].memberRole==='PRIMARY') primary++;"
        "if(t[k].memberRole==='SECONDARY') secondary++;"
        "});"
        "if(s.defaultReplicaSet.status!=='OK'||members.length!==3||primary!==1||secondary!==2)"
        "{throw new Error('MySQL cluster is not healthy');}"
    )
    # The password goes to mysqlsh on its stdin; `--password=` was in `ps` on the node.
    remote_command = (
        "set -e; "
        f"printf '%s\\n' {shlex.quote(admin_password)} | "
        f"mysqlsh --passwords-from-stdin --js --uri {shlex.quote(admin_user)}@{shlex.quote(str(primary['ip']))}:{port} "
        f"-e {shlex.quote(status_js)}"
    )
    results.append(_remote(sre_config, remote_command, host=str(primary["ip"]), dry_run=dry_run,
                           secrets=[admin_password], script=True))
    return results


def check_postgresql_ha(
    sre_config: SreOperationalConfig,
    *,
    dry_run: bool = False,
) -> list[RemoteOutcome]:
    primary = sre_config.first_node("postgresql")
    results: list[RemoteOutcome] = [
        run_bastion_ansible(
            sre_config,
            target="postgresql",
            inventory="inventory/postgresql/hosts.yml",
            args=["-m", "ping"],
            dry_run=dry_run,
        ),
        run_bastion_ansible(
            sre_config,
            target="postgresql",
            inventory="inventory/postgresql/hosts.yml",
            args=["-m", "shell", "-a", "systemctl is-active postgresql"],
            dry_run=dry_run,
        ),
    ]
    sql = (
        "WITH role_check AS (SELECT NOT pg_is_in_recovery() AS is_primary),"
        "repl_check AS (SELECT count(*)::int AS replicas FROM pg_stat_replication WHERE state='streaming')"
        " SELECT CASE WHEN is_primary AND replicas=2 THEN 'OK primary with 2 streaming replicas'"
        " ELSE 'FAIL is_primary='||is_primary||' replicas='||replicas END"
        " FROM role_check, repl_check;"
    )
    remote_command = (
        "set -e; "
        f"result=$(sudo -u postgres {pg_names.PSQL} -d postgres -Atc {shlex.quote(sql)}); "
        "echo \"$result\"; "
        "echo \"$result\" | grep -q '^OK '"
    )
    results.append(_remote(sre_config, remote_command, host=str(primary["ip"]), dry_run=dry_run))
    return results


def list_vmware_commands() -> list[tuple[str, str, str]]:
    """Return (name, script_file, description) for known VMware wrapper commands."""
    return [
        ("bootstrap-template", "00-bootstrap-template-remote-access.ps1", "Bootstrap remote access for base VM templates."),
        ("clone-vms", "01-clone-vms.ps1", "Clone VMs from the configured VMware template."),
        ("set-vm-resources", "02-set-vm-resources.ps1", "Set CPU and memory for VMs from inventory."),
        ("start-vms", "03-start-vms.ps1", "Start VMs from inventory."),
        ("fix-guest-identity", "04-fix-guest-identity.ps1", "Fix hostname, machine-id, and static IP for VMs."),
        ("vm-info", "05-get-vm-info.ps1", "Query VMware guest and VM information."),
        ("snapshot-vms", "06-snapshot-vms.ps1", "Create snapshots for inventory VMs."),
        ("deploy-host-ssh-key", "08-deploy-host-ssh-key.ps1", "Deploy Windows SSH public key and configure NOPASSWD sudo on VMs."),
        ("bootstrap-bastion", "07-bootstrap-bastion-ansible.ps1", "Sync the repository to bastion-01 for Ansible operations."),
        ("add-oracle-shared-disks", "08-add-oracle-shared-disks.ps1", "Create and attach shared VMDK disks for Oracle RAC (run while RAC VMs are stopped)."),
        ("stage-oracle-installer", "09-stage-oracle-installer.ps1", "Copy Oracle installer ZIPs via bastion to RAC or DG nodes (-Group oracle_rac|oracle_dg)."),
        ("delete-vms", "delete-vms.ps1", "Stop and permanently delete VM directories by group or name (-Group mysql|postgresql|shared|all, -VmName ...)."),
        ("stop-vms", "stop-vms.ps1", "Stop VMs by group or name (-Group mysql|postgresql|shared|all, -VmName ...)."),
        ("stop-all-running-vms", "stop-all-running-vms.ps1", "Stop all running VMware Workstation VMs."),
        ("list-running-vms", "list-running-vms.ps1", "List running VMware Workstation VMs."),
    ]


def _run_streaming(command: list[str]) -> subprocess.CompletedProcess[str]:
    def _drain(stream, file):
        for line in stream:
            print(line, end="", file=file, flush=True)

    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    ) as proc:
        t_out = threading.Thread(target=_drain, args=(proc.stdout, sys.stdout))
        t_err = threading.Thread(target=_drain, args=(proc.stderr, sys.stderr))
        t_out.start()
        t_err.start()
        proc.wait()
        t_out.join()
        t_err.join()

    return subprocess.CompletedProcess(args=command, returncode=proc.returncode, stdout="", stderr="")


def _remote(
    sre_config: SreOperationalConfig,
    remote_command: str,
    *,
    host: str | None = None,
    dry_run: bool = False,
    secrets: list[str | None] | None = None,
    script: bool = False,
) -> RemoteOutcome:
    """Run ``remote_command`` on ``host`` (the bastion by default) through ``common run-cmd``.

    A dry run returns the request instead, with every secret in ``secrets`` masked. It is masked
    here, where the values are known, because the CLI redacting the printed text afterwards had to
    guess at the quoting - and the hop to a node quotes a quoted password again
    (``'"'"'secret'"'"'``), which the old ``--password=`` pattern did not match, so ``--dry-run``
    printed the MySQL admin password in full.
    """
    request = _remote_request(sre_config, remote_command, host=host, script=script)
    if dry_run:
        body_key = "script" if script else "command"
        for secret in secrets or []:
            if secret:
                request[body_key] = request[body_key].replace(secret, "***")
        return request
    try:
        success, data, error = run_allowing_failure("run-cmd", request)
    except CommonCliError as exc:
        return subprocess.CompletedProcess(args=["run-cmd"], returncode=SSH_DID_NOT_RUN,
                                           stdout="", stderr=f"{exc}\n")
    exit_code = data.get("exit_code")
    if exit_code is None:
        # Answered, but ran nothing: the host was not reached or the login was refused.
        return subprocess.CompletedProcess(args=["run-cmd"], returncode=SSH_DID_NOT_RUN,
                                           stdout="", stderr=f"{error or 'run-cmd ran nothing'}\n")
    return subprocess.CompletedProcess(args=["run-cmd"], returncode=int(exit_code),
                                       stdout=str(data.get("stdout") or ""),
                                       stderr=str(data.get("stderr") or ""))


def _remote_request(sre_config: SreOperationalConfig, remote_command: str, *,
                    host: str | None = None, script: bool = False) -> dict:
    """The ``run-cmd`` request, carrying every fact, so ``common`` looks nothing up (R09).

    ``assume_yes`` is the operator's own ``sre`` command answering the gate: they typed it, and
    nothing here asked before either. ``timeout_seconds`` on the access block is the *connect*
    timeout ``ssh -o ConnectTimeout=10`` had; the command itself stays unbounded, as it was - a
    playbook runs for as long as it runs.
    """
    user = sre_config.guest_user()
    bastion = sre_config.bastion_host()
    target_host = host or bastion
    # Route through bastion when the target is a non-bastion node.
    # Wrap the remote_command in a second ssh hop executed ON bastion so that
    # this machine only needs its key on bastion; bastion's key reaches all other nodes.
    # The hop's host key is pinned in the bastion's own known_hosts on first use and held to it
    # after - a node whose key changes is refused, never taken. It was StrictHostKeyChecking=no with
    # /dev/null as the known hosts: any key, every time. A lab node rebuilt on the same address gets
    # a new key: `ssh-keygen -R <ip>` on the bastion.
    hop = (f"ssh -o BatchMode=yes {HOP_HOST_KEY_OPTIONS} -o ConnectTimeout=10"
           f" {shlex.quote(user)}@{shlex.quote(target_host)}")
    if target_host != bastion:
        if script:
            # A script carries secrets: it reaches the node on the hop's stdin (a quoted heredoc
            # in the bastion's own stdin script), never as an argument of the hop.
            remote_command = f"{hop} bash -s <<'DBABRAIN_SCRIPT_EOF'\n{remote_command}\nDBABRAIN_SCRIPT_EOF\n"
        else:
            remote_command = f"{hop} {shlex.quote(remote_command)}"
    access = {"method": "ssh", "host": bastion, "username": user, "auth_type": "key",
              "timeout_seconds": 10}
    ssh_key = sre_config.ssh_identity_file()
    if ssh_key:
        access["key_file"] = ssh_key
    body_key = "script" if script else "command"
    return {"access": access, body_key: remote_command, "confirm": True, "assume_yes": True}


def _build_powershell_payload(sre_config: SreOperationalConfig) -> str:
    # The PowerShell side creates the machines, so it needs the passwords themselves — a ref
    # means nothing to it. This is the boundary where a `*_password_ref` becomes a value, which
    # is why the config file never has to hold one.
    payload = {
        "vmware": sre_config.vmware,
        "credentials": sre_config.resolved_credentials(),
        "inventory": sre_config.inventory,
        "database_defaults": sre_config.resolved_database_defaults(),
        "oracle": sre_config.oracle,
    }
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


def _resolve_script(root: Path, script_name: str, suffix: str) -> Path:
    """The script of that name in *root*, or below it. A path that leaves the folder - ``..``, an absolute one - is
    refused though a file is there: what runs is one of the shipped scripts, by name."""
    candidate = root / script_name
    if not candidate.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"{script_name!r} is not in the scripts folder {root}: name a script of it.")
    if candidate.suffix.lower() != suffix:
        candidate = candidate.with_suffix(suffix)
    if not candidate.exists():
        raise FileNotFoundError(f"Script not found: {candidate}")
    return candidate


def _join_remote(commands: list[str]) -> str:
    return " && ".join(commands)
