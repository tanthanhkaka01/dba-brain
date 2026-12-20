"""The bastion bootstrap takes its nodes from configuration, never from its own lines (2.4.0.4).

The operator, 2026-12-18, a permanent rule: *never hard code any server*. ``bootstrap-bastion-ansible.sh`` carried
each lab group's node names and addresses in its ``case`` - a second copy of the group's ``hosts.yml``, and one that
had drifted: it named the SQL Server nodes ``mssql-0N`` where the inventory names ``sql-0N``. Now
``DB_SRE_TARGET_NODES`` (injected by ``sre.cli run-bastion-script`` from the SRE config) wins, and without it the
nodes are read from the group's inventory file through ``ansible-inventory`` and ``jq``.

What is pinned here, without a bastion: no address in the script, and every inventory it points at exists and gives
each host of its group an ``ansible_host``. The reader itself was run against these files in a container on the test
machine (2026-12-18).
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

SRE = Path(__file__).resolve().parents[2] / "dbabrain" / "sre"
SCRIPT = SRE / "automation" / "bash" / "bootstrap-bastion-ansible.sh"
IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


def _groups() -> dict[str, tuple[str, str]]:
    """``{case label: (inventory_path, ansible_host_group)}`` as the script's ``case`` states them."""
    text = SCRIPT.read_text(encoding="utf-8")
    found = re.findall(r'\n  (\w+)\)\n(?:    [^\n]*\n)*?    inventory_path="([^"]+)"\n    ansible_host_group="([^"]+)"',
                       text)
    return {label: (path, group) for label, path, group in found}


def test_the_script_states_no_address():
    assert IPV4.findall(SCRIPT.read_text(encoding="utf-8")) == []


def test_every_group_s_inventory_gives_each_of_its_hosts_an_address():
    groups = _groups()
    assert set(groups) == {"mysql", "postgresql", "sqlserver", "oracle_rac", "oracle_dg", "monitoring"}
    for label, (path, group) in groups.items():
        inventory = yaml.safe_load((SRE / path).read_text(encoding="utf-8"))
        hosts = inventory["all"]["children"][group]["hosts"]
        assert hosts, label
        assert all(IPV4.fullmatch(str((vars_ or {}).get("ansible_host") or "")) for vars_ in hosts.values()), label


def test_injected_nodes_win_and_the_inventory_is_read_only_without_them():
    text = SCRIPT.read_text(encoding="utf-8")
    injected = text.index('IFS=\' \' read -ra target_nodes <<< "$DB_SRE_TARGET_NODES"')
    read = text.index('ansible-inventory -i "$inventory_path" --list')
    assert injected < read and 'if [ ${#target_nodes[@]} -eq 0 ]; then' in text[injected:read]
