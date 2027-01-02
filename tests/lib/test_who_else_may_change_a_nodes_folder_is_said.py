"""Whoever may write a node's folder runs commands as the daemon's account, and ``init`` and the daemon say who that is.

2.10.0.16: a folder made under ``C:\\`` lets every account that can sign in write into it, by Windows' own default, and on Linux a
folder may belong to somebody else than the account the daemon runs as. Neither was looked at.
"""

from __future__ import annotations

import os
import stat

import pytest

from dbabrain.lib import folder_rights as rights

#: What Windows gives a folder made under C:\\ (read 2026-12-28), and one closed to all but its owner, SYSTEM and Administrators.
UNDER_C = ("D:AI(A;OICIID;FA;;;BA)(A;OICIID;FA;;;SY)(A;OICIID;0x1200a9;;;BU)(A;ID;0x1301bf;;;AU)(A;OICIIOID;SDGXGWGR;;;AU)")
CLOSED = "D:PAI(A;OICI;FA;;;S-1-5-21-1-2-3-1001)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"


@pytest.mark.parametrize("sddl, write, read", [
    (UNDER_C, ["every account that can sign in"], ["the group Users", "every account that can sign in"]),
    (CLOSED, [], []),
    ("D:(A;OICI;0x1200a9;;;WD)", [], ["Everyone"]),
    ("D:(A;OICI;FA;;;S-1-5-21-1-2-3-513)", ["every account of the domain"], ["every account of the domain"]),
    ("D:(A;OICI;FRFW;;;S-1-5-32-545)", ["the group Users"], ["the group Users"]),
    ("D:(D;OICI;FA;;;AU)(A;OICI;FA;;;AU)", [], []),
    ("D:(A;OICIIO;GA;;;WD)", [], []),
    ("D:NO_ACCESS_CONTROL", ["everybody (it has no list of rights)"], ["everybody (it has no list of rights)"]),
], ids=["made under C:", "closed", "read alone", "the domain", "two rights in letters", "denied first", "for children to come", "no list"])
def test_a_windows_folder_says_who_may_write_and_who_may_read(sddl, write, read):
    assert rights.of_sddl(sddl) == write
    assert rights.of_sddl(sddl, reading=True) == read


@pytest.mark.parametrize("mode, owner, group, me, said", [
    (0o755, 1000, 1000, 1000, []), (0o777, 1000, 1000, 1000, ["every account of this host"]),
    (0o775, 1000, 1000, 1000, []), (0o775, 1000, 7777, 1000, ["the group 7777"]), (0o775, 0, 0, 1000, []),
    (0o755, 4321, 4321, 0, ["its owner, 4321"]), (0o755, 0, 0, 1000, []),
], ids=["its own", "everybody", "a group of its own", "another group", "root's", "root runs what another owns", "root owns it"])
def test_a_linux_folder_says_who_may_write(mode, owner, group, me, said):
    assert rights.of_mode(stat.S_IFDIR | mode, owner, group, me=me) == said


def _root(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "secrets").mkdir()
    for name in ("config.json", "data/app_commands.json"):
        (tmp_path / name).write_text("{}", "utf-8")
    (tmp_path / "secrets" / "secret_text.json").write_text('{"_notes": ["fill it"], "REF": ""}', "utf-8")
    return tmp_path


def test_the_sentence_names_who_what_and_the_command_that_ends_it(tmp_path, monkeypatch):
    root = _root(tmp_path)
    monkeypatch.setattr(rights, "_who", lambda path, reading=False: ["Everyone"] if path.name in ("data", "secret_text.json") else [])
    [said] = rights.findings(root)
    assert said.startswith("Everyone may change data, and so have the daemon run any command") and ("icacls" if os.name == "nt" else "chmod -R go-w") in said

    (root / "secrets" / "secret_text.json").write_text('{"REF": "a-password"}', "utf-8")
    assert "Everyone may read secrets/secret_text.json, which holds passwords in clear" in rights.findings(root)


def test_what_could_not_be_read_is_not_called_safe(tmp_path, monkeypatch):
    def refused(_path, reading=False):
        raise PermissionError(5, "Access is denied")
    monkeypatch.setattr(rights, "_who", refused)
    assert all("was not read" in said for said in rights.findings(_root(tmp_path))) and rights.findings(tmp_path)


def test_a_real_folder_of_this_machine_is_read(tmp_path):
    root = _root(tmp_path)
    if os.name != "nt":
        (root / "data").chmod(0o777)
        assert any("every account of this host may change data" in said for said in rights.findings(root))
        (root / "data").chmod(0o755)
    assert not any("was not read" in said for said in rights.findings(root))


def test_init_says_it_and_carries_it_in_its_answer(tmp_path, monkeypatch):
    from dbabrain.common import cli_tool_root

    monkeypatch.setattr(cli_tool_root.folder_rights, "findings", lambda _root: ["Everyone may change data"])
    _message, data, lines = cli_tool_root._init({"root": str(tmp_path / "new")}, "")
    assert data["others_may_change"] == ["Everyone may change data"] and "  WARNING  Everyone may change data" in lines
