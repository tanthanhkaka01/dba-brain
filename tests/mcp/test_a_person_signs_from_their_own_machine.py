"""The person's half of a signed call is a private key on their own machine, and everything rests on it staying there.

The node believes a signature and nothing else, so whoever holds this key is the person. These tests hold what the
folder may be (never one a deploy or a commit copies), what lies in it (nothing plain), that a key once made is never
written over or deleted, that exactly one key signs at every moment - a rotation cut off half way included - and that a
nonce never comes twice, whatever the clock or another process does. A machine that has no dbabrain node runs it all.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

pytest.importorskip("mcp.server")   # the SDK's extra: the core install holds neither it nor anyio

import anyio  # noqa: E402

from dbabrain.lib import secret_text, signed_intent  # noqa: E402
from dbabrain.lib.file_lock import FileLock  # noqa: E402
from dbabrain.mcp import signer  # noqa: E402
from tests.mcp.signer_case import PASSPHRASE, REQUEST, TOKEN, folder, made, run  # noqa: E402, F401 - folder is a fixture

ROOT = Path(__file__).resolve().parents[2]
NEXT = json.dumps({"expires_at": None})


def everything_on_disk(place: Path) -> bytes:
    return b"\n".join(path.read_bytes() for path in place.rglob("*") if path.is_file())


# ----------------------------------------------------------------- signer-init
def test_init_answers_the_request_the_nodes_admin_runs(folder, capsys):
    code, answer = run(capsys, "signer-init", json.dumps(REQUEST), "--signer", str(folder))
    assert code == 0 and answer["success"] is True
    assert answer["signing_key_add"] == {"user_id": "a_person", "public_key": answer["public_key"],
                                         "label": "their laptop", "permission": "full_access", "expires_at": None}
    assert answer["fingerprint"] == signed_intent.fingerprint(answer["public_key"])


def test_the_private_key_is_in_no_answer_and_nothing_secret_lies_plain_on_disk(folder, capsys):
    one = made(folder)
    private = one.private_key_of(one.signing_key())
    _code, shown = run(capsys, "signer-show", "--signer", str(folder))
    _code, rotated = run(capsys, "signer-rotate", NEXT, "--signer", str(folder))
    secrets = [*one.held().private_keys.values(), private, TOKEN, PASSPHRASE]
    assert len(set(secrets)) == 4, "both private keys, the token and the passphrase"
    disk, said = everything_on_disk(folder), json.dumps([shown, rotated])
    for secret in secrets:
        bare = secret.removeprefix("ed25519:")
        assert bare.encode() not in disk
        assert bare not in said
        assert bare not in repr(one.held())


def test_a_folder_that_holds_a_signer_is_never_written_over(folder, capsys):
    made(folder)
    before = everything_on_disk(folder)
    code, answer = run(capsys, "signer-init", json.dumps(REQUEST), "--signer", str(folder))
    assert code == 1 and "never overwritten" in answer["error"]
    assert everything_on_disk(folder) == before


@pytest.mark.parametrize("left", [signer.SETTINGS_FILE, signer.SEALED_FILE, signer.NONCE_FILE])
def test_one_file_of_a_signer_is_enough_to_refuse_the_folder(folder, left):
    folder.mkdir()
    (folder / left).write_text("{}", encoding="utf-8")
    with pytest.raises(signer.SignerError, match="never overwritten"):
        signer.init(folder, REQUEST)


@pytest.mark.parametrize("field", signer.INIT_FIELDS)
def test_every_field_is_stated_and_none_is_filled_in(folder, field):
    with pytest.raises(signer.SignerError, match=f"missing {field}"):
        signer.init(folder, {name: value for name, value in REQUEST.items() if name != field})
    assert not folder.exists()


@pytest.mark.parametrize("wrong", [
    {"server": "http://mcp.example.test"}, {"node_id": "the-node"}, {"node_id": REQUEST["node_id"].upper()},
    {"user_id": " "}, {"label": ""}, {"deadline_seconds": 0}, {"timeout_seconds": True}, {"lock_wait_seconds": 3601},
    {"deadline_seconds": "60"}, {"another": 1}, {"expires_at": "2020-01-01T00:00:00Z"}, {"expires_at": "2099-01-01"},
    {"expires_at": ""}, {"expires_at": 4070908800}])
def test_a_field_of_another_kind_is_refused_and_nothing_is_made(folder, wrong):
    with pytest.raises(signer.SignerError):
        signer.init(folder, {**REQUEST, **wrong})
    assert not folder.exists()


def test_a_request_that_is_no_json_is_told_apart_from_a_refusal(folder, capsys):
    code, answer = run(capsys, "signer-init", "{not json", "--signer", str(folder))
    assert code == 2 and answer["success"] is False


# ----------------------------------------------------------------- the folder
def test_no_folder_named_is_refused_naming_both_ways(folder, capsys):
    code, answer = run(capsys, "signer-show")
    assert code == 1 and "--signer" in answer["error"] and "DBABRAIN_SIGNER_HOME" in answer["error"]


def test_the_environment_may_name_the_folder(folder, capsys, monkeypatch):
    made(folder)
    monkeypatch.setenv("DBABRAIN_SIGNER_HOME", str(folder))
    code, answer = run(capsys, "signer-show")
    assert code == 0 and answer["signer"] == str(folder)


def test_a_folder_in_a_git_work_tree_is_refused(folder, capsys):
    (folder.parent / ".git").mkdir()
    code, answer = run(capsys, "signer-init", json.dumps(REQUEST), "--signer", str(folder))
    assert code == 1 and "git work tree" in answer["error"] and not folder.exists()


@pytest.mark.parametrize("marks", [("data/", "config.json"), ("data/config_catalog.json",)])
def test_a_folder_in_a_tool_root_is_refused(folder, capsys, marks):
    for mark in marks:
        path = folder.parent / mark
        if mark.endswith("/"):
            path.mkdir()
        else:
            path.parent.mkdir(exist_ok=True)
            path.write_text("{}", encoding="utf-8")
    code, answer = run(capsys, "signer-init", json.dumps(REQUEST), "--signer", str(folder))
    assert code == 1 and "tool root" in answer["error"] and not folder.exists()


def test_a_signer_moved_into_a_repository_is_refused_at_every_command(folder, capsys):
    made(folder)
    (folder.parent / ".git").mkdir()
    for argv in (["signer-show"], ["signer-login"], ["signer-rotate", NEXT], ["signer-rotate", "--activate"]):
        code, answer = run(capsys, *argv, "--signer", str(folder))
        assert code == 1 and "git work tree" in answer["error"], argv


def test_without_the_passphrase_nothing_is_made(folder, monkeypatch):
    monkeypatch.delenv(secret_text.SECRET_KEY_ENV_VAR)
    with pytest.raises(signer.SignerError, match="never on a command line and never in Claude's configuration"):
        signer.init(folder, REQUEST)
    assert not folder.exists()


def test_a_worker_never_holds_a_private_key(folder, monkeypatch):
    from dbabrain.lib import secret_broker

    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, secret_broker.BROKER_KEY)
    with pytest.raises(signer.SignerError, match="a node never holds a private key"):
        signer.init(folder, REQUEST)


def test_another_passphrase_opens_nothing_and_is_not_repeated(folder, capsys, monkeypatch):
    made(folder)
    monkeypatch.setenv(secret_text.SECRET_KEY_ENV_VAR, "another passphrase")
    code, answer = run(capsys, "signer-show", "--signer", str(folder))
    assert code == 1 and "not the passphrase" in answer["error"] and "another passphrase" not in answer["error"]


def test_it_runs_where_there_is_no_node_and_brings_in_no_store(folder):
    script = textwrap.dedent("""
        import json, sys
        from dbabrain.mcp import cli
        code = cli.main(["signer-init", sys.argv[1], "--signer", sys.argv[2]])
        store = [name for name in sys.modules if name.startswith("dbabrain.db") or name in ("pg8000", "sqlite3")]
        print(json.dumps(store))
        sys.exit(code)""")
    env = {name: value for name, value in os.environ.items() if not name.startswith("DBABRAIN_")}
    env |= {secret_text.SECRET_KEY_ENV_VAR: PASSPHRASE, "PYTHONPATH": str(ROOT)}
    done = subprocess.run([sys.executable, "-c", script, json.dumps(REQUEST), str(folder)], cwd=folder.parent, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().splitlines()[-1] == "[]"


# ----------------------------------------------------------------- the nonce
def test_a_clock_set_back_never_repeats_a_nonce(folder, monkeypatch):
    one = made(folder)
    key = one.signing_key()
    first = one.take_nonce(key)
    assert abs(first // 1000 - time.time() * 1000) < 60_000
    monkeypatch.setattr(signer.time, "time", lambda: 1_000_000.0)
    assert [one.take_nonce(key), one.take_nonce(key)] == [first + 1, first + 2]


def test_a_nonce_is_on_disk_before_it_is_answered(folder):
    one = made(folder)
    nonce = one.take_nonce(one.signing_key())
    assert signer.Signer(folder).last_nonce(one.signing_key()) == nonce


@pytest.mark.parametrize("text", [None, "", "{}", '{"last_nonce": 5}', '{"last_nonce": {}}'])
def test_a_nonce_file_gone_or_damaged_is_refused_and_not_begun_again(folder, text):
    one = made(folder)
    if text is None:
        one.nonce_path.rename(one.nonce_path.with_suffix(".moved"))
    else:
        one.nonce_path.write_text(text, encoding="utf-8")
    with pytest.raises(signer.SignerError, match="Nothing was signed"):
        one.take_nonce(one.signing_key())


def test_two_processes_never_take_one_nonce_twice(folder):
    made(folder, lock_wait_seconds=60)
    script = textwrap.dedent("""
        import sys, anyio
        from pathlib import Path
        from dbabrain.mcp import signer
        async def main():
            one = signer.Signer(Path(sys.argv[1]))
            for _ in range(25):
                async with one.one_at_a_time():
                    print(one.take_nonce(one.signing_key()))
        anyio.run(main)""")
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    both = [subprocess.Popen([sys.executable, "-c", script, str(folder)], env=env, stdout=subprocess.PIPE, text=True)
            for _ in range(2)]
    taken = [[int(line) for line in process.communicate(timeout=120)[0].split()] for process in both]
    assert [process.returncode for process in both] == [0, 0]
    assert all(one == sorted(one) and len(one) == 25 for one in taken)
    assert len(set(taken[0] + taken[1])) == 50


def test_a_process_that_dies_gives_the_lock_back(folder):
    one = made(folder)
    script = textwrap.dedent("""
        import os, sys
        from dbabrain.lib.file_lock import FileLock
        lock = FileLock(sys.argv[1], wait=False)
        lock.__enter__()
        print("held", flush=True)
        sys.stdin.read()""")
    process = subprocess.Popen([sys.executable, "-c", script, str(one.nonce_path)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": str(ROOT)})
    try:
        assert process.stdout.readline().strip() == "held"

        async def taken():
            async with one.one_at_a_time():
                return True

        with pytest.raises(signer.SignerError, match="still running after 1 s"):
            anyio.run(taken)
    finally:
        process.kill()
        process.communicate(timeout=30)
    assert anyio.run(taken) is True


# ----------------------------------------------------------------- signer-rotate
def test_a_rotated_key_signs_only_once_it_is_taken_into_use(folder, capsys):
    old = made(folder).signing_key()
    code, answer = run(capsys, "signer-rotate", '{"expires_at": "2099-06-30T00:00:00Z"}', "--signer", str(folder))
    assert code == 0 and answer["status"] == "pending"
    asked = answer["signing_key_rotate"]
    assert set(asked) == {"signing_key_id", "public_key", "expires_at"}
    assert asked["public_key"] == answer["public_key"] != old.public_key
    assert asked["expires_at"] == "2099-06-30T00:00:00Z"
    assert "signing-key-list --user a_person" in asked["signing_key_id"], "the one value only the node knows"
    assert signer.Signer(folder).signing_key() == old, "the old key goes on signing"

    code, now = run(capsys, "signer-rotate", "--activate", "--signer", str(folder))
    assert code == 0 and (now["public_key"], now["status"]) == (answer["public_key"], "signing")
    assert now["rotated"]["public_key"] == old.public_key and now["rotated"]["rotated_at"]


def test_the_requests_are_the_ones_the_nodes_commands_take(folder, capsys):
    from dbabrain.mcp import users_cli

    _code, first = run(capsys, "signer-init", json.dumps(REQUEST), "--signer", str(folder))
    assert tuple(first["signing_key_add"]) == users_cli.SIGNING_KEY_FIELDS
    _code, following = run(capsys, "signer-rotate", NEXT, "--signer", str(folder))
    assert tuple(following["signing_key_rotate"]) == users_cli.SIGNING_KEY_ROTATE_FIELDS


def test_in_an_expired_keys_place_the_new_one_is_added_for_a_node_rotates_only_a_live_key(folder, capsys, monkeypatch):
    made(folder, expires_at="2099-06-30T00:00:00Z")
    monkeypatch.setattr(signer.time, "time", lambda: 4_086_547_200.0)
    code, answer = run(capsys, "signer-rotate", NEXT, "--signer", str(folder))
    assert code == 0 and "signing_key_rotate" not in answer
    assert answer["signing_key_add"] == {"user_id": "a_person", "public_key": answer["public_key"],
                                         "label": "their laptop", "permission": "full_access", "expires_at": None}
    code, now = run(capsys, "signer-rotate", "--activate", "--signer", str(folder))
    assert code == 0 and now["expired"] is False and now["rotated"]["expired"] is True


def test_the_old_key_is_kept_marked_and_never_deleted(folder):
    one = made(folder)
    old = one.signing_key()
    private = one.private_key_of(old)
    for _ in range(2):
        anyio.run(signer.rotate, one, {"expires_at": None})
        anyio.run(signer.activate, one)
    keys = one.keys()
    assert [key.status for key in keys] == ["rotated", "rotated", "signing"]
    assert keys[0].public_key == old.public_key and all(key.rotated_at for key in keys[:2])
    assert signer.Signer(folder).held().private_keys[old.public_key] == private


def test_each_key_has_its_own_last_nonce(folder, capsys):
    one = made(folder)
    old = one.signing_key()
    spent = one.take_nonce(old)
    anyio.run(signer.rotate, one, {"expires_at": None})
    assert one.last_nonce(one.pending_key()) == 0
    anyio.run(signer.activate, one)
    fresh = one.take_nonce(one.signing_key())
    assert one.last_nonce(old) == spent
    _code, shown = run(capsys, "signer-show", "--signer", str(folder))
    assert [key["last_nonce"] for key in shown["keys"]] == [spent, fresh] and shown["last_nonce"] == fresh


def test_a_second_rotation_waits_for_the_first_and_show_gives_its_request_again(folder, capsys):
    one = made(folder)
    anyio.run(signer.rotate, one, {"expires_at": None})
    before = one.keys()
    code, answer = run(capsys, "signer-rotate", NEXT, "--signer", str(folder))
    assert code == 1 and "waiting already" in answer["error"] and one.keys() == before
    _code, shown = run(capsys, "signer-show", "--signer", str(folder))
    assert shown["signing_key_rotate"]["public_key"] == one.pending_key().public_key


def test_nothing_to_take_into_use_is_said_and_changes_nothing(folder, capsys):
    one = made(folder)
    before = one.keys()
    code, answer = run(capsys, "signer-rotate", "--activate", "--signer", str(folder))
    assert code == 1 and "no key is waiting" in answer["error"] and one.keys() == before


@pytest.mark.parametrize("request_", [{}, {"expires_at": None, "label": "x"}, {"expires_at": "2020-01-01T00:00:00Z"}])
def test_a_rotation_states_when_the_new_key_ends(folder, request_):
    one = made(folder)
    with pytest.raises(signer.SignerError):
        anyio.run(signer.rotate, one, request_)
    assert len(one.keys()) == 1


@pytest.mark.parametrize("step", ["before", "after"])
def test_a_machine_that_dies_while_the_new_key_is_taken_into_use_is_left_with_one_signing_key(folder, monkeypatch, step):
    """The step is one file replaced whole, so there are two moments to die at: before the replace and after it."""
    one = made(folder)
    old = one.signing_key()
    anyio.run(signer.rotate, one, {"expires_at": None})
    new = one.pending_key()
    replaced = os.replace

    def dies(source, target):
        if step == "after":
            replaced(source, target)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", dies)
        with pytest.raises((KeyboardInterrupt, BaseExceptionGroup)):
            anyio.run(signer.activate, one)
    after = signer.Signer(folder)
    assert [key.status for key in after.keys()].count("signing") == 1
    assert after.signing_key().public_key == (old if step == "before" else new).public_key
    assert after.private_key_of(after.signing_key()) and after.take_nonce(after.signing_key())
    if step == "before":
        anyio.run(signer.activate, after)
        assert after.signing_key().public_key == new.public_key


@pytest.mark.parametrize("nth", [1, 2, 3])
def test_a_rotation_cut_off_at_any_write_leaves_the_old_key_signing(folder, monkeypatch, nth):
    one = made(folder)
    old, replaced, writes = one.signing_key(), os.replace, []

    def dies(source, target):
        writes.append(target)
        if len(writes) == nth:
            raise KeyboardInterrupt
        replaced(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", dies)
        with pytest.raises((KeyboardInterrupt, BaseExceptionGroup)):
            anyio.run(signer.rotate, one, {"expires_at": None})
    after = signer.Signer(folder)
    assert after.signing_key() == old and after.pending_key() is None
    anyio.run(signer.rotate, after, {"expires_at": None})
    assert anyio.run(signer.activate, after)["status"] == "signing"


def test_neither_step_runs_while_a_call_is_being_signed(folder):
    one = made(folder)
    anyio.run(signer.rotate, one, {"expires_at": None})
    with FileLock(one.nonce_path, wait=False), pytest.raises(signer.SignerError, match="still running"):
        anyio.run(signer.activate, one)
    assert one.pending_key() is not None


@pytest.mark.parametrize("statuses", [["rotated"], ["signing", "signing"], ["signing", "pending", "pending"], ["live"]])
def test_a_settings_file_that_does_not_name_one_signing_key_is_refused(folder, statuses):
    made(folder)
    path = folder / signer.SETTINGS_FILE
    settings = json.loads(path.read_text(encoding="utf-8"))
    settings["keys"] = [{**settings["keys"][0], "public_key": signed_intent.new_key_pair()[1], "status": status}
                        for status in statuses]
    path.write_text(json.dumps(settings), encoding="utf-8")
    with pytest.raises(signer.SignerError, match="exactly one key"):
        signer.Signer(folder)


# ----------------------------------------------------------------- signer-show
def test_show_says_when_the_key_has_expired(folder, capsys, monkeypatch):
    made(folder, expires_at="2099-06-30T00:00:00Z")
    _code, shown = run(capsys, "signer-show", "--signer", str(folder))
    assert shown["expired"] is False and shown["signed_in"] is True and "note" not in shown
    monkeypatch.setattr(signer.time, "time", lambda: 4_086_547_200.0)
    _code, shown = run(capsys, "signer-show", "--signer", str(folder))
    assert shown["expired"] is True and "expired at 2099-06-30T00:00:00Z" in shown["note"]
    assert "signer-rotate" in shown["note"]


def test_show_on_a_signer_nobody_signed_in(folder, capsys):
    made(folder, signed_in=False)
    code, shown = run(capsys, "signer-show", "--signer", str(folder))
    assert code == 0 and (shown["signed_in"], shown["client_id"], shown["last_nonce"]) == (False, None, 0)
