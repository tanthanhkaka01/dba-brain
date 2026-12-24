"""The passwords of the MySQL, PostgreSQL and SQL Server labs reach their engine as the text they are.

Three playbooks wrote a password between two SQL quotes as it was. One with a quote in it ended there and the rest was run as
SQL by the engine's own administrator; a backslash in MySQL, a ``$$`` in a PostgreSQL ``DO`` block, a ``$(name)`` in sqlcmd and
a colon in ``.pgpass`` each changed it or broke the step. And the SQL stood in the shell command, so the node's process list
showed the password for as long as the step ran.

The playbooks are read as Ansible reads them and rendered with the one filter they use; what the engine then takes out of its
quotes is worked out by that engine's own rule.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

import dbabrain.sre

PLAYBOOKS = Path(dbabrain.sre.__file__).parent / "automation" / "ansible" / "playbooks"
PASSWORD = "Aa1'ss \"w\" \\ $HOME $(id) $$ :x; -- \\'"
_EXPRESSION = re.compile(r"\{\{\s*(\w+)((?:\s*\|\s*replace\([^{}]*?\))*)\s*\}\}")
_REPLACE = re.compile(r"\|\s*replace\(([^,]+),\s*([^()]+)\)")

#: (playbook, task, the password's variable, how many times it stands there)
SQL_TASKS = [
    ("mysql-cluster", "Create cluster admin user on every MySQL node", "mysql_cluster_admin_password", 2),
    ("postgresql-ha", "Set postgres superuser password", "postgresql_admin_password", 1),
    ("postgresql-ha", "Ensure replication user exists on primary", "postgresql_replication_password", 1),
    ("sqlserver-ag", "Create master key and certificate on primary", "mssql_dbm_cert_password", 2),
    ("sqlserver-ag", "Create master key and import certificate on secondaries", "mssql_dbm_cert_password", 2),
]


def _tasks(playbook: str) -> list[dict]:
    plays = yaml.safe_load((PLAYBOOKS / f"{playbook}.yml").read_text(encoding="utf-8"))
    return [task for play in plays for task in play["tasks"]]


def _texts(part) -> list[str]:
    if isinstance(part, dict):
        return [text for value in part.values() for text in _texts(value)]
    if isinstance(part, list):
        return [text for value in part for text in _texts(value)]
    return [part] if isinstance(part, str) else []


def _rendered(text: str) -> str:
    """The template with every variable a word and every password PASSWORD, through its ``replace`` filters."""
    def value(found: re.Match) -> str:
        name, filters = found.groups()
        said = PASSWORD if name.endswith("_password") else name
        for old, new in _REPLACE.findall(filters):
            said = said.replace(argument(old), argument(new))
        return said

    def argument(expression: str) -> str:
        parts = [part.strip() for part in expression.split("~")]
        # Ansible doubles a backslash that stands in a text inside {{ }}: one there never means one.
        assert all(part == "backslash" or re.fullmatch(r'"[^"\\]*"', part) for part in parts), expression
        return "".join("\\" if part == "backslash" else part[1:-1] for part in parts)

    out = _EXPRESSION.sub(value, text)
    assert "{{" not in out, f"a filter this test does not read: {out}"
    return out


def _literal(sql: str, start: int, *, backslash: bool) -> tuple[str, str]:
    """The text literal that opens at ``start``, and what follows its closing quote."""
    assert sql[start] == "'"
    said, at = "", start + 1
    while True:
        if backslash and sql[at] == "\\":
            said, at = said + sql[at + 1], at + 2
        elif sql[at] == "'" and sql[at + 1:at + 2] == "'":
            said, at = said + "'", at + 2
        elif sql[at] == "'":
            return said, sql[at + 1:]
        else:
            said, at = said + sql[at], at + 1


@pytest.mark.parametrize("playbook, name, variable, times", SQL_TASKS, ids=[f"{t[0]}: {t[1]}" for t in SQL_TASKS])
def test_the_engine_reads_the_password_and_nothing_after_it(playbook, name, variable, times):
    [task] = [task for task in _tasks(playbook) if task["name"] == name]
    module = task["ansible.builtin.shell"]
    sql = _rendered(module["stdin"])

    opened = [found.end() - 1 for found in re.finditer(r"(?:IDENTIFIED BY|PASSWORD(?: =)?) '", sql)]
    assert len(opened) == times == len(re.findall(rf"\b{variable}\b", module["stdin"]))
    for start in opened:
        said, after = _literal(sql, start, backslash=playbook == "mysql-cluster")
        assert said == PASSWORD
        assert re.match(r"\)?;\n", after), f"the statement goes on after its password: {after[:40]!r}"


@pytest.mark.parametrize("playbook", ["mysql-cluster", "postgresql-ha", "sqlserver-ag"])
def test_no_password_stands_in_the_text_of_a_sql_command_nor_in_what_is_shown(playbook):
    named = {name for book, name, _variable, _times in SQL_TASKS if book == playbook}
    for task in _tasks(playbook):
        if task["name"] in named:
            assert "_password" not in task["ansible.builtin.shell"]["cmd"], f"{task['name']}: the process list shows it"
            assert task.get("no_log") is True, f"{task['name']}: a failure would print it"
        for text in _texts(task):
            assert not re.search(r"'\s*\{\{\s*\w+_password\s*\}\}\s*'", text), f"{task['name']}: a password as it is between quotes"


def test_each_play_that_names_the_backslash_says_which_character_it_is():
    for playbook in ("mysql-cluster", "postgresql-ha"):
        for play in yaml.safe_load((PLAYBOOKS / f"{playbook}.yml").read_text(encoding="utf-8")):
            if "replace(backslash" in str(play["tasks"]):
                assert play["vars"]["backslash"] == "\\"


def test_sqlcmd_is_told_not_to_read_variables_in_a_password():
    for playbook, name, _variable, _times in SQL_TASKS:
        if playbook == "sqlserver-ag":
            [task] = [task for task in _tasks(playbook) if task["name"] == name]
            assert task["ansible.builtin.shell"]["cmd"].endswith(" -b -x")


def test_the_replicas_password_file_gives_the_password_back():
    copies = [task for task in _tasks("postgresql-ha") if ".pgpass" in str(task.get("ansible.builtin.copy", ""))]
    assert len(copies) == 2 and all(task["no_log"] is True for task in copies)
    for task in copies:
        line = _rendered(task["ansible.builtin.copy"]["content"])
        assert line.endswith("\n") and line.count("\n") == 1
        # As libpq reads the fifth field: a backslash takes the next character as it is, a colon ends it.
        field, said, at = line.rstrip("\n").split(":", 4)[4], "", 0
        while at < len(field) and field[at] != ":":
            at += field[at] == "\\"
            said, at = said + field[at], at + 1
        assert said == PASSWORD and at == len(field)
