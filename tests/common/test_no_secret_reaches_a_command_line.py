"""No password, key or token ever reaches another program's command line (2.88.31).

The operator, 2026-12-08: *never expose the pass key - and a test must catch it, any case that breaks the
principle is known at once.* A command line is readable by every user of the machine (``ps``, Task
Manager, ``/proc/<pid>/cmdline``) and lands in shell history and audit logs; a secret handed to another
program goes on stdin, in a file only its owner reads, or through an API in this process.

So this file holds:

* the whole package read as code: no ``subprocess`` call (nor ``os.system`` / ``os.spawn*`` / ``os.exec*``)
  builds its arguments from anything named like a secret. ``cmdkey /pass:`` was the one that did - the
  Windows login for a share is now written by ``CredWriteW`` in this process;
* ``smbclient`` run for real arguments: the password is in its ``-A`` file, never an argument, and the file
  is gone when the call returns;
* registering a Windows login starts no program at all.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

from dbabrain.common import smb

PACKAGE = Path(__file__).resolve().parents[2] / "dbabrain"
SECRET_WORDS = ("password", "passwd", "passphrase", "secret", "token", "credential", "api_key", "private_key")
LAUNCHERS = {("subprocess", name) for name in ("run", "Popen", "call", "check_call", "check_output")} | {
    ("os", name) for name in ("system", "popen", "spawnl", "spawnv", "spawnve", "spawnlp", "execv", "execve", "execvp")}
SENTINEL = "Sentinel-Pa55-not-on-argv"


def _secret_names(node: ast.AST) -> list[str]:
    found = []
    for inner in ast.walk(node):
        name = (inner.id if isinstance(inner, ast.Name) else inner.attr if isinstance(inner, ast.Attribute)
                else inner.value if isinstance(inner, ast.Constant) and isinstance(inner.value, str) else "")
        if any(word in str(name).lower() for word in SECRET_WORDS):
            found.append(str(name))
    return found


def _launches() -> list[tuple[Path, ast.Call]]:
    calls = []
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and (node.func.value.id, node.func.attr) in LAUNCHERS):
                calls.append((path, node))
    return calls


def test_the_scan_sees_the_programs_the_package_starts():
    assert len(_launches()) > 20, "the scan found almost no subprocess call - it is no longer reading the code"


def test_no_program_is_started_with_a_secret_in_its_arguments():
    leaks = []
    for path, call in _launches():
        argv = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg in ("args", "cmd")), None)
        if argv is not None and _secret_names(argv):
            leaks.append(f"{path.relative_to(PACKAGE.parent)}:{call.lineno}: {sorted(set(_secret_names(argv)))}")
    assert not leaks, ("a secret on another program's command line - give it on stdin, in an owner-only file, or "
                       "through an API in this process:\n" + "\n".join(leaks))


def test_smbclient_reads_the_password_from_its_own_file_never_an_argument(monkeypatch):
    seen = {}

    class FakeProcess:
        returncode = 0
        pid = 1

        def __init__(self, args, **_kwargs):
            seen["args"] = list(args)
            auth = Path(args[args.index("-A") + 1])
            seen["auth"], seen["auth_text"] = auth, auth.read_text(encoding="utf-8")

        def communicate(self, timeout=None):
            return "", ""

    monkeypatch.setattr(subprocess, "Popen", FakeProcess)
    smb._smbclient({"host": "192.0.2.36", "share": "D$", "username": "HOST\\administrator", "password": SENTINEL,
                    "min_protocol": "NT1"}, ["ls"], timeout_seconds=10)
    assert not any(SENTINEL in arg for arg in seen["args"]), seen["args"]
    assert f"password = {SENTINEL}" in seen["auth_text"]
    assert not seen["auth"].exists(), "the login file is removed when the call returns"


def test_a_windows_login_is_registered_without_starting_a_program(monkeypatch):
    written = {}
    monkeypatch.setattr(smb.os, "name", "nt")
    monkeypatch.setattr(smb, "_credential_write", lambda target, user, password: written.update(
        target=target, user=user, password=password))
    for launcher in ("run", "Popen", "check_output", "call"):
        monkeypatch.setattr(subprocess, launcher, lambda *a, **k: pytest.fail("a program was started to store a login"))
    answer = smb.register_credential({"target": "192.0.2.36", "username": "HOST\\administrator", "password": SENTINEL})
    assert answer["registered"] is True
    assert written == {"target": "192.0.2.36", "user": "HOST\\administrator", "password": SENTINEL}
