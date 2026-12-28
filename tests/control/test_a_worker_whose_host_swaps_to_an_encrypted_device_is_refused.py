"""A worker is not unlocked on a host that swaps to an encrypted device (2.10.0.52).

The incident (ORD 591): a worker's host locked up whole two minutes after a reboot. Its swap was encrypted and lay
in a file; to free memory the kernel waited for the encryption, the encryption for the disk's journal, the journal
for processes that waited for memory. No login, no job, no store for 25 minutes. dbabrain had advised it: *turn swap
off or encrypt it*. Every test here that hands a worker an encrypted swap expects to be refused.
"""

from __future__ import annotations

import base64
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.control import deploy, deploy_code, host_swap, worker_status, worker_unlock

from conftest import worker_compose
from tests.control.test_deploy_code_ships_the_code_only import COMPOSE

ROOT = Path(__file__).resolve().parents[2]

OFF = "swaps-read\n"
CLEAR = "swap|/swap.img||\nswaps-read\n"
#: What the worker's host answered with the swap it hung on.
IN_A_FILE = "swap|/dev/dm-1|CRYPT-PLAIN-cryptswap|/swap.img\nswaps-read\n"
ON_A_PARTITION = "swap|/dev/dm-3|CRYPT-LUKS2-0f3a-swap|\nswaps-read\n"
CLEAR_AND_ENCRYPTED = "swap|/swap2.img||\n" + IN_A_FILE


class _Answer:
    def __init__(self, stdout="", exit_code=0):
        self.stdout, self.stderr, self.exit_code, self.ok = stdout, "", exit_code, exit_code == 0


class _Host:
    """A locked daemon that takes any passphrase, on a host that answers *swaps*."""

    def __init__(self, swaps):
        self.swaps, self.handed, self.commands = swaps, [], []

    def run(self, command):
        self.commands.append(command)
        if "/proc/swaps" in command:
            return _Answer(self.swaps, 0 if "swaps-read" in self.swaps else 1)
        state = '{"state": "unlocked", "at": "2"}' if self.handed else '{"state": "locked", "at": "1"}'
        return _Answer(f"/run/dbabrain/unlock\nnone\n{state}\n")

    def run_script(self, script, *, stdin=None):
        self.handed.append(base64.b64decode(stdin.strip()).decode("utf-8"))
        return _Answer()

    def close(self):
        self.commands.append("close")


def _unlock(host, **kwargs):
    said = []
    return worker_unlock.unlock_worker(host, container="dbabrain", secret_key="k3y", sleep=lambda _s: None,
                                       say=said.append, **kwargs), said


# --------------------------------------------------------------------------- #
# Expected to be refused
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("swaps", [IN_A_FILE, ON_A_PARTITION, CLEAR_AND_ENCRYPTED])
@pytest.mark.parametrize("force", [False, True])
def test_a_host_with_an_encrypted_swap_gets_no_passphrase_forced_or_not(swaps, force):
    host = _Host(swaps)

    code, said = _unlock(host, force=force)

    assert code != 0 and host.handed == [], "the daemon stays locked: nothing was handed over"
    assert said[-1].startswith("REFUSED") and "swapoff /dev/dm-" in said[-1], "it says why, and the way out"


def test_the_refusal_names_the_device_and_the_file_it_lies_in():
    said = host_swap.refusal(IN_A_FILE)

    assert "/dev/dm-1" in said and "CRYPT-PLAIN-cryptswap" in said and "/swap.img" in said


@pytest.mark.parametrize("swaps", ["", "sh: cannot open /proc/swaps\n", "swap|/dev/dm-1|CRYPT-PLAIN-cryptswap|/swap.img\n"])
def test_a_host_whose_swap_could_not_be_read_is_not_taken_for_one_without(swaps):
    host = _Host(swaps)

    code, said = _unlock(host)

    assert code != 0 and host.handed == [] and "could not be read" in said[-1]


@pytest.mark.parametrize("apply", [False, True])
def test_deploy_code_refuses_the_host_before_anything_is_built_or_stopped(monkeypatch, apply):
    host, commands = _Host(IN_A_FILE), []

    def capture(_client, command):
        commands.append(command)
        if command.startswith("cat "):
            return 0, COMPOSE, ""
        return 0, IN_A_FILE if "/proc/swaps" in command else "tmpfs\n", ""

    monkeypatch.setattr(deploy_code, "worker_connect", lambda *a, **k: host)
    monkeypatch.setattr(deploy_code, "read_version", lambda: "2.88.0")
    monkeypatch.setattr(deploy_code, "ssh_capture", capture)
    monkeypatch.setattr(deploy_code, "ssh_run", lambda *a, **k: pytest.fail("the host was changed"))
    monkeypatch.setattr(deploy_code, "run_local", lambda *a, **k: pytest.fail("an image was built"))

    with pytest.raises(SystemExit) as refused:
        deploy_code.deploy_code(host="192.0.2.10", user="ops", password="pw", secret_key="k3y", apply=apply)

    assert "encrypted device" in str(refused.value) and "Nothing was built or changed" in str(refused.value)
    assert not any("docker" in command and "stop" in command for command in commands)


def test_a_full_deploy_refuses_the_host_with_its_old_container_still_running(monkeypatch):
    host = _Host(IN_A_FILE)
    monkeypatch.setattr(deploy, "ssh_connect", lambda *a, **k: host)
    monkeypatch.setattr(deploy, "_daemon_secret_key", lambda *a: "k3y")
    monkeypatch.setattr(deploy, "ssh_run", lambda *a, **k: pytest.fail("the host was changed"))

    with pytest.raises(SystemExit, match="encrypted device.*was not touched"):
        deploy.start_daemon(host="192.0.2.10", user="ops", password="pw")


# --------------------------------------------------------------------------- #
# Let through
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("swaps", [OFF, CLEAR])
def test_a_host_without_an_encrypted_swap_is_unlocked(swaps):
    """A swap in clear hangs nothing; that it can carry memory to a disk is said by worker-status and the daemon."""
    host = _Host(swaps)

    code, _said = _unlock(host)

    assert code == 0 and host.handed == ["k3y"]


# --------------------------------------------------------------------------- #
# What the host is asked, and what is said of it
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(shutil.which("sh") is None or shutil.which("readlink") is None, reason="runs the POSIX shell line")
def test_the_line_run_on_the_host_reads_the_encryption_and_the_file_behind_it(tmp_path):
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc" / "swaps").write_text(
        "Filename\tType\tSize\tUsed\tPriority\n/dev/dm-1 partition\t4194300\t0\t-2\n/swap2.img file\t4194300\t0\t-3\n",
        encoding="utf-8", newline="\n")
    device = tmp_path / "sys" / "class" / "block" / "dm-1"
    (device / "dm").mkdir(parents=True)
    (device / "dm" / "uuid").write_text("CRYPT-PLAIN-cryptswap\n", encoding="utf-8", newline="\n")
    (device / "slaves" / "loop0" / "loop").mkdir(parents=True)
    (device / "slaves" / "loop0" / "loop" / "backing_file").write_text("/swap.img\n", encoding="utf-8", newline="\n")

    def listing():
        return subprocess.run(["sh", "-c", host_swap.listing_command(tmp_path.as_posix())],
                              capture_output=True, text=True, check=False).stdout

    assert host_swap.parse(listing()) == [host_swap.Swap("/dev/dm-1", "CRYPT-PLAIN-cryptswap", "/swap.img"),
                                          host_swap.Swap("/swap2.img")]
    (tmp_path / "proc" / "swaps").write_text("Filename\tType\tSize\tUsed\tPriority\n", encoding="utf-8", newline="\n")
    assert host_swap.parse(listing()) == []
    (tmp_path / "proc" / "swaps").unlink()
    assert host_swap.parse(listing()) is None


def test_worker_status_calls_only_a_host_without_swap_closed():
    script = worker_status.secret_hygiene_script("/opt/dbabrain", "dbabrain")

    assert 'echo "swap of the host|ok|off"' in script
    assert script.count('"swap of the host|BAD|') == 3, "encrypted, in clear, and not read"


def test_nothing_that_ships_advises_to_encrypt_the_swap():
    shipped = [*(ROOT / "docs").glob("*.md"), *(ROOT / "dbabrain").rglob("*.py")]
    advice = ("off or encrypt", "off or\n  encrypt", "off or\nencrypted", "swap off or encrypting")

    assert [path.name for path in shipped if any(words in path.read_text(encoding="utf-8") for words in advice)] == []
    assert not any(words in worker_compose() for words in advice), "the worker's compose file"
