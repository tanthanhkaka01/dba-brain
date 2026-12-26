"""The two lab tools that remove data remove what the inventory names, and stop when it names it wrongly.

``postgresql-ha.yml`` empties a replica's data directory before it is seeded. The primary was the first host of the list, and the
``postgresql_role`` written beside each host was read by nobody: a node added above the others, or a promoted replica moved to the
top, made the node that held the data a replica, and it was emptied without a question.

``01-clone-vms.ps1 -Force`` removes a VM's folder, which is its name under the group's folder. A name left blank is the group's
folder itself, with every VM in it; ``..`` is the root with the templates.

The playbook is read as Ansible reads it and its conditions are evaluated here; the PowerShell function is run, on folders of
the test's own.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import dbabrain.sre

SRE = Path(dbabrain.sre.__file__).parent
PLAYBOOK = SRE / "automation" / "ansible" / "playbooks" / "postgresql-ha.yml"
COMMON = SRE / "automation" / "powershell" / "vmware-common.ps1"
POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")

_PLAYS = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))
_SEED = [task["name"] for task in _PLAYS[1]["tasks"]]
EMPTIES = "Remove existing replica data directory contents"
ASKS, REFUSES = "Ask a node that is to be emptied what it holds of its own", "Refuse to empty a node that holds data of its own"


def _task(name: str) -> dict:
    [task] = [task for play in _PLAYS for task in [*play.get("pre_tasks", []), *play["tasks"]] if task["name"] == name]
    return task


# ------------------------------------------------------------------------------------------- which node is the primary
def test_the_primary_is_the_host_whose_inventory_says_so_in_both_plays():
    for play in _PLAYS:
        chosen = play["vars"]["postgresql_primaries"]
        assert "selectattr('postgresql_role', 'equalto', 'primary')" in chosen
        assert play["vars"]["postgresql_primary_inventory_host"] == "{{ postgresql_primaries | first }}"
    assert "[0]" not in PLAYBOOK.read_text(encoding="utf-8"), "no host is chosen by its place in the list"


def test_an_inventory_with_no_primary_or_two_stops_the_run_before_a_node_is_changed():
    before = [task["name"] for task in _PLAYS[0]["pre_tasks"]]
    assert "One host is the primary" in before
    assert _task("One host is the primary")["ansible.builtin.assert"]["that"] == "postgresql_primaries | length == 1"


def test_the_shipped_inventory_names_one_primary():
    hosts = yaml.safe_load((SRE / "inventory" / "postgresql" / "hosts.yml").read_text(encoding="utf-8"))
    roles = [host["postgresql_role"] for host in hosts["all"]["children"]["postgresql"]["hosts"].values()]
    assert roles.count("primary") == 1


# ------------------------------------------------------------------------------------------- what is emptied
def test_a_node_is_asked_what_it_holds_and_refused_before_it_is_stopped_or_emptied():
    order = [_SEED.index(name) for name in (ASKS, REFUSES, "Stop postgresql on replica before reseed", EMPTIES)]
    assert order == sorted(order)
    assert _task(REFUSES)["ansible.builtin.assert"]["that"] == "postgresql_held.stdout | trim | length == 0"


@pytest.mark.parametrize(("primary", "force", "marked"), [
    (primary, force, marked) for primary in (True, False) for force in (True, False) for marked in (True, False)])
def test_no_node_is_emptied_that_was_not_asked_unless_the_operator_forced_it(primary, force, marked):
    def runs(name: str) -> bool:
        said = {"postgresql_is_primary": primary, "postgresql_force_reseed": force, "marked": marked}
        return all(eval(line.replace("postgresql_replica_marker.stat.exists", "marked"), {}, said)  # noqa: S307
                   for line in _task(name)["when"])

    assert runs(ASKS) == runs(REFUSES)
    assert runs(EMPTIES) == (runs(ASKS) or (force and not primary))


def test_a_standby_answers_nothing_and_a_fresh_server_holds_nothing_that_is_asked_for():
    """What a new server has: the templates, ``postgres``, the roles named ``pg_``, the catalogs."""
    asked = " ".join(_task(ASKS)["ansible.builtin.shell"]["stdin"].split())
    assert "WHERE NOT pg_is_in_recovery()" in asked
    for theirs in ("NOT datistemplate AND datname <> 'postgres'", "rolname <> 'postgres' AND left(rolname, 3) <> 'pg_'",
                   "n.nspname <> 'information_schema' AND left(n.nspname, 3) <> 'pg_'"):
        assert theirs in asked


# ------------------------------------------------------------------------------------------- a VM's folder
def _function(name: str) -> str:
    found = re.search(rf"^function {name} \{{.*?^\}}", COMMON.read_text(encoding="utf-8-sig"), re.MULTILINE | re.DOTALL)
    assert found, name
    return found[0]


def _clone(tmp_path: Path, *names: str) -> tuple[str, set[str]]:
    """``Clone-VmInventory -Force`` on a group of two VMs, vmrun a stand-in: what it said, and the files left."""
    root = tmp_path / "vm_root"
    for place in ("templates/base", "group/db-1", "group/db-2"):
        (root / place).mkdir(parents=True)
        (root / place / "disk.vmdk").write_text("a disk", encoding="utf-8")
    inventory = [{"Name": name, "RootPath": str(root / "group"), "VmxPath": str(root / "group" / "x.vmx")} for name in names]
    script = tmp_path / "clone.ps1"
    script.write_text("\n".join([
        "$ErrorActionPreference = 'Stop'", "$Vmrun = 'Stand-In'", "$TemplateVmx = 't.vmx'", "$TemplateSnapshotName = 's'",
        "function Stand-In { $global:LASTEXITCODE = 1; 'not cloned here' }",
        _function("Assert-VmFolderName"), _function("Clone-VmInventory"),
        f"$Inventory = @(ConvertFrom-Json '{json.dumps(inventory)}' | ForEach-Object {{ $_ }})",
        "try { Clone-VmInventory -Inventory $Inventory -Force } catch { Write-Host $_.Exception.Message }",
    ]), encoding="utf-8-sig")
    ran = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                         capture_output=True, text=True, timeout=120)
    return ran.stdout + ran.stderr, {path.relative_to(root).as_posix() for path in root.rglob("*.vmdk")}


ALL = {"templates/base/disk.vmdk", "group/db-1/disk.vmdk", "group/db-2/disk.vmdk"}


@pytest.mark.skipif(not POWERSHELL, reason="needs PowerShell, the shell the script is written for")
@pytest.mark.parametrize("wrong", ["", " ", ".", "..", "../templates", "db-1\\..", "*"])
def test_a_name_that_is_no_vm_folder_stops_the_clone_with_every_folder_there(tmp_path, wrong):
    said, left = _clone(tmp_path, "db-1", wrong)
    assert "Nothing was removed or cloned" in said and left == ALL


@pytest.mark.skipif(not POWERSHELL, reason="needs PowerShell, the shell the script is written for")
def test_a_vm_named_plainly_has_its_own_folder_removed_and_no_other(tmp_path):
    said, left = _clone(tmp_path, "db-1")
    assert "Removing existing directory" in said and left == ALL - {"group/db-1/disk.vmdk"}
