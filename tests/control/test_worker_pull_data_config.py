from __future__ import annotations

import stat as stat_mod

import pytest

from dbabrain.control import worker_data


class _FakeStat:
    def __init__(self, size=10):
        self.st_size = size
        self.st_mode = stat_mod.S_IFREG | 0o644


class _FakeSFTP:
    """Minimal in-memory SFTP: files live under a worker dir and get() copies
    their bytes to the local path."""

    def __init__(self, worker_files):
        self.worker_files = dict(worker_files)  # name -> content
        self.got = []

    def listdir(self, remote_dir):
        return list(self.worker_files)

    def stat(self, remote_path):
        name = remote_path.rsplit("/", 1)[-1]
        if name not in self.worker_files:
            raise IOError("missing")
        return _FakeStat(len(self.worker_files[name]))

    def get(self, remote_path, local_path):
        name = remote_path.rsplit("/", 1)[-1]
        with open(local_path, "w", encoding="utf-8") as fh:
            fh.write(self.worker_files[name])
        self.got.append(name)

    def close(self):
        pass



@pytest.fixture
def patched(monkeypatch):
    sftp = _FakeSFTP({
        "docker_db_connections.json": '{"docker_db_connections": []}',
        "sql_targets.json": "{}",
        "encrypted_secret_text.json": "SECRET",
    })
    monkeypatch.setattr(worker_data, "worker_connect", lambda *a, **k: sftp)
    return sftp


def _pull(tmp_path, **over):
    kwargs = dict(host="h", user="u", password="p", to_master_path=str(tmp_path), overwrite=True)
    kwargs.update(over)
    return worker_data.pull_data_config(**kwargs)


def test_default_pulls_only_registry(patched, tmp_path):
    rc = _pull(tmp_path)
    assert rc == 0
    assert patched.got == ["docker_db_connections.json"]
    assert (tmp_path / "docker_db_connections.json").exists()


def test_all_json_excludes_secret_store(patched, tmp_path):
    _pull(tmp_path, all_json=True)
    assert "encrypted_secret_text.json" not in patched.got
    assert set(patched.got) == {"docker_db_connections.json", "sql_targets.json"}


def test_include_secrets_pulls_secret_store(patched, tmp_path):
    _pull(tmp_path, all_json=True, include_secrets=True)
    assert "encrypted_secret_text.json" in patched.got


def test_merge_secrets_synchronizes_the_configured_plaintext_source(
    patched, monkeypatch, tmp_path,
):
    plaintext_path = tmp_path / "secrets" / "secret_text.json"
    received = {}

    def fake_merge(_sftp, **kwargs):
        received.update(kwargs)
        return "MERGED"

    monkeypatch.setattr(worker_data, "_merge_secret_store", fake_merge)

    _pull(
        tmp_path,
        all_json=True,
        include_secrets=True,
        merge_secrets=True,
        secret_key="key",
        plaintext_secret_path=plaintext_path,
    )

    assert received["plaintext"] == plaintext_path


def test_dry_run_copies_nothing(patched, tmp_path):
    _pull(tmp_path, dry_run=True)
    assert patched.got == []
    assert not (tmp_path / "docker_db_connections.json").exists()


def test_overwrite_false_skips_existing(patched, tmp_path):
    existing = tmp_path / "docker_db_connections.json"
    existing.write_text("KEEP", encoding="utf-8")
    _pull(tmp_path, overwrite=False)
    assert patched.got == []            # not overwritten
    assert existing.read_text(encoding="utf-8") == "KEEP"


def test_specific_files_selection(patched, tmp_path):
    _pull(tmp_path, files=["sql_targets.json"])
    assert patched.got == ["sql_targets.json"]


def test_a_worker_file_the_manifest_does_not_know_is_never_pulled(monkeypatch, tmp_path, capsys):
    """The 2026-08-25 defect, as a test.

    This sweep used to be `sorted(sftp.listdir(...))`, so it took whatever the worker had. Without
    `--overwrite` it skips every file the master already holds, which leaves exactly one possible
    effect: creating files the master does not have. That is the set somebody has just deleted —
    and `metric_groups.json` and `notify_levels.json`, removed on 2026-08-21 because nothing read
    them, were back four days later.

    The manifest decides now, so the worker's copy of a file nobody listed cannot come home.
    """
    sftp = _FakeSFTP({
        "sql_targets.json": "{}",
        "metric_groups.json": '{"metric_groups": []}',
        "notify_levels.json": '{"notify_levels": []}',
    })
    monkeypatch.setattr(worker_data, "worker_connect", lambda *a, **k: sftp)

    _pull(tmp_path, all_json=True)

    assert sftp.got == ["sql_targets.json"]
    assert not (tmp_path / "metric_groups.json").exists()
    assert not (tmp_path / "notify_levels.json").exists()


def test_an_unknown_worker_file_is_named_rather_than_ignored_silently(monkeypatch, tmp_path,
                                                                     capsys):
    """Refusing to take it is right; saying nothing about it is not.

    A file on the worker that the master has never heard of is either something new that belongs
    in the manifest or a leftover the master already removed, and only a person can tell those
    apart. Silence would leave a genuinely new file stranded on one host with nothing to notice.
    """
    sftp = _FakeSFTP({"sql_targets.json": "{}", "something_new.json": "{}"})
    monkeypatch.setattr(worker_data, "worker_connect", lambda *a, **k: sftp)

    _pull(tmp_path, all_json=True)

    printed = capsys.readouterr().out
    assert "not in the data-file manifest" in printed
    assert "something_new.json" in printed


def test_a_master_owned_file_is_not_swept_back(monkeypatch, tmp_path):
    """`push` means the master decides, so a sweep must not overwrite it from the worker.

    `metric_definitions.json` is the tool's own catalogue: edited on the master, shipped down. A
    sweep that took the worker's copy would silently revert whatever was last changed here.
    """
    sftp = _FakeSFTP({"metric_definitions.json": '{"metrics": []}', "sql_commands.json": "{}"})
    monkeypatch.setattr(worker_data, "worker_connect", lambda *a, **k: sftp)

    _pull(tmp_path, all_json=True)

    assert sftp.got == ["sql_commands.json"]


class _RootSFTP(_FakeSFTP):
    """The worker's tool root: config.json sits above data/, and the path asked for is recorded."""

    def __init__(self):
        super().__init__({"config.json": '{"store": "the worker\'s"}'})
        self.paths = []

    def stat(self, remote_path):
        self.paths.append(remote_path)
        return super().stat(remote_path)


def test_the_root_config_is_pulled_from_above_data_to_a_copy_beside_the_masters(monkeypatch, tmp_path):
    """G-17 (2.1): reading the worker's config.json for 1.505 needed a hand-written command in the container."""
    sftp = _RootSFTP()
    seen = {}
    monkeypatch.setattr(worker_data, "worker_connect",
                        lambda *a, **k: seen.update(k) or sftp)
    out = tmp_path / "worker_config.json"
    rc = worker_data.pull_root_config(host="h", user="u", password="p", from_worker_path="/srv/tool/data",
                                      to_path=out, secret_key="k")
    assert rc == 0 and out.read_text(encoding="utf-8") == '{"store": "the worker\'s"}'
    # The tool root, so a sealed worker maps config.json to its tree; the passphrase opens it.
    assert sftp.paths == ["/srv/tool/config.json"] and seen == {"remote_dir": "/srv/tool", "passphrase": "k"}


def test_the_masters_own_config_json_is_never_the_destination(monkeypatch, tmp_path):
    from dbabrain.lib.paths import TOOL_ROOT

    monkeypatch.setattr(worker_data, "worker_connect", lambda *a, **k: pytest.fail("connected"))
    assert worker_data.pull_root_config(host="h", user="u", password="p",
                                        to_path=TOOL_ROOT / "config.json") == 2


def test_an_existing_copy_is_kept_without_overwrite(monkeypatch, tmp_path):
    monkeypatch.setattr(worker_data, "worker_connect", lambda *a, **k: _RootSFTP())
    out = tmp_path / "worker_config.json"
    out.write_text("old", encoding="utf-8")
    worker_data.pull_root_config(host="h", user="u", password="p", to_path=out)
    assert out.read_text(encoding="utf-8") == "old"


def test_a_pull_that_is_cut_leaves_the_masters_file_as_it_was(patched, tmp_path, monkeypatch):
    """The bytes went straight onto the master's own file: half of the worker's was all that was left of it."""
    mine = tmp_path / "docker_db_connections.json"
    mine.write_text('{"docker_db_connections": ["the master\'s"]}', encoding="utf-8")

    def cut(_remote, local):
        with open(local, "w", encoding="utf-8") as half:
            half.write('{"docker_db')
        raise EOFError("the connection was closed")

    monkeypatch.setattr(patched, "get", cut)
    with pytest.raises(EOFError):
        _pull(tmp_path)

    assert mine.read_text(encoding="utf-8") == '{"docker_db_connections": ["the master\'s"]}'
    assert [path.name for path in tmp_path.iterdir()] == ["docker_db_connections.json"]


def test_a_worker_that_is_down_changes_nothing_here(tmp_path, monkeypatch):
    mine = tmp_path / "docker_db_connections.json"
    mine.write_text("KEEP", encoding="utf-8")

    def down(*_args, **_kwargs):
        raise SystemExit("SSH to the worker timed out")

    monkeypatch.setattr(worker_data, "worker_connect", down)
    with pytest.raises(SystemExit, match="timed out"):
        _pull(tmp_path, all_json=True)

    assert mine.read_text(encoding="utf-8") == "KEEP" and len(list(tmp_path.iterdir())) == 1
