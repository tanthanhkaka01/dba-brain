"""A lab's node installs a package as root, so it takes one only from a source whose signature it checks.

The MySQL playbook fetched the vendor's key, made a keyring of it and never named it: its source said ``trusted=yes`` over plain
http, and a file it left on the node allowed unsigned packages from **every** source, for good. Whoever stood on the network
between the node and the address was root on it.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

import dbabrain.sre

AUTOMATION = Path(dbabrain.sre.__file__).parent / "automation"
PLAYBOOK = AUTOMATION / "ansible" / "playbooks" / "mysql-cluster.yml"
_PLAY = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))[0]
#: What lets apt, dnf or their Ansible modules take a package nobody signed.
UNSIGNED = re.compile(r"trusted\s*=\s*yes|allow[_-]?unauthenticated|AllowInsecureRepositories|AllowDowngradeToInsecure"
                      r"|--force-yes|--nogpgcheck|disable_gpg_check:\s*(?:true|yes)|gpgcheck\s*[=:]\s*(?:0|no|false)", re.IGNORECASE)


def _task(name: str) -> dict:
    [task] = [task for task in _PLAY["tasks"] if task["name"] == name]
    return task


def _code() -> list[tuple[str, str]]:
    """Every line of the lab's playbooks, scripts and templates that is no comment."""
    return [(f"{path.relative_to(AUTOMATION).as_posix()}:{number}", line.strip())
            for path in sorted(AUTOMATION.rglob("*")) if path.suffix in (".yml", ".yaml", ".sh", ".ps1", ".j2", ".cfg")
            for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1)
            if line.strip() and not line.strip().startswith(("#", ";"))]


def test_no_file_of_the_lab_lets_an_unsigned_package_in():
    assert [f"{where}: {line[:120]}" for where, line in _code() if UNSIGNED.search(line)] == []


def test_no_source_of_packages_is_plain_http():
    assert [f"{where}: {line[:120]}" for where, line in _code() if re.search(r"\bdeb(?:-src)?\b.*\bhttp://|baseurl.*\bhttp://", line)] == []


def test_the_mysql_source_names_the_keyring_made_of_the_vendors_key():
    assert "[signed-by={{ mysql_apt_keyring_path }}] https://repo.mysql.com/" in _PLAY["vars"]["mysql_apt_repo"]
    assert "--output {{ mysql_apt_keyring_path }}" in _task("Install MySQL repository keyring")["ansible.builtin.command"]["cmd"]


def test_a_node_built_before_is_put_right():
    """Its file is taken away before a package is asked for, and the source that trusted is written over, not added to."""
    names = [task["name"] for task in _PLAY["tasks"]]
    gone = _task("Take unsigned packages no more")["ansible.builtin.file"]
    source = _task("Configure MySQL APT repository")["ansible.builtin.copy"]
    assert gone == {"path": "/etc/apt/apt.conf.d/99mysql-insecure-repo", "state": "absent"}
    assert source["dest"] == "/etc/apt/sources.list.d/mysql-community.list" and "content" in source
    assert names.index("Take unsigned packages no more") < names.index("Install MySQL server and shell")
