"""On Windows an administrator is not only who stands in Administrators.

2.10.0.51: the metric read two groups there. It did not see a member of Backup Operators, who reads and writes any file of the host,
nor a key in the one file that opens every account of Administrators to OpenSSH - which no account's own settings show.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "os" / "windows" / "017_security_host_admins.ps1"
TEXT = SCRIPT.read_text(encoding="utf-8")
BLOB = base64.b64encode(b"\x00\x00\x00\x0bssh-ed25519" + b"\x07" * 36).decode("ascii")
PRINT = "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(BLOB)).digest()).decode("ascii").rstrip("=")

on_windows = pytest.mark.skipif(os.name != "nt", reason="reads a Windows host")


def _read(tmp_path, config=None, administrators=None):
    if config is not None:
        (tmp_path / "ssh").mkdir()
        (tmp_path / "ssh" / "sshd_config").write_text(config, "ascii")
        if administrators is not None:
            (tmp_path / "ssh" / "administrators_authorized_keys").write_text(administrators, "ascii")
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT)], capture_output=True, text=True,
                          timeout=120, env={**os.environ, "ProgramData": str(tmp_path)})
    assert done.returncode == 0, done.stderr
    return {row["metric_item"]: row for row in json.loads(done.stdout)}


@on_windows
def test_a_key_of_the_administrators_file_opens_every_one_of_them_and_is_named_by_its_print(tmp_path):
    rows = _read(tmp_path, "# PasswordAuthentication yes\nPasswordAuthentication no\nMatch Group administrators\n"
                           "       AuthorizedKeysFile __PROGRAMDATA__/ssh/administrators_authorized_keys\n",
                 f'# a note\n\nssh-ed25519 {BLOB} somebody@pc\nfrom="192.0.2.0/24" ssh-ed25519 {BLOB[:-4]}AAAA limited one\n')
    row = rows[f"key:administrators:{PRINT}"]
    assert row["metric_value"] == "ssh-ed25519" and "opens=every account of the group Administrators" in row["message"] and "comment=somebody@pc" in row["message"]
    [limited] = [one for item, one in rows.items() if item.startswith("key:administrators:") and one is not row]
    assert limited["metric_value"] == "ssh-ed25519, limited" and 'limits=from="192.0.2.0/24"' in limited["message"]
    assert not any(BLOB in json.dumps(one) for one in rows.values()), "never the key itself"
    assert rows["sshd:PasswordAuthentication"]["metric_value"] == "no"


@on_windows
def test_a_server_whose_config_says_nothing_lets_passwords_in_and_the_row_says_it_is_the_default(tmp_path):
    row = _read(tmp_path, "Port 22\nMatch User x\nPasswordAuthentication no\n")["sshd:PasswordAuthentication"]
    assert row["metric_value"] == "yes" and "the default" in row["message"], "what a Match says is not said of everybody"


@on_windows
def test_the_read_names_its_sections_so_that_a_new_one_is_no_news(tmp_path):
    rows = _read(tmp_path)
    assert rows["sections"]["metric_value"] == "group|check|rdp|leads_to_admin|sshd|key|account" and rows["sections"]["metric_unit"] == "summary"
    assert {item.split(":")[0] for item, row in rows.items() if row["metric_unit"] not in ("summary", "unreadable")} <= set(rows["sections"]["metric_value"].split("|"))


@on_windows
def test_every_account_of_the_host_is_a_row_switched_on_or_not_with_its_age_and_never_its_password(tmp_path):
    """One that was switched on was named nowhere, and one switched off stood among the administrators like the others."""
    accounts = {item: row for item, row in _read(tmp_path).items() if item.startswith("account:")}
    assert accounts, "every Windows that is no domain controller has accounts of its own"
    for row in accounts.values():
        said = dict(part.split("=", 1) for part in row["message"].split(", "))
        assert row["metric_value"] == {"yes": "enabled", "no": "disabled"}[said["switched_on"]], "what changes every day is no part of the value"
        assert set(said) == {"account", "switched_on", "administrator", "password_days", "password_ends", "last_sign_in", "built_in_administrator"}
        assert said["administrator"] in ("yes", "no", "not known") and (said["password_days"].isdecimal() or said["password_days"] == "not read")
    assert sum("built_in_administrator=yes" in row["message"] for row in accounts.values()) == 1


def test_the_groups_that_lead_there_are_known_by_their_number_not_their_name():
    """A localized Windows calls Backup Operators something else."""
    groups = dict(re.findall(r"@\{ Sid = '(S-1-5-32-\d+)'; Label = '([^']+)'; Right = ", TEXT))
    assert groups == {"S-1-5-32-551": "Backup Operators", "S-1-5-32-578": "Hyper-V Administrators", "S-1-5-32-547": "Power Users",
                      "S-1-5-32-549": "Server Operators", "S-1-5-32-550": "Print Operators", "S-1-5-32-548": "Account Operators"}


def test_a_group_that_leads_there_is_bound_once_and_never_by_the_hosts_name():
    """A server in a workgroup looked its own name up at every bind, seconds each: seven groups bound twice were more than the
    minute the read has, and from the upgrade on nobody knew who its administrators were."""
    part = TEXT[TEXT.index("# --- the groups that lead there"):TEXT.index("# --- OpenSSH")]
    code = "\n".join(line for line in part.splitlines() if not line.strip().startswith("#"))
    assert re.findall(r"WinNT://[^\s)]*", code.replace("Substring('WinNT://'", "")) == ['WinNT://./"'] and "Exists(" not in code
    assert "2220) { continue }" in code, "a group that is not there has nobody in it, and is no read that failed"


def test_the_first_read_after_the_upgrade_raises_nothing(monkeypatch):
    """Thirty hosts would each have told of new administrators: the read before did not look at these groups."""
    import importlib.util

    path = SCRIPT.parents[2] / "store" / "inventory_change.py"
    spec = importlib.util.spec_from_file_location("inventory_change", path)
    change = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(change)

    def read(at, items):
        return {"collected_at": at, "items": {item: {"result_id": n, "metric_code": "SECURITY_HOST_ADMINS", "metric_value": value, "metric_unit": unit}
                                              for n, (item, value, unit) in enumerate(items, start=1)}}
    before = [("group:Administrators:A", "User", "account"), ("rdp:enabled", "no", "setting"), ("check:domain_admins_in_administrators", "no", "setting")]
    after = [*before, ("sections", "group|check|rdp|leads_to_admin|sshd|key", "summary"), ("leads_to_admin:Backup Operators:B", "User", "account"),
             ("key:administrators:SHA256:x", "ssh-ed25519", "key"), ("group:Administrators:C", "User", "account")]
    rows = change.evaluate({"state": "ok", "metric_code": "SECURITY_HOST_ADMINS", "as_of": "2026-12-28T10:00:10Z",
                            "reads": [read("2026-12-28T10:00:00Z", after), read("2026-12-28T09:00:00Z", before)]},
                           {"CHANGE_ADDED_STATUS": "ERROR", "CHANGE_REMOVED_STATUS": "WARNING", "CHANGE_CHANGED_STATUS": "ERROR", "FRESH_READ_SECONDS": "600"})
    assert [row["metric_item"] for row in rows if row["metric_unit"] == "change"] == ["change:added:group:Administrators:C"]
