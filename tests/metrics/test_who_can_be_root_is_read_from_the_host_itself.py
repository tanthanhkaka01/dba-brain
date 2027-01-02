"""Who can be root on a Linux host is what the host itself says, with no group, account or path written into the collector.

`SECURITY_HOST_ADMINS` read the members of four groups it knew by name. On the worker's host, on 2026-12-26, an account was in `lxd`,
which beside the package that installs it is root without a password: no row said so. A rule of `sudoers` given to an account by its
name had stood there for months, unseen as well; and the keys that open any account but root. The operator: *hard-code nothing, read it
in one general way for all of them*. And an `sshd` file the login may not read was passed over while the row said *and its includes*.

The script is run whole on a made-up host: `/etc`, `/proc/net/unix` and the commands that answer for the rest.
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "dbabrain" / "metrics" / "collectors" / "os" / "linux" / "016_security_host_admins.sh"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

PASSWD = """root:x:0:0:root:/root:/bin/bash
daemon:x:1:1::/usr/sbin:/usr/sbin/nologin
dev:x:1000:1000::HOME/dev:/bin/bash
ops:x:1001:1001::HOME/ops:/usr/bin/zsh
agent:x:997:997::/var/lib/agent:/usr/sbin/nologin
toor:x:0:0::/root:/bin/sh"""
GROUPS = {"shipyard": "shipyard:x:990:dev", "boxes": "boxes:x:991:ops,dev", "empty": "empty:x:992:", "staff": "staff:x:1000:"}
SHADOW = "root:!:19000::::::\ndev:$y$j9T$abc:19000::::::\nops:*:19000::::::\ntoor::19000::::::"
RULES = {"dev": "    (ALL : ALL) ALL\n    (root) NOPASSWD: /usr/bin/systemctl restart app", "agent": "    (root) NOPASSWD: ALL"}
#: path: (owner's uid, group, mode)
SOCKETS = {"/run/shipyard.sock": ("0", "shipyard", "660"), "/run/boxes/one.socket": ("0", "boxes", "660"), "/run/boxes/two.socket": ("0", "boxes", "660"),
           "/run/bus": ("0", "staff", "666"), "/run/app.sock": ("1001", "staff", "660"), "/run/own.sock": ("0", "root", "660"),
           "/run/read.sock": ("0", "staff", "640"), "/run/nobody.sock": ("0", "empty", "660")}


def _posix(path: Path) -> str:
    """A path as a Linux host writes it: one of Windows has a colon, which parts the fields of ``passwd``."""
    text = path.as_posix()
    return f"/{text[0].lower()}{text[2:]}" if text[1:2] == ":" else text


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("host")
    etc, proc, home, bin_ = (tmp_path / name for name in ("etc", "proc", "home", "bin"))
    for folder in (etc / "ssh" / "sshd_config.d", proc / "net", home / "dev" / ".ssh", bin_):
        folder.mkdir(parents=True)

    def put(path, text):
        path.write_bytes(text.encode())
        return path

    put(etc / "shells", "# shells\n/bin/sh\n/bin/bash\n/usr/bin/zsh\n/usr/sbin/nologin\n")
    put(etc / "ssh" / "sshd_config", "Include sshd_config.d/*.conf\nPermitRootLogin no\nMatch User ops\n  PasswordAuthentication yes\n")
    put(proc / "net" / "unix", "Num       RefCount Protocol Flags    Type St Inode Path\n" + "".join(
        f"0000000000000000: 00000002 00000000 00010000 0001 01 {n} {path}\n" for n, path in enumerate([*SOCKETS, "@abstract"], 100))
        + "0000000000000000: 00000003 00000000 00000000 0001 03 999 /run/connected.sock\n")
    put(home / "dev" / ".ssh" / "authorized_keys", "# mine\nssh-ed25519 AAAAone dev@desk\nfrom=\"192.0.2.0/24\",no-pty ssh-rsa AAAAtwo night job\n\n")
    put(tmp_path / "passwd", PASSWD.replace("HOME", _posix(home)) + "\n")
    put(tmp_path / "shadow", SHADOW + "\n")
    put(tmp_path / "sudoers", "Defaults env_reset\nroot ALL=(ALL:ALL) ALL\n%shipyard ALL=(ALL) ALL\n%corp-dba ALL=(ALL) \\\n  NOPASSWD: ALL\n%empty ALL=(ALL) ALL\n")

    def command(name, body):
        put(bin_ / name, "#!/bin/bash\n" + body).chmod(0o755)

    groups = "".join(f"    {name}) echo '{line}' ;;\n" for name, line in GROUPS.items())
    command("getent", f"case $1 in passwd) cat '{(tmp_path / 'passwd').as_posix()}' ;; shadow) [ \"$FAKE_ID\" = 0 ] && cat '{(tmp_path / 'shadow').as_posix()}' ;;\n"
                      f"  group) case $2 in\n{groups}    *) exit 2 ;; esac ;; esac\n")
    command("id", 'if [ "$1" = -u ]; then echo "$FAKE_ID"; elif [ "$FAKE_ID" = 0 ]; then echo root; else echo dev; fi\n')
    rules = "".join(f"  {name}) printf 'Matching Defaults entries for {name} on db:\\n    env_reset\\n\\nUser {name} may run the following commands on db:\\n%s\\n' '{said}' ;;\n"
                    for name, said in RULES.items())
    command("sudo", f"[ \"$1\" = -n ] && exit 1\n[ \"$1 $2\" = '-l -U' ] || exit 1\ncase $3 in\n{rules}  *) echo \"User $3 is not allowed to run sudo on db.\" ;; esac\n")
    command("visudo", f"echo '{_posix(tmp_path / 'sudoers')}: parsed OK'\n")
    stats = "".join(f"  {path}) echo '{owner} {group} {mode}' ;;\n" for path, (owner, group, mode) in SOCKETS.items())
    command("stat", f"case \"${{!#}}\" in\n{stats}  *) exit 1 ;; esac\n")
    command("sshd", "[ \"$FAKE_SSHD\" = no ] && exit 1\n[ \"$2\" = -C ] && { echo 'authorizedkeysfile .ssh/authorized_keys %h/.ssh/more'; exit; }\n"
                    "printf 'permitrootlogin without-password\\npasswordauthentication no\\n'\n")
    command("ssh-keygen", "read -r line\ncase $line in *AAAAone*) echo '256 SHA256:one dev@desk (ED25519)' ;; *AAAAtwo*) echo '4096 SHA256:two night job (RSA)' ;; *) exit 1 ;; esac\n")

    # What the files say comes after what sshd answers: read by the login alone.
    put(etc / "ssh" / "sshd_config.d" / "10-first.conf", "PermitRootLogin yes # for now\n")

    @functools.lru_cache(maxsize=None)
    def read(root=True, extra_groups=None):
        env = {"HOST_ADMIN_GROUPS": extra_groups} if extra_groups else {}
        inherited = {k: v for k, v in os.environ.items() if k not in ("SUDO_USER", "HOST_ADMIN_GROUPS")}
        done = subprocess.run([BASH, SCRIPT.as_posix()], capture_output=True, text=True, timeout=90, env={
            **inherited, "FAKE_ID": "0" if root else "1000", **({"SUDO_USER": "dev"} if root else {}), "OS_ETC_ROOT": etc.as_posix(), "OS_PROC_ROOT": proc.as_posix(),
            "PATH": str(bin_) + os.pathsep + os.environ.get("PATH", ""), **env})
        assert done.returncode == 0, done.stderr
        rows = json.loads(done.stdout)
        assert len({row["metric_item"] for row in rows}) == len(rows), "an item twice: the comparison keeps one of them"
        return {row["metric_item"]: row for row in rows}

    read.etc = etc
    return read


def _values(rows, section):
    return {item[len(section) + 1:]: row["metric_value"] for item, row in rows.items() if item.startswith(section + ":")}


def test_what_an_account_may_run_is_what_sudo_answers_for_it(host):
    rows = host()
    assert _values(rows, "sudo") == {
        "dev": "(ALL : ALL) ALL; (root) NOPASSWD: /usr/bin/systemctl restart app", "agent": "(root) NOPASSWD: ALL",
        "%corp-dba": "ALL=(ALL) NOPASSWD: ALL", "%empty": "ALL=(ALL) ALL"}
    assert "without_a_password=yes" in rows["sudo:agent"]["message"], "an account that cannot log on still runs as root"
    assert "does not know it" in rows["sudo:%corp-dba"]["message"] and "no account is in it" in rows["sudo:%empty"]["message"]


def test_a_group_that_writes_to_a_socket_of_roots_is_found_by_the_socket_and_not_by_its_name(host):
    rows = host()
    assert set(_values(rows, "socket")) == {"shipyard:dev", "boxes:ops", "boxes:dev"}
    assert "may_write_to=/run/shipyard.sock" in rows["socket:shipyard:dev"]["message"]
    text = "\n".join(line for line in SCRIPT.read_text(encoding="utf-8").splitlines() if not line.lstrip().startswith("#"))
    assert not [word for word in ("docker", "lxd", "wheel") if word in text], "no group's name in the code"


def test_the_accounts_that_may_log_on_are_listed_with_whether_their_password_is_locked(host):
    rows = host()
    assert _values(rows, "account") == {"root": "/bin/bash", "dev": "/bin/bash", "ops": "/usr/bin/zsh", "toor": "/bin/sh"}
    assert _values(rows, "password") == {"root": "locked", "dev": "set", "ops": "locked", "toor": "none"}
    assert set(_values(rows, "uid0")) == {"root", "toor"}
    assert "$y$" not in json.dumps(rows), "no hash leaves the host"


def test_the_keys_of_every_account_are_listed_and_never_the_key(host):
    rows = host()
    assert _values(rows, "key") == {"dev:SHA256:one": "ED25519", "dev:SHA256:two": "RSA, limited"}
    assert rows["key:dev:SHA256:two"]["message"].endswith('comment=night job, limits=from="192.0.2.0/24",no-pty')
    assert "AAAA" not in json.dumps(rows)


def test_the_read_says_as_whom_it_was_and_what_it_is_made_of(host):
    rows = host()
    assert rows["read_as"]["metric_value"] == "root" and "signed_in_as=dev, root_access=yes" in rows["read_as"]["message"]
    said = rows["account:dev"]["message"]
    assert "shell=/bin/bash, password=set, password_days=" in said and "y9T" not in json.dumps(rows), "how old it is, never the hash"
    assert "password=locked" in rows["account:root"]["message"]
    assert rows["sections"]["metric_value"] == "account|password|uid0|sudo|socket|sshd|key" and rows["sections"]["metric_unit"] == "summary"
    assert {row["status"] for row in rows.values()} == {"OK"}


def test_as_the_login_what_takes_root_is_said_to_be_unread_and_the_rest_is_read(host):
    rows = host(root=False)
    unread = {item for item, row in rows.items() if row["metric_unit"] == "unreadable"}
    assert unread == {"password", "sudo", "key"} and all("cmd_access.run_as" in rows[item]["message"] for item in unread)
    assert set(_values(rows, "socket")) == {"shipyard:dev", "boxes:ops", "boxes:dev"} and _values(rows, "account")["dev"] == "/bin/bash"


def test_the_effective_settings_of_sshd_come_before_its_files(host):
    assert _values(host(), "sshd") == {"PermitRootLogin": "without-password", "PasswordAuthentication": "no"}


def test_without_them_the_files_are_read_as_sshd_reads_them(host):
    rows = host(root=False)
    assert _values(rows, "sshd") == {"PermitRootLogin": "yes", "PasswordAuthentication": "not set"}, "the first value wins, and Match is another account's"
    assert "sshd" not in rows


@pytest.mark.skipif(os.name == "nt", reason="Git Bash reads a file whatever its mode")
def test_an_included_file_that_may_not_be_read_is_named_and_not_passed_over(host):
    if os.geteuid() == 0:
        pytest.skip("root reads every file")
    kept = host.etc / "ssh" / "sshd_config.d" / "50-cloud-init.conf"
    kept.write_bytes(b"PasswordAuthentication yes\n")
    kept.chmod(0)
    try:
        rows = host.__wrapped__(root=False)
    finally:
        kept.unlink()
    assert rows["sshd"]["metric_unit"] == "unreadable" and "50-cloud-init.conf" in rows["sshd"]["message"]
    assert "not read:" in rows["sshd:PasswordAuthentication"]["message"]


def test_groups_a_host_does_not_tell_of_may_be_added(host):
    rows = host(extra_groups="staff nosuch")
    assert _values(rows, "group") == {"staff:dev": "member"}, "the account whose own group it is"
    assert rows["sections"]["metric_value"].endswith("|group") and "group" not in host()["sections"]["metric_value"]


def test_the_script_only_reads():
    text = SCRIPT.read_text(encoding="utf-8")
    assert "\r" not in text and not [word for word in ("usermod", "gpasswd", "passwd -", "rm -", "visudo -f", "tee ") if word in text]
