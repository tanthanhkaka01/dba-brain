"""The PostgreSQL lab's own statements call the server's functions and operators, never one somebody made in ``public``.

A login's path ends in ``public``, and PostgreSQL takes the function or operator whose types fit a call most closely, whichever
schema of the path holds it. The playbook signs in as ``postgres`` and is run again on a cluster people already work in, so what
one of them made there would run as the superuser. Every other ``psql`` of dbabrain is told to look in the catalog alone
(``lib.pg_names``); the guard that holds them to it reads no playbook, and this one asked by the login's own path.

The path is handed to ``env`` after ``sudo``: a task's ``environment:`` is set before it, and ``sudo`` drops it.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
import yaml

import dbabrain.sre
from dbabrain.lib import pg_names

AUTOMATION = Path(dbabrain.sre.__file__).parent / "automation"
PLAYBOOK = AUTOMATION / "ansible" / "playbooks" / "postgresql-ha.yml"
_PSQL = re.compile(r"(?<![\w/.-])psql(?=\s+-)")


def _asked_through_psql() -> list[tuple[str, str]]:
    """``(task, command line)`` of every step of the playbook that starts ``psql``."""
    found = []
    for play in yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8")):
        for task in play["tasks"]:
            for module in ("ansible.builtin.shell", "ansible.builtin.command"):
                said = task.get(module) or {}
                command = said if isinstance(said, str) else str(said.get("cmd", ""))
                if _PSQL.search(command):
                    found.append((task["name"], command))
    return found


def test_the_steps_this_file_is_about_are_found():
    assert len(_asked_through_psql()) == 4


@pytest.mark.parametrize("name, command", _asked_through_psql(), ids=[name for name, _command in _asked_through_psql()])
def test_every_statement_of_the_playbook_looks_in_the_catalog_alone(name, command):
    words = shlex.split(command)
    start = words.index("psql")
    assert words[:start + 1] == ["sudo", "-u", "postgres", *shlex.split(pg_names.PSQL)], f"{name}: {command}"


def test_no_other_file_of_the_lab_asks_by_the_logins_path():
    """The guard of the rest of the package leaves this folder out, so a new playbook or script is held here."""
    bare = []
    for path in sorted(AUTOMATION.rglob("*")):
        if path.suffix not in (".yml", ".yaml", ".sh", ".ps1", ".j2"):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
            code = line.strip()
            if not code.startswith("#") and len(_PSQL.findall(code)) != code.count(f"{pg_names.PSQL} -"):
                bare.append(f"{path.relative_to(AUTOMATION).as_posix()}:{number}: {code[:110]}")
    assert bare == []
