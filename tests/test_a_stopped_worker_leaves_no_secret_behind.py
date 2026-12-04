"""The passphrase lives in the worker's RAM while dbabrain runs, and nowhere once it stops (2.0.0, 1.501).

The operator, 2026-12-02: *the key in RAM so the worker can run is fine; once dbabrain is stopped
nothing shows the key, and while it runs it is in RAM only.* The secret broker keeps the passphrase
in the daemon alone; what follows keeps it, and what is opened with it, off every disk:

- a passphrase waiting in the unlock file when the daemon goes down is removed - it would otherwise
  sit on the host's tmpfs after dbabrain stopped;
- the daemon dumps no core (a crash would write its memory to disk) and its memory cannot be read
  by its own user; a swap device in use is said, since paged-out memory outlives the process;
- a secret that has to be a file for a moment - an SMB login, a certificate pair, an opened bundle -
  is written to a tmpfs, never to the container's layer on the host's disk.
"""

from __future__ import annotations

import os

from dbabrain.common import smb
from dbabrain.jobs import memory_guard, unlock
from dbabrain.jobs.memory_guard import keep_memory_off_disk as real_keep_memory_off_disk
from dbabrain.lib import secret_temp

SECRET = "pass phrase with 'quotes' and $dollars #1"


def test_a_passphrase_left_waiting_in_the_unlock_file_is_removed_when_the_daemon_stops(tmp_path):
    waiting = tmp_path / "unlock"
    waiting.write_text(SECRET, encoding="utf-8")
    (tmp_path / "unlock.new").write_text(SECRET[:5], encoding="utf-8")
    (tmp_path / "unlock.state").write_text('{"state": "unlocked"}', encoding="utf-8")

    assert unlock.discard(waiting) == ["unlock", "unlock.new"]
    assert sorted(path.name for path in tmp_path.iterdir()) == ["unlock.state"]
    assert unlock.discard(waiting) == []


def test_the_daemon_sweeps_the_unlock_file_on_its_way_out(tmp_path, monkeypatch):
    from dbabrain.jobs import daemon

    unlock_file = tmp_path / "unlock"
    monkeypatch.delenv("DBABRAIN_SECRET_KEY", raising=False)
    monkeypatch.setenv("DBABRAIN_UNLOCK_FILE", str(unlock_file))
    monkeypatch.setattr(daemon, "load_config", lambda _path: type("C", (), {"log_dir": tmp_path,
                                                                            "runtime_dir": tmp_path})())
    monkeypatch.setattr(daemon, "resolve_config_path", lambda *_a: tmp_path / "config.json")
    monkeypatch.setattr(daemon, "patch_stdout", lambda *_a, **_k: None)
    monkeypatch.setattr(daemon, "setup_app_logger", lambda *_a, **_k: None)
    monkeypatch.setattr(daemon, "install_shutdown_handlers", lambda: None)
    monkeypatch.setattr(daemon.daemon_unlock, "wait_for_unlock", lambda *_a, **_k: SECRET)

    def from_config(_config, **_kwargs):
        # A second unlock-worker writes while this daemon is going down.
        unlock_file.write_text(SECRET, encoding="utf-8")
        raise RuntimeError("stopping")

    monkeypatch.setattr(daemon.DbaBrainStore, "from_config", staticmethod(from_config))
    assert daemon.main(["--data-dir", str(tmp_path)]) != 0
    assert not unlock_file.exists()
    os.environ.pop("DBABRAIN_SECRET_KEY", None)


def test_the_daemon_guards_its_memory_before_it_holds_the_passphrase(tmp_path, monkeypatch):
    from dbabrain.jobs import daemon

    order = []
    monkeypatch.delenv("DBABRAIN_SECRET_KEY", raising=False)
    monkeypatch.setenv("DBABRAIN_UNLOCK_FILE", str(tmp_path / "unlock"))
    monkeypatch.setattr(daemon, "load_config", lambda _path: type("C", (), {"log_dir": tmp_path,
                                                                            "runtime_dir": tmp_path})())
    monkeypatch.setattr(daemon, "resolve_config_path", lambda *_a: tmp_path / "config.json")
    monkeypatch.setattr(daemon, "patch_stdout", lambda *_a, **_k: None)
    monkeypatch.setattr(daemon, "setup_app_logger", lambda *_a, **_k: None)
    monkeypatch.setattr(daemon, "install_shutdown_handlers", lambda: None)
    monkeypatch.setattr(memory_guard, "keep_memory_off_disk", lambda: order.append("guard") or {})
    monkeypatch.setattr(daemon.daemon_unlock, "wait_for_unlock", lambda *_a, **_k: order.append("unlock") or SECRET)
    monkeypatch.setattr(daemon.DbaBrainStore, "from_config",
                        staticmethod(lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("stop"))))

    daemon.main(["--data-dir", str(tmp_path)])

    assert order == ["guard", "unlock"]
    os.environ.pop("DBABRAIN_SECRET_KEY", None)


def test_off_linux_the_memory_guard_does_nothing_and_says_so():
    assert real_keep_memory_off_disk(platform="win32") == {"applied": "no", "reason": "not Linux"}


def test_a_swap_device_in_use_is_named_and_none_is_an_empty_list(tmp_path):
    swaps = tmp_path / "swaps"
    swaps.write_text("Filename\tType\tSize\tUsed\tPriority\n/swap.img\tfile\t4194300\t0\t-2\n", encoding="utf-8")
    assert memory_guard.swap_devices(swaps) == ["/swap.img"]
    swaps.write_text("Filename\tType\tSize\tUsed\tPriority\n", encoding="utf-8")
    assert memory_guard.swap_devices(swaps) == []
    assert memory_guard.swap_devices(tmp_path / "absent") == []


def test_a_secret_file_goes_to_the_named_tmpfs_then_shared_memory_then_the_default(tmp_path):
    named = tmp_path / "named"
    named.mkdir()
    shm = tmp_path / "shm"
    shm.mkdir()
    assert secret_temp.secret_temp_dir({"DBABRAIN_SECRET_TMPDIR": str(named)}, shared_memory=str(shm)) == str(named)
    expected = str(shm) if os.name == "posix" else None
    assert secret_temp.secret_temp_dir({}, shared_memory=str(shm)) == expected
    assert secret_temp.secret_temp_dir({"DBABRAIN_SECRET_TMPDIR": str(tmp_path / "absent")},
                                       shared_memory=str(tmp_path / "absent")) is None


def test_an_smb_login_file_is_written_into_the_secret_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("DBABRAIN_SECRET_TMPDIR", str(tmp_path))
    auth = smb._auth_file({"username": "DOMAIN\\reader", "password": "pw-value"})
    try:
        assert auth.parent == tmp_path
        assert "password = pw-value" in auth.read_text(encoding="utf-8")
    finally:
        auth.unlink()
