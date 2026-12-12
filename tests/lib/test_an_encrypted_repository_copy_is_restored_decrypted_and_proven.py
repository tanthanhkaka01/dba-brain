"""An encrypted repository copy is restored decrypted, and only when both sets of facts hold (0.37.0).

Why it matters: the operator, 2026-11-10 - *the way back: from the repository to a VM, then
unpack*. A backup kept only as ``.age`` on the repository is worth exactly what can be restored from
it. So ``fetch-decrypted-file`` streams the ``.age`` back, decrypts it on the way with the key it was
encrypted for - an expired key still decrypts - and lays the plaintext down only when the ``.age`` is
the bytes and sha256 measured when it was written AND the plaintext is the plain file's; anything
else leaves nothing under the name. A restore from the repository decrypts the chain this way, and
refuses a file on the repository no offload recorded. Real age (pyrage), fake hosts.
"""

from __future__ import annotations

import hashlib
import io
from types import SimpleNamespace

import pytest

pyrage = pytest.importorskip("pyrage")

from dbabrain.common import repoencrypt  # noqa: E402
from dbabrain.lib import vault_file as V  # noqa: E402

PLAIN = bytes(range(256)) * 500 + b"end"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sealed(recipient: str, data: bytes = PLAIN) -> bytes:
    return pyrage.encrypt(data, [pyrage.x25519.Recipient.from_str(recipient)])


class _Sftp:
    def __init__(self, files=None):
        self.files = dict(files or {})

    def stat(self, path):
        if path not in self.files:
            raise IOError(path)

    def mkdir(self, path):
        pass

    def open(self, path, mode):
        return _Writer(self, path)

    def rename(self, a, b):
        if b in self.files:
            raise IOError("exists")
        self.files[b] = self.files.pop(a)

    def posix_rename(self, a, b):
        self.files[b] = self.files.pop(a)

    def remove(self, path):
        self.files.pop(path, None)


class _Writer:
    def __init__(self, sftp, path):
        self.sftp, self.path, self.data = sftp, path, b""

    def write(self, data):
        self.data += data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.sftp.files[self.path] = self.data


def _fetch(encrypted: bytes, identity, *, target=None, **over):
    target = target if target is not None else _Sftp()
    request = {"source": {"host": "repo"}, "path": "/r/S/base/X_FULL/base.tar.zst.age",
               "size_bytes": len(encrypted), "sha256": _sha(encrypted),
               "target": {"host": "vm"}, "target_path": "/stage/base/X_FULL/base.tar.zst",
               "file_name": "base.tar.zst", "plain_size_bytes": len(PLAIN), "plain_sha256": _sha(PLAIN),
               "identity": identity, "transfer": "sftp", "overwrite": False, "stall_seconds": 300,
               "timeout_seconds": 600, **over}
    answer = repoencrypt.fetch_decrypted_file(
        request, open_reader=lambda _h, _p: io.BytesIO(encrypted),
        open_target=lambda _login: SimpleNamespace(sftp=lambda: target, close=lambda: None))
    return answer, target


def test_the_file_is_laid_down_decrypted_under_its_plain_name():
    identity, recipient = V.new_identity()
    answer, target = _fetch(_sealed(recipient), identity)
    assert answer["restored"] is True and target.files["/stage/base/X_FULL/base.tar.zst"] == PLAIN
    assert not any(p.endswith(".dbabrain_partial") for p in target.files)


def test_an_expired_key_still_restores_what_it_encrypted():
    """Expiry is about encrypting; the restore needs the key the file was encrypted for, however old."""
    identity, recipient = V.new_identity()
    assert _fetch(_sealed(recipient), identity)[0]["restored"]


def test_a_wrong_key_restores_nothing():
    _right, recipient = V.new_identity()
    with pytest.raises(repoencrypt.RepoEncryptError, match="cannot be decrypted"):
        _fetch(_sealed(recipient), V.new_identity()[0])


@pytest.mark.parametrize("identity", ["", None, "AGE-SECRET-KEY-1SHORT"])
def test_no_key_restores_nothing(identity):
    with pytest.raises(repoencrypt.RepoEncryptError, match="identity is required"):
        _fetch(b"x", identity)


def test_a_damaged_age_file_restores_nothing():
    identity, recipient = V.new_identity()
    good = _sealed(recipient)
    bad = good[:-30] + bytes([good[-30] ^ 1]) + good[-29:]
    target = _Sftp()
    with pytest.raises(repoencrypt.RepoEncryptError):
        _fetch(bad, identity, target=target, size_bytes=len(bad), sha256=_sha(bad))
    assert "/stage/base/X_FULL/base.tar.zst" not in target.files


def test_plaintext_other_than_the_backup_wrote_never_takes_the_name():
    identity, recipient = V.new_identity()
    target = _Sftp()
    with pytest.raises(repoencrypt.RepoEncryptError, match="not the plain file's"):
        _fetch(_sealed(recipient, PLAIN + b"!"), identity, target=target,
               size_bytes=len(_sealed(recipient, PLAIN + b"!")))
    assert "/stage/base/X_FULL/base.tar.zst" not in target.files


def test_an_age_file_other_than_the_one_measured_never_takes_the_name():
    identity, recipient = V.new_identity()
    target = _Sftp()
    with pytest.raises(repoencrypt.RepoEncryptError, match="measured when it was written"):
        _fetch(_sealed(recipient), identity, target=target, sha256="0" * 64)
    assert "/stage/base/X_FULL/base.tar.zst" not in target.files


def test_a_file_already_at_the_name_is_left_when_overwrite_is_false():
    identity, recipient = V.new_identity()
    target = _Sftp({"/stage/base/X_FULL/base.tar.zst": b"an earlier one"})
    with pytest.raises(repoencrypt.RepoEncryptError, match="left as it is"):
        _fetch(_sealed(recipient), identity, target=target)
    assert target.files["/stage/base/X_FULL/base.tar.zst"] == b"an earlier one"
    answer, target = _fetch(_sealed(recipient), identity, target=target, overwrite=True)
    assert target.files["/stage/base/X_FULL/base.tar.zst"] == PLAIN


@pytest.mark.parametrize("change, words", [
    ({"file_name": "other.bak"}, "file_name must be the last part"),
    ({"path": "/r/S/base/X_FULL/base.tar.zst"}, "not an age file"),
    ({"overwrite": None}, "overwrite"),
    ({"transfer": None}, "transfer"),
    ({"paths": ["/r/a"]}, "ONE file per command"),
])
def test_a_request_that_does_not_state_one_file_in_full_is_refused(change, words):
    identity, recipient = V.new_identity()
    with pytest.raises(repoencrypt.RepoEncryptError, match=words):
        _fetch(_sealed(recipient), identity, **change)


# --------------------------------------------------------------------------- #
# A restore from the repository decrypts the chain - and refuses a file nobody recorded
# --------------------------------------------------------------------------- #
@pytest.fixture
def staging(monkeypatch, tmp_path):
    from dbabrain.backup_restore import restore_script as R
    from dbabrain.db.repository_encryption_store import RepositoryEncryptionStore

    store = RepositoryEncryptionStore(tmp_path / "store.sqlite")
    calls = []

    def run(command, request, **_k):
        calls.append((command, request))
        if command == "prepare-staging" and "incoming" in request:
            # The target half (0.39.0, 1.355): the staging made, marked and held to the room first.
            return {"space_check": {"checked": True, "ok": True}}
        if command == "prepare-staging":
            # Which files the chain is, read from the repository alone: no target is opened for it.
            assert request["plan_only"] is True
            return {"files": [{"path": p} for p in staging_files]}
        if command == "finish-staging":
            return {"timed": 0, "not_timed": [], "opened_for_engine": True}
        if command == "fetch-decrypted-file":
            return {"target_path": request["target_path"], "plain_size_bytes": request["plain_size_bytes"],
                    "plain_sha256": request["plain_sha256"]}
        raise AssertionError(command)

    staging_files = ["base/X_FULL/base.tar.zst.age", "base/X_FULL/backup_manifest.age"]
    monkeypatch.setattr(R.common_cli, "run", run)
    monkeypatch.setattr("dbabrain.lib.config.load_config", lambda *a, **k: None)
    monkeypatch.setattr(RepositoryEncryptionStore, "from_config", classmethod(lambda cls, _c: store))
    monkeypatch.setattr(R, "_transfer_of", lambda job: "cat")
    identity, recipient = V.new_identity()
    key = store.add_key(server_id="SRC", identity=identity, recipient=recipient, created_at="2026-01-01T00:00:00Z",
                        days=90, passphrase="pw", created_by="t")
    for name in staging_files:
        row = store.record_encrypted(file_id=1, backup_id="B", server_id="SRC", repository_server_id="REPO",
                                     plain_path=f"/r/S/{name[:-4]}", plain_size_bytes=10, plain_sha256="a" * 64,
                                     encrypted_path=f"/r/S/{name}", encrypted_size_bytes=20, encrypted_sha256="b" * 64,
                                     key_id=key["key_id"], age_version="1.2.1", encrypted_at="2026-01-02T00:00:00Z")
        store.mark_proven(row["encrypted_file_id"])
    job = SimpleNamespace(label="R1", target_backup_dir="/stage", server_id="SRC", hash_timeout_seconds=3600,
                          staging_copy_timeout_seconds=86400, staging_stall_seconds=300)
    return SimpleNamespace(R=R, store=store, calls=calls, files=staging_files, job=job, identity=identity)


def _stage(s, monkeypatch, **more):
    monkeypatch.setenv("DBABRAIN_SECRET_KEY", "pw")
    return s.R._stage_decrypted(s.job, {"source_dir": "/r/S"}, source=SimpleNamespace(server_id="REPO"),
                                source_login={"host": "repo"}, target_login={"host": "vm"}, key=None, key_base64=None,
                                **more)


def test_a_chain_of_encrypted_files_is_fetched_decrypted_into_the_same_layout(staging, monkeypatch):
    answer = _stage(staging, monkeypatch)
    assert [c for c, _r in staging.calls][0] == "prepare-staging", "the chain's files, asked of the repository first"
    fetched = [r for c, r in staging.calls if c == "fetch-decrypted-file"]
    assert [r["target_path"] for r in fetched] == ["/stage/base/X_FULL/base.tar.zst", "/stage/base/X_FULL/backup_manifest"]
    assert all(r["identity"] == staging.identity and r["transfer"] == "cat" and r["overwrite"] is True for r in fetched)
    assert answer["files_decrypted"] == 2 and answer["encrypted"] is True
    # What every copy answers with - the restore's COPY_DONE phase reads these three.
    assert answer["copied"] == 2 and answer["bytes_copied"] == 20 and answer["skipped"] == 0


def test_a_file_on_the_repository_no_offload_recorded_refuses_the_restore(staging, monkeypatch):
    staging.files.append("base/X_FULL/stray.age")
    with pytest.raises(staging.R.CopyNotProvenError, match="stray.age"):
        _stage(staging, monkeypatch)
    assert not [c for c, _r in staging.calls if c == "fetch-decrypted-file"]


def test_a_chain_with_no_age_file_goes_the_usual_way(staging, monkeypatch):
    staging.files[:] = ["base/X_FULL/base.tar.zst", "base/X_FULL/backup_manifest"]
    assert _stage(staging, monkeypatch) is None


def test_a_plan_the_restore_already_read_is_not_read_from_the_repository_again(staging, monkeypatch):
    """The transfer reads the chain and its files once (0.38.0) and hands the answer on; walking the
    repository a second time for the same list is a round trip per restore for nothing."""
    plan = {"files": [{"path": path} for path in staging.files]}

    answer = _stage(staging, monkeypatch, plan=plan)

    assert answer["files_decrypted"] == 2
    assert not [r for c, r in staging.calls if c == "prepare-staging" and r.get("plan_only")]


def test_the_staging_is_made_ready_before_the_first_file_and_opened_for_the_engine_after(staging, monkeypatch):
    """0.39.0 (1.355): the encrypted path skipped the staging's preparation - no room checked, no
    marker (its cleanup then kept the folder), the engine's access never opened (a SQL Server
    container reads the staging as its own uid)."""
    answer = _stage(staging, monkeypatch)
    commands = [c for c, _r in staging.calls]
    ready = next(r for c, r in staging.calls if c == "prepare-staging" and "incoming" in r)
    assert commands.index("prepare-staging", 1) < commands.index("fetch-decrypted-file")
    assert ready["target_dir"] == "/stage" and ready["target"] == {"host": "vm"}
    assert ready["incoming"] == [{"path": "base/X_FULL/base.tar.zst", "size_bytes": 10},
                                 {"path": "base/X_FULL/backup_manifest", "size_bytes": 10}], "plain names and bytes"
    finished = next(r for c, r in staging.calls if c == "finish-staging")
    assert commands[-1] == "finish-staging" and finished["open_for_engine"] is True
    assert [f["path"] for f in finished["files"]] == ["base/X_FULL/base.tar.zst", "base/X_FULL/backup_manifest"]
    assert answer["space_check"] == {"checked": True, "ok": True} and answer["opened_for_engine"] is True


# --------------------------------------------------------------------------- #
# decrypt-on-host: the target IS the repository host - age -d runs there, on a real shell
# --------------------------------------------------------------------------- #
import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

WINDOWS_HERE = os.name == "nt"
BASH = (r"C:\Program Files\Git\bin\bash.exe" if WINDOWS_HERE and os.path.exists(r"C:\Program Files\Git\bin\bash.exe")
        else shutil.which("bash"))
needs_bash = pytest.mark.skipif(not BASH, reason="bash runs the host's script")


def _posix(path) -> str:
    text = str(path)
    if WINDOWS_HERE and len(text) > 1 and text[1] == ":":
        return "/" + text[0].lower() + text[2:].replace("\\", "/")
    return text


@pytest.fixture
def host(tmp_path):
    """A 'host' whose commands run in local bash with an `age` that decrypts through pyrage."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    helper = bin_dir / "age_dec.py"
    helper.write_text(
        "import os, sys, pyrage\nfrom pyrage import x25519\nargs = sys.argv[1:]\n"
        "out, inp, i = None, None, 0\n"
        "while i < len(args):\n"
        "    if args[i] == '-d': i += 1\n"
        "    elif args[i] == '-o': out = args[i + 1]; i += 2\n"
        "    else: inp = args[i]; i += 1\n"
        "try:\n    data = pyrage.decrypt(open(inp, 'rb').read(), "
        "[x25519.Identity.from_str(os.environ['AGE_KEY'].strip())])\n"
        "except Exception as e:\n    sys.stderr.write('age: error: ' + str(e)); sys.exit(1)\n"
        "open(out, 'wb').write(data)\n", encoding="utf-8")
    # bash reads the identity file - a /dev/fd path a native Windows Python cannot open - and hands it on.
    (bin_dir / "age").write_text(
        "#!/bin/bash\nargs=()\nwhile [ $# -gt 0 ]; do\n"
        '  if [ "$1" = -i ]; then AGE_KEY=$(cat "$2"); export AGE_KEY; shift 2; continue; fi\n'
        '  args+=("$1"); shift\ndone\n'
        f'exec "{_posix(sys.executable)}" "{_posix(helper)}" "${{args[@]}}"\n',
        encoding="utf-8", newline="\n")
    # Run by bash as a command: on Linux it needs its execute bit (the first CI run on Linux, 0.38.0).
    (bin_dir / "age").chmod(0o755)
    seen = []

    class _Session:
        def run(self, command, *, timeout_seconds=None, stdin=None):
            seen.append({"command": command, "stdin": stdin})
            done = subprocess.run([BASH, "-c", f'export PATH="{_posix(bin_dir)}:$PATH"; {command}'],
                                  input=stdin, capture_output=True, text=True, timeout=120)
            return SimpleNamespace(exit_code=done.returncode, stdout=done.stdout, stderr=done.stderr)

        def close(self):
            pass
    return SimpleNamespace(root=tmp_path, session=_Session(), seen=seen)


def _on_host(host, encrypted: bytes, identity, **over):
    repo = host.root / "repo" / "base" / "X_FULL"
    repo.mkdir(parents=True, exist_ok=True)
    age_file = repo / "base.tar.zst.age"
    age_file.write_bytes(encrypted)
    target = host.root / "drill" / "stage" / "base" / "X_FULL" / "base.tar.zst"
    request = {"host": {"runtime": "linux", "host": "192.0.2.30"}, "path": _posix(age_file),
               "size_bytes": len(encrypted), "sha256": _sha(encrypted), "target_path": _posix(target),
               "file_name": "base.tar.zst", "must_be_under": _posix(host.root / "drill"),
               "plain_size_bytes": len(PLAIN), "plain_sha256": _sha(PLAIN), "identity": identity,
               "overwrite": False, "timeout_seconds": 600, **over}
    answer = repoencrypt.decrypt_on_host(request, open_session=lambda _h: host.session)
    return answer, target


@needs_bash
def test_on_the_host_the_file_is_decrypted_where_it_lies_and_proven(host):
    identity, recipient = V.new_identity()
    answer, target = _on_host(host, _sealed(recipient), identity)
    assert answer["restored"] and target.read_bytes() == PLAIN
    assert not list(target.parent.glob("*.dbabrain_partial"))


@needs_bash
def test_on_the_host_the_key_goes_on_stdin_never_on_the_command_line(host):
    identity, recipient = V.new_identity()
    _on_host(host, _sealed(recipient), identity)
    assert identity not in host.seen[0]["command"] and host.seen[0]["stdin"].strip() == identity


@needs_bash
def test_on_the_host_a_wrong_key_restores_nothing(host):
    _right, recipient = V.new_identity()
    with pytest.raises(repoencrypt.RepoEncryptError, match="cannot be decrypted with this key"):
        _on_host(host, _sealed(recipient), V.new_identity()[0])
    assert not (host.root / "drill").exists() or not any((host.root / "drill").rglob("base.tar.zst*"))


@needs_bash
def test_on_the_host_an_age_file_other_than_measured_is_never_decrypted(host):
    identity, recipient = V.new_identity()
    with pytest.raises(repoencrypt.RepoEncryptError, match="measured when it was encrypted"):
        _on_host(host, _sealed(recipient), identity, sha256="0" * 64)


@needs_bash
def test_on_the_host_plaintext_other_than_the_backup_wrote_never_takes_the_name(host):
    identity, recipient = V.new_identity()
    with pytest.raises(repoencrypt.RepoEncryptError, match="not the plain file's"):
        _on_host(host, _sealed(recipient), identity, plain_sha256="0" * 64)
    assert not any((host.root / "drill").rglob("base.tar.zst*"))


@needs_bash
def test_on_the_host_a_file_at_the_name_is_left_unless_overwrite(host):
    identity, recipient = V.new_identity()
    target = host.root / "drill" / "stage" / "base" / "X_FULL" / "base.tar.zst"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"an earlier one")
    with pytest.raises(repoencrypt.RepoEncryptError, match="left as it is"):
        _on_host(host, _sealed(recipient), identity)
    assert target.read_bytes() == b"an earlier one"
    _on_host(host, _sealed(recipient), identity, overwrite=True)
    assert target.read_bytes() == PLAIN


@pytest.mark.parametrize("change, words", [
    ({"target_path": "/elsewhere/base.tar.zst"}, "not under must_be_under"),
    ({"file_name": "x"}, "file_name must be the last part"),
    ({"identity": ""}, "identity is required"),
    ({"overwrite": "no"}, "overwrite"),
    ({"host": {"runtime": "windows"}}, "Linux host"),
])
def test_on_the_host_a_request_not_in_full_is_refused_before_the_host(change, words):
    request = {"host": {"runtime": "linux", "host": "h"}, "path": "/r/base.tar.zst.age", "size_bytes": 1,
               "sha256": "0" * 64, "target_path": "/d/s/base.tar.zst", "file_name": "base.tar.zst",
               "must_be_under": "/d", "plain_size_bytes": 1, "plain_sha256": "0" * 64,
               "identity": V.new_identity()[0], "overwrite": False, "timeout_seconds": 600, **change}
    with pytest.raises(repoencrypt.RepoEncryptError, match=words):
        repoencrypt.decrypt_on_host(request, open_session=lambda _h: pytest.fail("the host was reached"))


@needs_bash
def test_on_the_host_the_plain_file_already_there_with_its_facts_is_not_decrypted_again(host):
    identity, recipient = V.new_identity()
    _on_host(host, _sealed(recipient), identity)
    seen = len(host.seen)
    answer, target = _on_host(host, _sealed(recipient), identity, overwrite=True)
    assert answer["already_there"] is True and target.read_bytes() == PLAIN and len(host.seen) == seen + 1


@needs_bash
def test_on_the_host_a_plain_file_there_with_other_bytes_is_decrypted_over_when_overwrite(host):
    identity, recipient = V.new_identity()
    _answer, target = _on_host(host, _sealed(recipient), identity)
    target.write_bytes(b"x" * len(PLAIN))
    answer, target = _on_host(host, _sealed(recipient), identity, overwrite=True)
    assert answer["already_there"] is False and target.read_bytes() == PLAIN


def test_each_decrypted_file_is_given_its_backups_time_not_the_decryptions(staging, monkeypatch):
    """0.39.0: a decrypted file was dated by the decryption. A PostgreSQL base backup is dated by its
    manifest, so a point in time before the restore found no full before it - the PIT test on the lab host
    (2026-11-14: decrypted 07:24Z, asked 07:21:15Z, the full of 05:55Z) stopped at "no base backup
    found". Each file now takes its backup's finish from the catalog, as a plain copy keeps its source's."""
    import datetime

    asked = []
    catalog = SimpleNamespace(backup_ended_at_of=lambda ids: asked.append(sorted(ids)) or {1: "2026-11-14T05:55:35Z"})
    monkeypatch.setattr(staging.R, "_record_decrypted", lambda *a, **k: None)  # the run's record is its own test

    _stage(staging, monkeypatch, catalog=catalog)

    finished = next(r for c, r in staging.calls if c == "finish-staging")
    full_end = int(datetime.datetime(2026, 11, 14, 5, 55, 35, tzinfo=datetime.timezone.utc).timestamp())
    assert [f["mtime"] for f in finished["files"]] == [full_end, full_end]
    assert asked == [[1, 1]]


def test_without_a_catalog_a_decrypted_file_keeps_the_decryptions_time_and_the_restore_goes_on(staging, monkeypatch):
    _stage(staging, monkeypatch)

    finished = next(r for c, r in staging.calls if c == "finish-staging")
    assert [f["mtime"] for f in finished["files"]] == [None, None]


# --------------------------------------------------------------------------- #
# A file that is not its backup stops everything, and leaves nothing behind (2026-11-17)
# --------------------------------------------------------------------------- #
# The operator, 2026-11-17: *when a decrypted file's checksum or bytes differ, it stops at once and
# says so - is that tested closely?* It was, file by file; these hold the rest of the answer: the
# chain stops at that file, its partial is gone, and a wrong byte count alone is enough.

def _no_partial(target) -> bool:
    from dbabrain.common import filecopy

    return not any(path.endswith(filecopy.PARTIAL_SUFFIX) for path in target.files)


@pytest.mark.parametrize("case", ["plaintext differs", "age differs", "damaged"])
def test_a_file_that_fails_its_facts_leaves_no_partial_behind(case):
    identity, recipient = V.new_identity()
    target = _Sftp()
    sealed = _sealed(recipient)
    over = {"plaintext differs": {"plain_sha256": "0" * 64},
            "age differs": {"sha256": "0" * 64},
            "damaged": {}}[case]
    data = sealed if case != "damaged" else sealed[:-30] + bytes([sealed[-30] ^ 1]) + sealed[-29:]
    with pytest.raises(repoencrypt.RepoEncryptError):
        _fetch(data, identity, target=target, size_bytes=len(data), sha256=over.get("sha256", _sha(data)),
               **{k: v for k, v in over.items() if k != "sha256"})
    assert "/stage/base/X_FULL/base.tar.zst" not in target.files
    assert _no_partial(target), f"a partial was left on the target: {sorted(target.files)}"


def test_the_right_hash_with_the_wrong_byte_count_is_refused_for_the_plaintext():
    """sha256 alone is not the check: the plain file's size is held as well."""
    identity, recipient = V.new_identity()
    target = _Sftp()
    with pytest.raises(repoencrypt.RepoEncryptError, match=f"decrypts to {len(PLAIN)} bytes"):
        _fetch(_sealed(recipient), identity, target=target, plain_size_bytes=len(PLAIN) + 1)
    assert "/stage/base/X_FULL/base.tar.zst" not in target.files and _no_partial(target)


def test_the_right_hash_with_the_wrong_byte_count_is_refused_for_the_age_file():
    identity, recipient = V.new_identity()
    sealed = _sealed(recipient)
    target = _Sftp()
    with pytest.raises(repoencrypt.RepoEncryptError, match=f"encrypted file is {len(sealed)} bytes"):
        _fetch(sealed, identity, target=target, size_bytes=len(sealed) - 1)
    assert "/stage/base/X_FULL/base.tar.zst" not in target.files and _no_partial(target)


def test_a_chain_stops_at_the_first_file_that_fails_and_nothing_after_it_runs(staging, monkeypatch):
    """The second file is never fetched, the staging is never finished (nor opened for the engine)
    and nothing is recorded as decrypted: the error is the restore's, raised from step 2."""
    from dbabrain.lib.common_cli import CommonCliError

    answering = staging.R.common_cli.run

    def run(command, request, **k):
        if command == "fetch-decrypted-file":
            staging.calls.append((command, request))
            raise CommonCliError(f"{request['path']}: not restored - it decrypts to 9 bytes / {'1' * 64}, "
                                 f"not the plain file's 10 / {'a' * 64}.")
        return answering(command, request, **k)

    monkeypatch.setattr(staging.R.common_cli, "run", run)
    recorded = []
    monkeypatch.setattr(staging.R, "_record_decrypted", lambda *a, **k: recorded.append(1))

    with pytest.raises(CommonCliError, match="not the plain file's"):
        _stage(staging, monkeypatch)

    fetched = [r["path"] for c, r in staging.calls if c == "fetch-decrypted-file"]
    assert fetched == ["/r/S/base/X_FULL/base.tar.zst.age"], "a file after the one that failed was fetched"
    assert not [c for c, _r in staging.calls if c == "finish-staging"]
    assert recorded == []


def test_a_fetch_that_reads_past_its_timeout_is_stopped_and_named(monkeypatch):
    """1.518: the request's timeout_seconds is held, not only accepted - a read that keeps moving, however
    slowly, stops at it; the refusal says so, not that the key does not open the file, and nothing takes the
    name."""
    clock = iter([0.0] + [10_000.0] * 1000)
    monkeypatch.setattr(repoencrypt.time, "monotonic", lambda: next(clock))
    identity, recipient = V.new_identity()
    target = _Sftp()
    with pytest.raises(repoencrypt.RepoEncryptError, match=r"longer than its timeout_seconds \(600\)"):
        _fetch(_sealed(recipient), identity, target=target)
    assert "/stage/base/X_FULL/base.tar.zst" not in target.files and _no_partial(target)


@pytest.mark.parametrize("limit", [None, 9, "600"])
def test_a_fetch_states_how_long_it_may_take(limit):
    identity, recipient = V.new_identity()
    with pytest.raises(repoencrypt.RepoEncryptError, match="timeout_seconds is required"):
        _fetch(_sealed(recipient), identity, timeout_seconds=limit)
