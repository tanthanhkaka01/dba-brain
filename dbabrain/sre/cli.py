from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from dbabrain.lib.config import load_config, resolve_config_path
from dbabrain.lib.paths import TOOL_ROOT
from dbabrain.logging_ops import (
    LOG_SCOPE_ENV_VAR,
    build_log_paths,
    log_event,
    log_function_call,
    log_command_failure,
    log_function_error,
    setup_app_logger,
)
from dbabrain.logging_ops.runtime_stdout import patch_stdout
from dbabrain.sre import adhoc_cmd, run_filled
from dbabrain.sre.automation import list_known_workflows
from dbabrain.sre.config import SreOperationalConfig, load_sre_operational_config
from dbabrain.lib.docker_db_spec import (
    DEFAULT_STAGE_DIR,
    ENGINE_META,
    VALID_ENGINES,
    VALID_MODES,
    DockerDbSpec,
)
from dbabrain.lib import docker_db_registry as docker_register
from dbabrain.lib import lab_folders
from dbabrain.lib.docker_db_registry import DockerDbRequestError
from dbabrain.lib.stdout_lines import line_by_line
from dbabrain.sre.inventory import list_inventory_assets
from dbabrain.sre.service import (
    check_mysql_cluster,
    check_postgresql_ha,
    check_shared_vms,
    list_vmware_commands,
    run_bastion_ansible,
    run_bastion_ansible_playbook,
    run_bastion_script,
    run_powershell_script,
    run_ssh_command,
)

_REQUIRES_SRE_CONFIG = frozenset({
    "inventory-assets",
    "check-shared-vms",
    "check-mysql-cluster",
    "check-postgresql-ha",
    "run-powershell",
    "run-bastion-script",
    "run-bastion-playbook",
    "run-bastion-ansible",
    "ssh",
    "setup-sequence",
})

# Each entry is a list of argv tokens passed to the child `dbabrain.sre.cli` process
# (everything after `--config <path>`). The subcommand is always first.
_SEQUENCE_STEPS: dict[str, list[list[str]]] = {
    "shared": [
        ["run-powershell", "01-clone-vms", "--", "-Group", "shared"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "shared", "-CpuCount", "2", "-MemoryGB", "2"],
        ["run-powershell", "03-start-vms", "--", "-Group", "shared"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "shared"],
        ["run-powershell", "08-deploy-host-ssh-key", "--", "-Group", "shared"],
    ],
    "mysql": [
        ["run-powershell", "01-clone-vms", "--", "-Group", "shared"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "shared", "-CpuCount", "2", "-MemoryGB", "2"],
        ["run-powershell", "03-start-vms", "--", "-Group", "shared"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "shared"],
        ["run-powershell", "stop-vms", "--", "-VmName", "mon-01"],
        ["run-powershell", "stop-vms", "--", "-VmName", "log-01"],
        ["run-powershell", "01-clone-vms", "--", "-Group", "mysql"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "mysql", "-CpuCount", "2", "-MemoryGB", "4"],
        ["run-powershell", "03-start-vms", "--", "-Group", "mysql"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "mysql"],
        ["run-powershell", "07-bootstrap-bastion-ansible", "--", "-TargetGroup", "mysql"],
        # Windows host key must be deployed before run-bastion-script needs SSH access to bastion.
        # Only bastion-01 is running at this point (mon-01/log-01 were stopped in steps 5-6).
        ["run-powershell", "08-deploy-host-ssh-key", "--", "-VmName", "bastion-01"],
        # Install Ansible on bastion and configure SSH/NOPASSWD sudo on DB nodes.
        ["run-bastion-script", "bootstrap-bastion-ansible", "--", "mysql"],
        ["run-bastion-playbook", "automation/ansible/playbooks/mysql-cluster.yml", "-i", "inventory/mysql/hosts.yml"],
    ],
    "postgresql": [
        ["run-powershell", "01-clone-vms", "--", "-Group", "shared"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "shared", "-CpuCount", "2", "-MemoryGB", "2"],
        ["run-powershell", "03-start-vms", "--", "-Group", "shared"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "shared"],
        ["run-powershell", "stop-vms", "--", "-VmName", "mon-01"],
        ["run-powershell", "stop-vms", "--", "-VmName", "log-01"],
        ["run-powershell", "01-clone-vms", "--", "-Group", "postgresql"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "postgresql", "-CpuCount", "2", "-MemoryGB", "4"],
        ["run-powershell", "03-start-vms", "--", "-Group", "postgresql"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "postgresql"],
        ["run-powershell", "07-bootstrap-bastion-ansible", "--", "-TargetGroup", "postgresql"],
        ["run-powershell", "08-deploy-host-ssh-key", "--", "-VmName", "bastion-01"],
        ["run-bastion-script", "bootstrap-bastion-ansible", "--", "postgresql"],
        ["run-bastion-playbook", "automation/ansible/playbooks/postgresql-ha.yml", "-i", "inventory/postgresql/hosts.yml"],
    ],
    "mssql": [
        ["run-powershell", "01-clone-vms", "--", "-Group", "shared"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "shared", "-CpuCount", "2", "-MemoryGB", "2"],
        ["run-powershell", "03-start-vms", "--", "-Group", "shared"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "shared"],
        ["run-powershell", "stop-vms", "--", "-VmName", "mon-01"],
        ["run-powershell", "stop-vms", "--", "-VmName", "log-01"],
        ["run-powershell", "01-clone-vms", "--", "-Group", "sqlserver"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "sqlserver", "-CpuCount", "2", "-MemoryGB", "4"],
        ["run-powershell", "03-start-vms", "--", "-Group", "sqlserver"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "sqlserver"],
        ["run-powershell", "07-bootstrap-bastion-ansible", "--", "-TargetGroup", "sqlserver"],
        ["run-powershell", "08-deploy-host-ssh-key", "--", "-VmName", "bastion-01"],
        ["run-bastion-script", "bootstrap-bastion-ansible", "--", "sqlserver"],
        ["run-bastion-playbook", "automation/ansible/playbooks/sqlserver-ag.yml", "-i", "inventory/sqlserver/hosts.yml"],
    ],
    "oracle-rac": [
        ["run-powershell", "01-clone-vms", "--", "-Group", "shared"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "shared", "-CpuCount", "2", "-MemoryGB", "2"],
        ["run-powershell", "03-start-vms", "--", "-Group", "shared"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "shared"],
        ["run-powershell", "stop-vms", "--", "-VmName", "mon-01"],
        ["run-powershell", "stop-vms", "--", "-VmName", "log-01"],
        # Bootstrap the Oracle Linux template: enables sshd + vmtoolsd, refreshes base-os snapshot.
        # Must run before cloning so the cloned VMs inherit SSH and VMware Tools.
        ["run-powershell", "00-bootstrap-template-remote-access", "--", "-Template", "oraclelinux"],
        # Stop any existing oracle_rac VMs before -Force re-clone (safe if none exist).
        ["run-powershell", "stop-vms", "--", "-Group", "oracle_rac"],
        # -Force removes old VM dirs so clones always come from the freshly bootstrapped snapshot.
        ["run-powershell", "01-clone-vms", "--", "-Group", "oracle_rac", "-Force"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "oracle_rac", "-CpuCount", "4", "-MemoryGB", "12"],
        # Shared disks must be attached BEFORE VMs are powered on.
        ["run-powershell", "08-add-oracle-shared-disks"],
        ["run-powershell", "03-start-vms", "--", "-Group", "oracle_rac"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "oracle_rac"],
        ["run-powershell", "07-bootstrap-bastion-ansible", "--", "-TargetGroup", "oracle_rac"],
        ["run-powershell", "08-deploy-host-ssh-key", "--", "-VmName", "bastion-01"],
        ["run-bastion-script", "bootstrap-bastion-ansible", "--", "oracle_rac"],
        # oracle-rac-os-prep creates the grid user and oinstall group that
        # 09-stage-oracle-installer needs for chown. Run os-prep first.
        ["run-bastion-playbook", "automation/ansible/playbooks/oracle-rac-os-prep.yml", "-i", "inventory/oracle/rac/hosts.yml"],
        ["run-powershell", "09-stage-oracle-installer", "--", "-Group", "oracle_rac"],
        ["run-bastion-playbook", "automation/ansible/playbooks/oracle-rac-grid.yml", "-i", "inventory/oracle/rac/hosts.yml"],
        ["run-bastion-playbook", "automation/ansible/playbooks/oracle-rac-db.yml", "-i", "inventory/oracle/rac/hosts.yml"],
    ],
    "oracle-dg": [
        ["run-powershell", "01-clone-vms", "--", "-Group", "shared"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "shared", "-CpuCount", "2", "-MemoryGB", "2"],
        ["run-powershell", "03-start-vms", "--", "-Group", "shared"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "shared"],
        ["run-powershell", "stop-vms", "--", "-VmName", "mon-01"],
        ["run-powershell", "stop-vms", "--", "-VmName", "log-01"],
        # Bootstrap the Oracle Linux template: enables sshd + vmtoolsd, refreshes base-os snapshot.
        ["run-powershell", "00-bootstrap-template-remote-access", "--", "-Template", "oraclelinux"],
        # Stop any existing oracle_dg VMs before -Force re-clone (safe if none exist).
        ["run-powershell", "stop-vms", "--", "-Group", "oracle_dg"],
        # -Force removes old VM dirs so clones always come from the freshly bootstrapped snapshot.
        ["run-powershell", "01-clone-vms", "--", "-Group", "oracle_dg", "-Force"],
        ["run-powershell", "02-set-vm-resources", "--", "-Group", "oracle_dg", "-CpuCount", "2", "-MemoryGB", "8"],
        ["run-powershell", "03-start-vms", "--", "-Group", "oracle_dg"],
        ["run-powershell", "04-fix-guest-identity", "--", "-Group", "oracle_dg"],
        ["run-powershell", "07-bootstrap-bastion-ansible", "--", "-TargetGroup", "oracle_dg"],
        ["run-powershell", "08-deploy-host-ssh-key", "--", "-VmName", "bastion-01"],
        ["run-bastion-script", "bootstrap-bastion-ansible", "--", "oracle_dg"],
        # oracle-dg-os-prep creates the oracle user and oinstall group that
        # 09-stage-oracle-installer needs for chown. Run os-prep first.
        ["run-bastion-playbook", "automation/ansible/playbooks/oracle-dg-os-prep.yml", "-i", "inventory/oracle/dataguard/hosts.yml"],
        ["run-powershell", "09-stage-oracle-installer", "--", "-Group", "oracle_dg"],
        ["run-bastion-playbook", "automation/ansible/playbooks/oracle-dg-primary.yml", "-i", "inventory/oracle/dataguard/hosts.yml"],
        ["run-bastion-playbook", "automation/ansible/playbooks/oracle-dg-standby.yml", "-i", "inventory/oracle/dataguard/hosts.yml"],
    ],
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="dbabrain SRE CLI.")
    parser.add_argument(
        "--config",
        default=None,
        help="Path to dbabrain config JSON. Defaults to config.sre.json or config.json.",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=1800,
        help="Timeout in seconds for remote commands.",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("list-workflows", help="List known dbabrain.sre workflows.").set_defaults(
        handler=_handle_list_workflows
    )
    subparsers.add_parser("inventory-assets", help="List inventory nodes from SRE config.").set_defaults(
        handler=_handle_inventory_assets
    )
    subparsers.add_parser("vmware-list", help="List available VMware wrapper commands.").set_defaults(
        handler=_handle_vmware_list
    )

    for cmd, description in [
        ("check-shared-vms", "Validate shared VM identity and system state."),
        ("check-mysql-cluster", "Validate MySQL service and InnoDB Cluster topology."),
        ("check-postgresql-ha", "Validate PostgreSQL service and streaming replication."),
    ]:
        p = subparsers.add_parser(cmd, help=description)
        p.add_argument("--dry-run", action="store_true", help="Print resolved commands without executing.")
        if cmd == "check-shared-vms":
            p.add_argument(
                "--vm-name",
                nargs="+",
                metavar="NAME",
                help="Limit check to one or more VM names (e.g. bastion-01 mon-01).",
            )
        p.set_defaults(handler=_handle_check, check_command=cmd)

    ps_parser = subparsers.add_parser(
        "run-powershell",
        help="Run a PowerShell script from sre.automation.powershell_dir.",
    )
    ps_parser.add_argument("script", help="Script name, with or without .ps1.")
    ps_parser.add_argument("script_args", nargs=argparse.REMAINDER, help="Arguments passed to the script.")
    ps_parser.add_argument("--dry-run", action="store_true")
    ps_parser.set_defaults(handler=_handle_run_powershell)

    bs_parser = subparsers.add_parser(
        "run-bastion-script",
        help="Run a Bash script on bastion-01 through SSH.",
    )
    bs_parser.add_argument("script", help="Script name under sre.automation.bash_dir.")
    bs_parser.add_argument("script_args", nargs=argparse.REMAINDER)
    bs_parser.add_argument("--dry-run", action="store_true")
    bs_parser.set_defaults(handler=_handle_run_bastion_script)

    bp_parser = subparsers.add_parser(
        "run-bastion-playbook",
        help="Run ansible-playbook on bastion-01 through SSH.",
    )
    bp_parser.add_argument("playbook", help="Playbook path relative to the synced repo root.")
    bp_parser.add_argument("--inventory", "-i", help="Inventory path relative to repo root.")
    bp_parser.add_argument("playbook_args", nargs=argparse.REMAINDER)
    bp_parser.add_argument("--dry-run", action="store_true")
    bp_parser.set_defaults(handler=_handle_run_bastion_playbook)

    ba_parser = subparsers.add_parser(
        "run-bastion-ansible",
        help="Run an Ansible ad hoc command on bastion-01 through SSH.",
    )
    ba_parser.add_argument("target", help="Ansible target pattern.")
    ba_parser.add_argument("--inventory", "-i", help="Inventory path relative to repo root.")
    ba_parser.add_argument("ansible_args", nargs=argparse.REMAINDER)
    ba_parser.add_argument("--dry-run", action="store_true")
    ba_parser.set_defaults(handler=_handle_run_bastion_ansible)

    ssh_parser = subparsers.add_parser(
        "ssh",
        help="Run a command through SSH using the configured guest user.",
    )
    ssh_parser.add_argument("host", help="Target host name or IP.")
    ssh_parser.add_argument("command_args", nargs=argparse.REMAINDER)
    ssh_parser.add_argument("--dry-run", action="store_true")
    ssh_parser.add_argument(
        "--stdin", action="store_true",
        help="Read the command from stdin, and send it as a script: nothing it carries reaches an "
             "argument list here or on the bastion. Give it before the host - everything after "
             "the host is the remote command.")
    ssh_parser.set_defaults(handler=_handle_ssh)

    ss_parser = subparsers.add_parser(
        "setup-sequence",
        help="Run a complete cluster setup sequence by invoking individual SRE sub-commands.",
    )
    ss_parser.add_argument(
        "db_type",
        choices=list(_SEQUENCE_STEPS),
        help="Database type to set up.",
    )
    ss_parser.add_argument("--dry-run", action="store_true", help="Pass --dry-run to every step.")
    ss_parser.add_argument(
        "--from-step",
        type=int,
        default=1,
        metavar="N",
        help="Resume from step N (1-based). Earlier steps are skipped.",
    )
    ss_parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help="Continue to the next step even if a step exits non-zero.",
    )
    ss_parser.set_defaults(handler=_handle_setup_sequence)

    cdd = subparsers.add_parser(
        "create-db-docker",
        help="Create a lab database Docker instance (postgres/mysql/mssql/oracle) and register its "
             "connection — locally, or directly on a remote Ubuntu host via --remote-host/--remote-user.",
    )
    cdd.add_argument("--name", required=True, help="Instance name (letters, numbers, underscore, dash).")
    cdd.add_argument("--engine", required=True, choices=list(VALID_ENGINES))
    cdd.add_argument("--version", required=True, help="Image version/tag (e.g. 16, 8.4, 2022-latest).")
    cdd.add_argument("--mode", default="single", choices=list(VALID_MODES))
    cdd.add_argument("--replicas", type=int, default=None,
                     help="Standby count for ha-lab mode (default 2). Invalid with --mode single.")
    cdd.add_argument("--host-port", dest="host_port", type=int, default=None,
                     help="Host port to publish the (primary) instance on. Default: the engine's "
                          "own port (postgres 5432, mysql 3306, mssql 1433) — pick another when it "
                          "is already taken on the worker.")
    cdd.add_argument("--password-ref", "--password-env", dest="password_env", default=None,
                     help="Env var / secret ref holding the DB password (never hardcoded). "
                          "Default: <NAME>_PASSWORD, so each instance has its own ref.")
    cdd.add_argument("--password-text", dest="password_text", default=None,
                     help="The password value itself. Stored under --password-env in the encrypted "
                          "secret store, then used to provision. Convenient by hand; note it is "
                          "visible in the process list while the command runs.")
    cdd.add_argument("--password-text-env", dest="password_text_env", default=None,
                     help="Name of an environment variable holding the password value instead. "
                          "This is how the Telegram command passes it: nothing sensitive is "
                          "rendered into argv.")
    cdd.add_argument("--overwrite-secret", dest="overwrite_secret", action="store_true",
                     help="Allow --password-text-env to replace an existing value for that ref.")
    cdd.add_argument("--containers-dir", default=None,
                     help="Base dir for instance folders. Default: what this node states in "
                          "sre_config.json (sre.docker_db.containers_dir). There is no other "
                          "default: a node that states none must give the flag.")
    cdd.add_argument("--backup-mount", dest="backup_mount", default=None,
                     help="Host directory bind-mounted into the container at the SAME path, so a "
                          "restore can hand the engine a path the workflow wrote to over SSH. "
                          "SQL Server takes what this node states in sre_config.json "
                          "(sre.docker_db.backup_mount) and is refused when neither says; other "
                          "engines have none. Pass an empty string (or '-') to create no mount.")
    cdd.add_argument("--network-subnet", dest="network_subnet", default="",
                     help="CIDR for this instance's compose network (e.g. 172.30.42.0/24). Default: a "
                          "/24 derived from --name inside 172.30.0.0/16. Never left to Docker's own "
                          "address pool, which spans 172.17-172.31 and has twice taken a production "
                          "database off the map by claiming a range the estate routes.")
    cdd.add_argument("--data-host-dir", dest="data_host_dir", default="",
                     help="PostgreSQL single only (0.37.0): keep the data in this HOST folder (bound at "
                          "/var/lib/postgresql) instead of a Docker named volume - e.g. on a share. "
                          "Recorded with the connection.")
    cdd.add_argument("--run-as", dest="run_as", default="",
                     help="uid:gid the container runs as (0.37.0) - for a host folder whose files only one "
                          "uid can own, such as an NFS share mapping every user to one uid. Recorded "
                          "with the connection.")
    cdd.add_argument("--timezone", default="",
                     help="Single instance (0.40.0): the container's time zone, an IANA name such as "
                          "Asia/Ho_Chi_Minh - the clock the database reads its own time in. Default: the "
                          "image's, UTC. Recorded with the connection.")
    cdd.add_argument("--worker-host", default="", help="DB host/IP to record in the connection entry.")
    cdd.add_argument("--data-dir", default=None, help="Override the data dir for the connection registry.")
    cdd.add_argument("--registry", default=None, help="Override the connection registry file path.")
    cdd.add_argument("--no-register", dest="register", action="store_false",
                     help="Create the instance but do not register the connection.")
    cdd.add_argument("--key", default=None, help="Secret passphrase (resolves the password from the secret store).")
    cdd.add_argument("--key-base64", dest="key_base64", default=None, help="Base64 secret passphrase.")
    cdd.add_argument("--health-timeout", dest="health_timeout", type=int, default=None,
                     help="Seconds to wait for every node to become healthy. Default: the "
                          "engine's own ceiling (oracle needs far longer than the rest - its "
                          "first start creates the database).")
    cdd.add_argument("--force", action="store_true",
                     help="Clean-recreate an existing instance: docker compose down -v (removes its "
                          "containers AND data volumes) before rebuilding. Required to change engine version.")
    cdd.add_argument("--dry-run", action="store_true",
                     help="Print the generated compose/.env/connection/commands without changing anything.")
    cdd.add_argument("--remote-host", dest="remote_host", default="",
                     help="Provision on this Ubuntu host over SSH instead of locally (run the CLI on "
                          "the master, docker runs on the remote machine — no intermediate hop). "
                          "Needs docker + compose installed there and the containers dir writable by the user.")
    cdd.add_argument("--remote-user", dest="remote_user", default="",
                     help="SSH user on --remote-host.")
    cdd.add_argument("--remote-port", dest="remote_port", type=int, default=22,
                     help="SSH port on --remote-host (default 22).")
    cdd.add_argument("--remote-password", dest="remote_password", default=None,
                     help="SSH password value (visible in the process list; prefer -ref or -env).")
    cdd.add_argument("--remote-password-ref", dest="remote_password_ref", default=None,
                     help="Secret-store ref holding the SSH password (decrypted with --key/--key-base64).")
    cdd.add_argument("--stored-login-of-its-host", dest="stored_login_of_its_host", action="store_true",
                     help="A stored password (--remote-password-ref) is sent only to the host the inventory gives it "
                          "to. How the Telegram command runs this: whoever may run it names the host and the ref.")
    cdd.add_argument("--remote-password-env", dest="remote_password_env", default=None,
                     help="Name of an env var holding the SSH password (how the Telegram command "
                          "passes it, so nothing sensitive reaches argv).")
    cdd.add_argument("--remote-key", dest="remote_key", default=None,
                     help="SSH private key for key-auth hosts (e.g. Oracle Cloud), used instead of a "
                          "password. A bare file name is looked up in data/ssh_keys/; an absolute "
                          "path is used as-is.")
    cdd.add_argument("--install-docker", dest="install_docker", action="store_true",
                     help="With --remote-host: install docker + compose on the VM over SSH if "
                          "missing (needs sudo), add the SSH user to the docker group, and create "
                          "the containers dir. Idempotent — a host that already has Docker is left as-is.")
    cdd.set_defaults(handler=_handle_create_db_docker)

    mdd = subparsers.add_parser(
        "move-db-docker",
        help="Move an existing lab database Docker instance to another host: its image, compose "
             "file, .env and the contents of its named volumes, then start it there.",
    )
    mdd.add_argument("--name", required=True,
                     help="Instance name — the directory name under the containers dir, which is "
                          "also the compose project name.")
    mdd.add_argument("--from-target", dest="from_target", required=True,
                     help="Source host: a server_id or ip from db_instances.json (its cmd_access "
                          "block and credential are used, so no password is typed here).")
    mdd.add_argument("--to-target", dest="to_target", required=True,
                     help="Destination host, resolved the same way.")
    mdd.add_argument("--containers-dir", default=None,
                     help="Instance folders on the SOURCE. Default: what this node states in "
                          "sre_config.json (sre.docker_db.containers_dir); no other default.")
    mdd.add_argument("--to-containers-dir", dest="dest_containers_dir", default="",
                     help="Instance folders on the DESTINATION. Default: the same as the source.")
    mdd.add_argument("--stage-dir", dest="stage_dir", default=DEFAULT_STAGE_DIR,
                     help="The folder a private one for the bundle is made in, on both hosts (default "
                          f"{DEFAULT_STAGE_DIR}). Another one must be the SSH login's own, mode 700.")
    mdd.add_argument("--no-volumes", dest="include_volumes", action="store_false",
                     help="Ship the image and the compose files only. The moved instance then "
                          "initialises an EMPTY database on first start — say this deliberately.")
    mdd.add_argument("--commit-container", dest="commit_container", action="store_true",
                     help="Move the container's own filesystem too, by committing it to an image "
                          "first. Needed whenever the engine writes outside its declared volumes "
                          "— gvenzl/oracle-xe:11 keeps XE's datafiles at /u01/app/oracle/oradata, "
                          "which no volume covers. Without it such a move ships an EMPTY database "
                          "that reports itself healthy; the mover refuses rather than let that "
                          "happen, and names this flag.")
    mdd.add_argument("--stop-source", dest="stop_source", action="store_true",
                     help="A move rather than a clone: take the source stack down once the "
                          "destination is healthy. Its volumes and files are kept.")
    mdd.add_argument("--keep-stage", dest="keep_stage", action="store_true",
                     help="Leave the bundle on both hosts (for inspection, or a second attempt).")
    mdd.add_argument("--engine", default="",
                     help="Engine of the instance, for the health probe. Default: whatever "
                          "data/docker_db_connections.json records for it.")
    mdd.add_argument("--health-timeout", dest="health_timeout", type=int, default=0,
                     help="Seconds to wait for the moved stack to become healthy. Default: the "
                          "engine's own ceiling.")
    mdd.add_argument("--no-register", dest="register", action="store_false",
                     help="Do not repoint the connection entry at the new host.")
    mdd.add_argument("--force", action="store_true",
                     help="Replace an instance of the same name on the destination — this DESTROYS "
                          "it and its volumes there before the moved one is written.")
    mdd.add_argument("--data-dir", default=None)
    mdd.add_argument("--dry-run", action="store_true",
                     help="Read the source and print what would be moved. Touches nothing.")
    mdd.add_argument("--key", default=None, help="Secret passphrase (resolves the SSH credentials).")
    mdd.add_argument("--key-base64", dest="key_base64", default=None, help="Base64 secret passphrase.")
    mdd.set_defaults(handler=_handle_move_db_docker)

    rdc = subparsers.add_parser(
        "register-db-connection",
        help="Register a database connection under data/ without creating a Docker instance.",
    )
    rdc.add_argument("--name", required=True)
    rdc.add_argument("--engine", required=True, choices=list(VALID_ENGINES))
    rdc.add_argument("--host", required=True)
    rdc.add_argument("--port", type=int, required=True)
    rdc.add_argument("--database", default=None, help="Default database (defaults to the engine default).")
    rdc.add_argument("--username", default=None, help="Login user (defaults to the engine default).")
    rdc.add_argument("--password-ref", "--password-env", dest="password_env", required=True,
                     help="The secret REF the password is stored under (--password-env is the old "
                          "spelling, still taken).")
    rdc.add_argument("--version", default="", help="Optional image version to record.")
    rdc.add_argument("--mode", default="single", choices=list(VALID_MODES))
    rdc.add_argument("--compose-path", dest="compose_path", default="", help="Optional compose path to record.")
    rdc.add_argument("--data-dir", default=None)
    rdc.add_argument("--registry", default=None)
    rdc.add_argument("--dry-run", action="store_true")
    rdc.set_defaults(handler=_handle_register_db_connection)

    rca = subparsers.add_parser(
        "run-cmd-adhoc",
        help="Run one shell command on a host named by server_id, the login resolved by the app.",
        description=adhoc_cmd.USAGE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rca.add_argument("request", metavar="REQUEST", help="One JSON object: inline, @file or -.")
    rca.add_argument("--data-dir", default=None, help="Override data/ directory.")
    rca.add_argument("--key", default=None, help="Secret passphrase (resolves the host login).")
    rca.add_argument("--key-base64", dest="key_base64", default=None, help="Base64 secret passphrase.")
    rca.add_argument("--dry-run", action="store_true",
                     help="Print the request run-cmd would receive, the password masked; "
                          "asks nothing, runs nothing.")
    rca.set_defaults(handler=None)

    rfl = subparsers.add_parser(
        "run-filled",
        help="Run one common.cli command, its login and policy filled from this node's inventory.",
        description=run_filled.USAGE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rfl.add_argument("filled_command", metavar="COMMAND", help="The common.cli command to run.")
    rfl.add_argument("request", metavar="REQUEST", help="Its JSON request: inline, @file or -.")
    rfl.add_argument("--data-dir", default=None, help="Override data/ directory.")
    rfl.add_argument("--key", default=None, help="Secret passphrase (resolves the login).")
    rfl.add_argument("--key-base64", dest="key_base64", default=None, help="Base64 secret passphrase.")
    rfl.add_argument("--dry-run", action="store_true",
                     help="Print the filled request, every password masked; runs nothing.")
    rfl.set_defaults(handler=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    line_by_line()
    parser = build_parser()
    args = parser.parse_args(list(argv or sys.argv[1:]))
    if not hasattr(args, "handler"):
        parser.print_help()
        return 0
    if args.command in ("run-cmd-adhoc", "run-filled"):
        return _run_cmd_adhoc(args)  # it takes its key, then asks the gate below itself
    # 1.0.0: the SRE commands need a dbabrain key. The passphrase first - the key is in the store.
    from dbabrain.lib.secret_text import set_key_env

    try:
        set_key_env(getattr(args, "key", None), getattr(args, "key_base64", None))
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    refused = _key_door()
    if refused is not None:
        return refused

    logger = None
    try:
        config_path = str(resolve_config_path("sre", args.config))
        config = load_config(config_path)
        log_scope = os.getenv(LOG_SCOPE_ENV_VAR) or "sre"
        _main_log_path, runtime_log_path = build_log_paths(config.log_dir, log_scope)
        patch_stdout(runtime_log_path, app_name="dbabrain_sre")
        logger = setup_app_logger(config, app_name="dbabrain_sre", log_scope=log_scope)

        sre_config: SreOperationalConfig | None = None
        if args.command in _REQUIRES_SRE_CONFIG:
            sre_config = load_sre_operational_config(config_path)

        return int(args.handler(args, logger, sre_config=sre_config))
    except Exception as exc:  # noqa: BLE001 - CLI boundary.
        if logger:
            log_command_failure(logger, function_name="sre.cli", exc=exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def _handle_list_workflows(args: argparse.Namespace, logger, *, sre_config=None) -> int:
    log_function_call(logger, function_name="sre.list_workflows")
    for name, description, cli_args in list_known_workflows():
        print(f"{name}\t{description}\t{subprocess.list2cmdline(cli_args)}")
    log_event(logger, level="logging", message="Listed dbabrain.sre workflows.")
    return 0


def _handle_inventory_assets(args: argparse.Namespace, logger, *, sre_config: SreOperationalConfig) -> int:
    log_function_call(logger, function_name="sre.inventory_assets")
    assets = list_inventory_assets(sre_config)
    if not assets:
        print("No inventory groups found in SRE config.")
    for group_name, count, names in assets:
        nodes_str = ", ".join(names) if names else "(none)"
        print(f"{group_name}\t{count} nodes\t{nodes_str}")
    log_event(logger, level="logging", message=f"Listed SRE inventory assets groups={len(assets)}.")
    return 0


def _handle_vmware_list(args: argparse.Namespace, logger, *, sre_config=None) -> int:
    log_function_call(logger, function_name="sre.vmware_list")
    for name, script, description in list_vmware_commands():
        print(f"{name}\t{script}\t{description}")
    log_event(logger, level="logging", message="Listed VMware wrapper commands.")
    return 0


def _handle_check(args: argparse.Namespace, logger, *, sre_config: SreOperationalConfig) -> int:
    cmd = args.check_command
    log_function_call(logger, function_name=f"sre.{cmd}")
    dispatch = {
        "check-shared-vms": check_shared_vms,
        "check-mysql-cluster": check_mysql_cluster,
        "check-postgresql-ha": check_postgresql_ha,
    }
    kwargs: dict = {"dry_run": args.dry_run}
    if cmd == "check-shared-vms" and getattr(args, "vm_name", None):
        kwargs["vm_names"] = args.vm_name
    results = dispatch[cmd](sre_config, **kwargs)
    failed = _emit_results(results, dry_run=args.dry_run)
    level = "logging" if failed == 0 else "error"
    log_event(logger, level=level, message=f"{cmd} checks={len(results)} failed={failed}.")
    return 1 if failed else 0


def _handle_run_powershell(args: argparse.Namespace, logger, *, sre_config: SreOperationalConfig) -> int:
    log_function_call(logger, function_name="sre.run_powershell")
    result = run_powershell_script(
        sre_config, script_name=args.script, args=_strip_sep(args.script_args), dry_run=args.dry_run
    )
    return _emit_single(result, dry_run=args.dry_run, logger=logger, label=f"run-powershell:{args.script}")


def _handle_run_bastion_script(args: argparse.Namespace, logger, *, sre_config: SreOperationalConfig) -> int:
    log_function_call(logger, function_name="sre.run_bastion_script")
    result = run_bastion_script(
        sre_config, script_name=args.script, args=_strip_sep(args.script_args), dry_run=args.dry_run
    )
    return _emit_single(result, dry_run=args.dry_run, logger=logger, label=f"run-bastion-script:{args.script}")


def _handle_run_bastion_playbook(args: argparse.Namespace, logger, *, sre_config: SreOperationalConfig) -> int:
    log_function_call(logger, function_name="sre.run_bastion_playbook")
    result = run_bastion_ansible_playbook(
        sre_config,
        playbook=args.playbook,
        inventory=args.inventory,
        args=_strip_sep(args.playbook_args),
        dry_run=args.dry_run,
    )
    return _emit_single(result, dry_run=args.dry_run, logger=logger, label=f"run-bastion-playbook:{args.playbook}")


def _handle_run_bastion_ansible(args: argparse.Namespace, logger, *, sre_config: SreOperationalConfig) -> int:
    log_function_call(logger, function_name="sre.run_bastion_ansible")
    result = run_bastion_ansible(
        sre_config,
        target=args.target,
        inventory=args.inventory,
        args=_strip_sep(args.ansible_args),
        dry_run=args.dry_run,
    )
    return _emit_single(result, dry_run=args.dry_run, logger=logger, label=f"run-bastion-ansible:{args.target}")


def _handle_ssh(args: argparse.Namespace, logger, *, sre_config: SreOperationalConfig) -> int:
    log_function_call(logger, function_name="sre.ssh")
    command_args = _strip_sep(args.command_args)
    script_text = None
    if args.stdin:
        if command_args:
            print("sre ssh: give the command on stdin or as arguments, not both.", file=sys.stderr)
            return 2
        script_text = sys.stdin.read()
    result = run_ssh_command(
        sre_config, host=args.host, command_args=command_args, dry_run=args.dry_run,
        script_text=script_text,
    )
    return _emit_single(result, dry_run=args.dry_run, logger=logger, label=f"ssh:{args.host}")


def _handle_setup_sequence(args: argparse.Namespace, logger, *, sre_config=None) -> int:
    log_function_call(logger, function_name="sre.setup_sequence")
    config_path = str(resolve_config_path("sre", args.config))
    db_type: str = args.db_type
    dry_run: bool = bool(args.dry_run)
    from_step: int = int(args.from_step or 1)
    continue_on_error: bool = bool(args.continue_on_error)

    steps = list(_SEQUENCE_STEPS[db_type])

    # Oracle sequences clone from Oracle Linux, not the shared Ubuntu template.
    # Inject -Template from oracle.rac_template_name / oracle.dg_template_name.
    if sre_config and db_type in ("oracle-rac", "oracle-dg"):
        _tmpl_key = "rac_template_name" if db_type == "oracle-rac" else "dg_template_name"
        _oracle_group = "oracle_rac" if db_type == "oracle-rac" else "oracle_dg"
        _oracle_tmpl = str(sre_config.oracle.get(_tmpl_key) or "").strip()
        if _oracle_tmpl:
            steps = [
                step + ["-Template", _oracle_tmpl]
                if (step[:2] == ["run-powershell", "01-clone-vms"]
                    and "-Group" in step and _oracle_group in step)
                else step
                for step in steps
            ]

    total = len(steps)
    log_event(
        logger,
        level="logging",
        message=f"sre.setup_sequence.start|db_type={db_type} steps={total} dry_run={dry_run} from_step={from_step}",
    )
    print(f"[setup-sequence] db_type={db_type}  total_steps={total}  dry_run={dry_run}", flush=True)

    errors = 0
    for index, step_argv in enumerate(steps, start=1):
        step_label = subprocess.list2cmdline(step_argv)
        if index < from_step:
            print(f"[step {index:>2}/{total}] SKIP  {step_label}", flush=True)
            continue

        if dry_run:
            child_step = [step_argv[0], "--dry-run", *step_argv[1:]]
        else:
            child_step = list(step_argv)
        child_argv = [sys.executable, "-m", "dbabrain.sre.cli", "--config", config_path, *child_step]

        print(f"[step {index:>2}/{total}] START {step_label}", flush=True)
        log_event(logger, level="logging", message=f"sre.setup_sequence.step.start|step={index} db_type={db_type} cmd={step_label}")

        result = subprocess.run(child_argv, check=False)
        rc = result.returncode

        status = "OK" if rc == 0 else f"FAIL (exit={rc})"
        level = "logging" if rc == 0 else "error"
        print(f"[step {index:>2}/{total}] {status}  {step_label}", flush=True)
        log_event(logger, level=level, message=f"sre.setup_sequence.step.done|step={index} db_type={db_type} exit={rc}")

        if rc != 0:
            errors += 1
            if not continue_on_error:
                print(
                    f"[setup-sequence] Aborted at step {index}/{total}. "
                    "Use --continue-on-error to proceed past failures.",
                    file=sys.stderr,
                )
                return rc

    if errors:
        print(f"[setup-sequence] Completed with {errors} failed step(s).", file=sys.stderr)
        log_event(logger, level="error", message=f"sre.setup_sequence.done|db_type={db_type} steps={total} errors={errors}")
        return 1

    print(f"[setup-sequence] All {total} steps completed successfully.", flush=True)
    log_event(logger, level="logging", message=f"sre.setup_sequence.done|db_type={db_type} steps={total} errors=0")
    return 0


def _resolve_data_dir(config_path: str, override: str | None) -> str:
    if override:
        return override
    from pathlib import Path
    path = Path(config_path).absolute()  # never resolve(): config.json is a link into memory on a sealed worker
    # sre config often resolves to data/sre_config.json -> its parent is the data dir.
    if path.parent.name == "data":
        return str(path.parent)
    return str(path.parent / "data")


def _typed_remote_password(args: argparse.Namespace) -> str | None:
    """The SSH password in the variable ``--remote-password-env`` names - ``None`` when the flag is not given.

    How a password typed in a chat arrives: on no command line. The variable's name was handed on as a secret-store
    ref, which no store holds, so a typed password signed in nowhere."""
    from dbabrain.lib.secret_value import is_node_key

    name = str(getattr(args, "remote_password_env", None) or "").strip()
    if not name:
        return None
    if args.remote_password or args.remote_password_ref:
        raise DockerDbRequestError("--remote-password-env and --remote-password / --remote-password-ref each give the "
                                   "SSH password; state one.")
    if is_node_key(name):
        raise DockerDbRequestError(f"{name} is one of this node's own keys - it is never a password.")
    value = os.environ.get(name, "").strip()
    if not value:
        raise DockerDbRequestError(f"--remote-password-env {name} names an environment variable that is empty; pass "
                                   "the SSH password there, or give --remote-password-ref for a stored one.")
    return value


def _remote_login(args: argparse.Namespace, *, data_dir: str) -> dict:
    """The ``ssh_login`` for ``--remote-host``, resolved here because ``common`` reads nothing.

    A key-auth VM (e.g. Oracle Cloud) needs no SSH password; a password-auth host resolves it
    from --remote-password / -ref / -env. Exactly one path is required.
    """
    from dbabrain.lib.data_sources import resolve_ssh_key
    from dbabrain.sre.remote import require_ref_of_host, resolve_remote_ssh_password

    if not args.remote_user:
        raise DockerDbRequestError("--remote-host needs --remote-user.")
    if getattr(args, "stored_login_of_its_host", False):
        require_ref_of_host(args.remote_host, args.remote_password_ref, data_dir=data_dir,
                            by_key=bool(getattr(args, "remote_key", None)))
    key_file = password = ""
    if getattr(args, "remote_key", None):
        key_file = str(resolve_ssh_key(args.remote_key, data_dir))  # bare name -> data/ssh_keys/
    else:
        password = resolve_remote_ssh_password(
            password=_typed_remote_password(args) or args.remote_password, password_ref=args.remote_password_ref,
            key=args.key, key_base64=args.key_base64, data_dir=data_dir,
        )
    login = {"host": args.remote_host, "port": int(args.remote_port or 22),
             "username": args.remote_user, "password": password, "key_file": key_file}
    if key_file:
        from dbabrain.lib.data_sources import with_key_passphrase

        with_key_passphrase(login, data_dir=data_dir)
    return login


def _handle_create_db_docker(args: argparse.Namespace, logger, *, sre_config=None) -> int:
    """Resolve, ask ``common.cli create-db-docker`` to build it, register what it built.

    The building moved to ``common`` in 0.23.0 and reads nothing there; everything that is this
    node's own data stays here: the password (stored, then resolved), the SSH login, and the
    connection record in ``data/docker_db_connections.json``.
    """
    from dbabrain.transport import common_cli
    from dbabrain.lib.ssh_errors import SshError
    from dbabrain.lib.docker_db_registry import resolve_password_value
    from dbabrain.sre.remote import RemoteHostError

    log_function_call(logger, function_name="sre.create_db_docker")
    config_path = str(resolve_config_path("sre", args.config))
    data_dir = _resolve_data_dir(config_path, args.data_dir)

    # Defaults an operator should not have to know by heart: the engine's own port, and a
    # secret ref scoped to this instance so two lab databases never share one password.
    meta = ENGINE_META.get(args.engine)
    host_port = args.host_port or (meta.container_port if meta else None)
    password_env = args.password_env or f"{str(args.name or '').upper()}_PASSWORD"
    # A flag, else what this node states - resolved here because the command that builds the lab
    # reads no configuration. There is no third place: a folder nobody stated is refused by that
    # command, by name. The node's own folder is what finds a lab that already exists: --force
    # looks under the folder and the lab's name, not at its record.
    folders = lab_folders.load(data_dir)
    containers_dir = args.containers_dir or folders.containers_dir
    # No flag: the node's backup folder, for the engine that mounts one (SQL Server); nothing for
    # the others.
    node_backup_mount = (folders.backup_mount or None) if (meta and meta.mounts_backup) else None

    replicas_explicit = args.replicas is not None
    # Oracle ha-lab is Data Guard 1/1, so its implicit default is one standby.
    default_replicas = 1 if args.engine == "oracle" else 2
    spec = DockerDbSpec(
        name=args.name,
        engine=args.engine,
        version=args.version,
        mode=args.mode,
        replicas=args.replicas if replicas_explicit else default_replicas,
        host_port=host_port,
        password_env=password_env,
        # None = the engine's default. "-" is the Telegram skip sentinel and, like an explicit
        # empty string, means "no mount" rather than "use the default".
        backup_mount=(node_backup_mount if args.backup_mount is None
                      else ("" if str(args.backup_mount).strip() in ("", SKIP_SENTINEL)
                            else str(args.backup_mount).strip())),
        # "-" is the Telegram skip sentinel: it means "no opinion", which here is the derived
        # default — not "no subnet", because an unpinned network is the thing we are preventing.
        network_subnet=("" if str(getattr(args, "network_subnet", "") or "").strip() == SKIP_SENTINEL
                        else str(getattr(args, "network_subnet", "") or "").strip()),
        data_host_dir=str(getattr(args, "data_host_dir", "") or "").strip(),
        run_as=str(getattr(args, "run_as", "") or "").strip(),
        timezone=str(getattr(args, "timezone", "") or "").strip(),
        # Asked in a chat: whoever asks holds the superuser of this lab, and nothing else of the host.
        own_backup_folder=bool(getattr(args, "stored_login_of_its_host", False)),
    )
    try:
        # Validated here too, not only in `common`: a bad spec must fail before a password is
        # written into the store under its ref.
        spec.validate(replicas_explicit=replicas_explicit)
        password_text = _supplied_password_text(args)
        _refuse_the_nodes_own(args, spec, typed=password_text is not None, data_dir=data_dir, config_path=config_path)
        if password_text is not None:
            # Checked now, stored only once the lab exists: a build that failed - a wrong image
            # tag - used to leave its password in the store under a ref no lab uses (found by a
            # test of a release). The check stays up front so a conflicting ref still refuses
            # before anything is built.
            _assert_password_can_be_stored(args, spec, password_text, data_dir=data_dir)
            password = password_text
        else:
            # No value supplied: the ref is expected to be in the store already. Say so, because
            # the alternative failure - "ref not found" further on - reads like a store problem
            # rather than a missing argument.
            print(f"Secret ref {password_env}: no password given, reusing the stored value.")
            password, _source = resolve_password_value(
                spec.password_env, key=args.key, key_base64=args.key_base64,
                data_dir=data_dir, allow_missing=args.dry_run)

        request = {
            "name": spec.name, "engine": spec.engine, "version": spec.version, "mode": spec.mode,
            "host_port": spec.host_port, "password_ref": spec.password_env,
            "password": password or "", "network_subnet": spec.network_subnet,
            "containers_dir": containers_dir, "worker_host": _worker_host(args.worker_host),
            "health_timeout": int(args.health_timeout or 0),
            "force": bool(args.force), "dry_run": bool(args.dry_run),
        }
        if replicas_explicit:
            request["replicas"] = spec.replicas
        if spec.backup_mount is not None:
            request["backup_mount"] = spec.backup_mount
            request["own_backup_folder"] = spec.own_backup_folder
        if spec.data_host_dir:
            request["data_host_dir"] = spec.data_host_dir
        if spec.run_as:
            request["run_as"] = spec.run_as
        if spec.timezone:
            request["timezone"] = spec.timezone
        # --remote-host: every docker/file operation runs on that Ubuntu machine over SSH, from
        # `common`. The CLI and the registry write stay on this node — typically the master — so
        # no intermediate hop is involved.
        if getattr(args, "remote_host", ""):
            request["remote"] = _remote_login(args, data_dir=data_dir)
            request["install_docker"] = bool(getattr(args, "install_docker", False))
        # stderr streams: an Oracle first start takes many minutes, and the progress is what a
        # person (or the Telegram chat relaying this command) watches.
        result = common_cli.run("create-db-docker", request, stream_stderr=True)
        if password_text is not None and not args.dry_run:
            _store_password(args, spec, password_text, data_dir=data_dir, logger=logger)
    except (ValueError, DockerDbRequestError, RemoteHostError, SshError,
            common_cli.CommonCliError) as exc:
        log_function_error(logger, function_name="sre.create_db_docker", error_text=str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if result.get("docker"):
        docker = result["docker"]
        log_event(logger, level="logging",
                  message=f"sre.create_db_docker.ensure_docker|host={docker.get('host')} "
                          f"already_present={docker.get('already_present')} "
                          f"installed={docker.get('installed')}")
    # The connection must point at the machine the database runs on: `common` answers with the
    # remote host when there was one, --worker-host otherwise.
    worker_host = str(result.get("worker_host") or "")
    entry = docker_register.build_connection_entry(
        spec, host=worker_host or ("<worker-host-or-ip>" if args.dry_run else ""),
        compose_path=str(result.get("compose_path") or ""), worker_host=worker_host)
    if args.dry_run:
        print(result.get("plan_text") or "")
        print("\n# connection entry that would be registered "
              f"({'skipped: --no-register' if not args.register else 'data/' + docker_register.REGISTRY_FILENAME}):")
        print(json.dumps({docker_register.REGISTRY_ROOT_KEY: [entry]}, indent=2, ensure_ascii=False))
    elif args.register:
        registry = args.registry or str(docker_register.default_registry_path(data_dir))
        action = docker_register.register_connection(registry, entry)
        print(f"Connection {action} in {registry}.", flush=True)
    print("\n" + str(result.get("summary") or ""))
    log_event(logger, level="logging",
              message=f"sre.create_db_docker|name={args.name} engine={args.engine} mode={args.mode} "
                      f"dry_run={args.dry_run} status={result.get('status')}")
    return 0


def _handle_move_db_docker(args: argparse.Namespace, logger, *, sre_config=None) -> int:
    """``move-db-docker`` — relocate an existing lab instance, data included.

    The two hosts are named as dbabrain *targets*, not as host/user/password: both of them already
    run dbabrain containers, so both are already in ``db_instances.json`` with a credential the
    store resolves. They are resolved HERE into SSH logins, the engine is read from the connection
    registry, and ``common.cli move-db-docker`` does the move (:mod:`dbabrain.common.docker_db.mover`)
    reading nothing; the registry entry is repointed here afterwards.
    """
    from dbabrain.transport import common_cli
    from dbabrain.lib.secret_text import set_key_env
    from dbabrain.lib.docker_db_registry import registered_engine
    from dbabrain.sre.remote import RemoteHostError, resolve_ubuntu_login

    log_function_call(logger, function_name="sre.move_db_docker")
    config_path = str(resolve_config_path("sre", args.config))
    data_dir = _resolve_data_dir(config_path, args.data_dir)

    try:
        # Both hosts' OS credentials live encrypted in the store: the key has to be where the
        # resolver looks for it.
        set_key_env(args.key, args.key_base64)
        request = {
            "name": args.name,
            "engine": args.engine or registered_engine(args.name, data_dir=data_dir),
            "source": {"label": args.from_target,
                       **resolve_ubuntu_login(args.from_target, data_dir=data_dir)},
            "destination": {"label": args.to_target,
                            **resolve_ubuntu_login(args.to_target, data_dir=data_dir)},
            # The source's folder: a flag, else what this node states (the command refuses a
            # request that states none). An empty destination means the same folder there.
            "containers_dir": args.containers_dir or lab_folders.load(data_dir).containers_dir,
            "dest_containers_dir": args.dest_containers_dir,
            "stage_dir": args.stage_dir,
            "include_volumes": bool(args.include_volumes),
            "commit_container": bool(args.commit_container),
            "stop_source": bool(args.stop_source),
            "keep_stage": bool(args.keep_stage),
            "force": bool(args.force),
            "health_timeout": int(args.health_timeout or 0),
            "dry_run": bool(args.dry_run),
        }
        result = common_cli.run("move-db-docker", request, stream_stderr=True)
    except (ValueError, RemoteHostError, common_cli.CommonCliError) as exc:
        log_function_error(logger, function_name="sre.move_db_docker", error_text=str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(result.get("plan_text") or "")
    else:
        print("\n" + str(result.get("summary") or ""))
        if args.register:
            entry_id = docker_register.connection_id(args.name)
            registered = docker_register.relocate_connection(
                docker_register.default_registry_path(data_dir), entry_id,
                host=str(result.get("destination_host") or ""),
                worker_host=str(result.get("destination_host") or ""),
                compose_path=str(result.get("compose_path") or ""))
            print(f"Registry:     {registered} ({entry_id})")
    log_event(logger, level="logging",
              message=f"sre.move_db_docker|name={args.name} from={args.from_target} "
                      f"to={args.to_target} volumes={args.include_volumes} "
                      f"commit={args.commit_container} "
                      f"stop_source={args.stop_source} dry_run={args.dry_run}")
    return 0


#: What every optional field of the Telegram `spbot_create_db_docker` command carries when the
#: operator wants it skipped. It is a *value*, so it can arrive on a flag or inside the variable a
#: flag names — both have to be recognised.
SKIP_SENTINEL = "-"


def _supplied_password_text(args: argparse.Namespace) -> str | None:
    """The password the caller actually gave, or ``None`` meaning "reuse the stored ref".

    The sentinel used to be normalised on the *flags* only. But the Telegram command passes the
    value through an environment variable whose NAME is fixed (``--password-text-env
    DBABRAIN_NEW_DB_PASSWORD``), so a skipped password arrived as a variable containing ``-`` and the
    flag looked perfectly legitimate. Both of the command's first failures came from that one gap,
    and neither of them mentioned a password:

    * a new ref was stored holding the literal ``-``, which SQL Server then rejected for failing
      its password policy;
    * an existing ref reported ``already exists with a different value`` and aborted — the reuse
      path the operator was asking for could never be reached.

    So the decision is made once, here, on the resolved *value*. An explicitly named variable that
    is genuinely empty is still an error: that is a caller who meant to set a password and lost it,
    which must not be silently downgraded to "reuse whatever is stored".
    """
    direct = str(getattr(args, "password_text", None) or "").strip()
    if direct and direct != SKIP_SENTINEL:
        return direct

    env_name = str(getattr(args, "password_text_env", None) or "").strip()
    if not env_name or env_name == SKIP_SENTINEL:
        return None
    value = os.environ.get(env_name, "").strip()
    if value == SKIP_SENTINEL:
        return None
    if not value:
        raise DockerDbRequestError(
            f"--password-text-env {env_name} names an environment variable that is empty; "
            "pass the password there, or give --password-ref alone to reuse a stored ref."
        )
    return value


def _worker_host(value: str | None) -> str:
    """``--worker-host`` as given, or ``""`` for a ``{worker_host}`` nothing filled in.

    The bot fills that placeholder from the workers config.json declares; a node that declares
    none - a node on a PC - passed the literal `{worker_host}` through, and a local build would
    have recorded it as its host. Empty is what a local build with no worker host always
    recorded.
    """
    text = str(value or "").strip()
    return "" if text.startswith("{") and text.endswith("}") else text


def _refuse_the_nodes_own(args: argparse.Namespace, spec, *, typed: bool, data_dir, config_path: str) -> None:
    """What a lab is never built from or over: the node's keys and its runtime store - and, asked in a chat, a password
    that is another's. Before anything is stored, sent or taken down."""
    from dbabrain.lib import data_sources
    from dbabrain.lib.config import load_config
    from dbabrain.lib.secret_value import is_node_key

    if is_node_key(spec.password_env):
        raise DockerDbRequestError(f"{spec.password_env} is one of this node's own keys - it is never a database's password.")
    if args.force:
        # A lab of that name is taken down with its volumes. The node's own store may be one: made by this very command.
        store = load_config(config_path).store
        lab = docker_register.record_of(spec.name, data_dir=data_dir)
        if store.backend == "postgresql" and lab is not None and (
                str(lab.get("host") or "").strip().lower(), int(lab.get("port") or 0)) == (
                str(store.postgresql.host).strip().lower(), int(store.postgresql.port or 5432)):
            raise DockerDbRequestError(f"{spec.name} is the PostgreSQL that holds this node's own runtime store: it is not "
                                       "recreated. Move the store first (`dbabrain db use-store`).")
    if not getattr(args, "stored_login_of_its_host", False):
        return
    held = data_sources.load_secret_text(data_dir, key=docker_register._store_key(args.key, args.key_base64)) or {}
    docker_register.refuse_what_is_not_the_labs(
        spec.name, spec.password_env, host=getattr(args, "remote_host", "") or _worker_host(args.worker_host),
        data_dir=data_dir, held=spec.password_env in held, typed=typed, recreate=bool(args.force))
    if spec.mounted_backup_folder and not args.force:
        stated = lab_folders.stated_by_a_backup_or_restore(spec.mounted_backup_folder, data_dir)
        if stated:
            raise DockerDbRequestError(f"{spec.mounted_backup_folder} would be the backup folder of {spec.name}, and a backup "
                                       f"or a restore of this node uses {stated}. Choose another name.")


def _assert_password_can_be_stored(args: argparse.Namespace, spec, value: str, *, data_dir) -> None:
    """Refuse up front what :func:`_store_password` would refuse after the build: a different
    value already under this ref without ``--overwrite-secret``, or no passphrase to store with."""
    docker_register.assert_password_can_be_stored(
        spec.password_env, value, data_dir=data_dir, key=args.key, key_base64=args.key_base64,
        overwrite=bool(args.overwrite_secret))


def _store_password(args: argparse.Namespace, spec, value: str, *, data_dir, logger) -> None:
    """Persist ``value`` into the encrypted secret store under ``spec.password_env``, then put it
    in this process's environment so the provisioner resolves it like any other secret (env first,
    then the store).

    Resolving *which* value was supplied belongs to :func:`_supplied_password_text`; by the time
    this runs the caller has already decided that a password was given.
    """
    written = docker_register.store_password(
        spec.password_env, value, data_dir=data_dir, key=args.key, key_base64=args.key_base64,
        overwrite=bool(args.overwrite_secret))
    log_event(logger, level="logging",
              message=f"sre.create_db_docker.secret|ref={spec.password_env} "
                      f"stored={'yes' if written else 'already-current'}")
    print(f"Secret ref {spec.password_env}: "
          f"{'stored in the encrypted secret store' if written else 'already had this value'}.")


def _handle_register_db_connection(args: argparse.Namespace, logger, *, sre_config=None) -> int:
    log_function_call(logger, function_name="sre.register_db_connection")
    config_path = str(resolve_config_path("sre", args.config))
    data_dir = _resolve_data_dir(config_path, args.data_dir)
    meta = ENGINE_META[args.engine]
    docker: dict = {"instance_name": args.name, "mode": args.mode}
    if args.version:
        docker["version"] = args.version
    if args.compose_path:
        docker["compose_path"] = args.compose_path
    entry = {
        "id": docker_register.connection_id(args.name),
        "db_type": args.engine,
        "host": args.host,
        "port": args.port,
        "database_name": args.database or meta.database,
        "username": args.username or meta.username,
        "password_ref": args.password_env,
        "docker": docker,
        "created_by": docker_register.CREATED_BY,
    }
    registry = args.registry or str(docker_register.default_registry_path(data_dir))
    if args.dry_run:
        import json
        print(f"# would register into {registry}:")
        print(json.dumps({docker_register.REGISTRY_ROOT_KEY: [entry]}, indent=2, ensure_ascii=False))
        return 0
    action = docker_register.register_connection(registry, entry)
    print(f"Connection {action} in {registry}.")
    log_event(logger, level="logging",
              message=f"sre.register_db_connection|name={args.name} action={action}")
    return 0


def _key_door(data_dir: Path | None = None) -> int | None:
    """1.0.0: the SRE commands need a dbabrain key - since 2.3 the node's registration certificate
    (``db.node_certificate``). None to go on, else the exit code."""
    from dbabrain.db import node_certificate
    from dbabrain.lib import dbabrain_key

    return dbabrain_key.said_at_the_door(node_certificate.gate_here("sre", data_dir=data_dir), app="sre")


def _run_cmd_adhoc(args: argparse.Namespace) -> int:
    """``run-cmd-adhoc``, routed before the app's own start: the key and this node's data/, a log
    line if the configuration allows one, and stdout left alone - the command's output is the
    answer, and teeing it into the runtime log would keep whatever the command printed."""
    from dbabrain.lib.secret_text import set_key_env

    try:
        set_key_env(args.key, args.key_base64)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    logger = None
    data_dir = Path(args.data_dir) if args.data_dir else TOOL_ROOT / "data"
    refused = _key_door(data_dir)
    if refused is not None:
        return refused
    try:
        config_path = str(resolve_config_path("sre", args.config))
        if not args.data_dir:
            data_dir = Path(_resolve_data_dir(config_path, None))
        config = load_config(config_path)
        logger = setup_app_logger(config, app_name="dbabrain_sre",
                                  log_scope=os.getenv(LOG_SCOPE_ENV_VAR) or "sre")
    except Exception as exc:  # noqa: BLE001 - the run does not depend on its log line.
        print(f"WARNING: no log for this run: {exc}", file=sys.stderr)
    if args.command == "run-filled":
        def note(level: str, message: str) -> None:
            if logger is not None:
                log_event(logger, level=level, message=message)

        return run_filled.main(args.filled_command, args.request, data_dir=data_dir.resolve(),
                               dry_run=bool(args.dry_run), note=note)
    return adhoc_cmd.main(args.request, data_dir=data_dir.resolve(), dry_run=bool(args.dry_run),
                          logger=logger, log=log_event)


def _emit_results(results, *, dry_run: bool) -> int:
    failed = 0
    for index, result in enumerate(results, start=1):
        if dry_run:
            print(f"# check {index}")
            print(_dry_run_text(result))
            continue
        if result.stdout:
            print(result.stdout, end="")
        if result.stderr:
            print(result.stderr, end="", file=sys.stderr)
        if result.returncode != 0:
            failed += 1
    return failed


def _emit_single(result, *, dry_run: bool, logger, label: str) -> int:
    if dry_run:
        print(_dry_run_text(result))
        return 0
    if result.stdout:
        print(result.stdout, end="")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    rc = int(result.returncode)
    level = "logging" if rc == 0 else "error"
    log_event(logger, level=level, message=f"{label} exit={rc}")
    return rc


def _strip_sep(args: list[str]) -> list[str]:
    return args[1:] if args[:1] == ["--"] else args


def _dry_run_text(result) -> str:
    """What a dry run would have done: the ``run-cmd`` request, or a local command line.

    The request is printed rather than an ``ssh`` line because no ``ssh`` runs any more - showing
    one would describe a command this app does not execute.
    """
    if isinstance(result, dict):
        return _redact_command("common.cli run-cmd " + json.dumps(result, ensure_ascii=False))
    return _redact_command(subprocess.list2cmdline(result))


def _redact_command(command: str) -> str:
    # The PowerShell payload is base64 of the *resolved* credentials - encoded, not hidden.
    command = re.sub(r"(-DbSrePayloadJsonBase64\s+)(\S+)", r"\1***", command)
    return re.sub(r"(--password=)(\"[^\"]*\"|'[^']*'|\S+)", r"\1***", command)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
