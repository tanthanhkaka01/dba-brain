"""`control rotate-passphrase` moves every store the passphrase opens, on every node, or stops (1.0.0, 1.411; 2.8.0.3).

Without `--apply` it only reads: the master's store, each node's store and every active envelope must open, or nothing
happens. With it every node's container stops first - no job runs on a store that changes under it, and the node that
schedules stops last, so that none takes its place - then the runtime store's envelopes move in one transaction, then each
node's and the master's secret stores, and the containers start and are unlocked with the NEW passphrase last.

The nodes read one runtime store. A node left out would go on with the old passphrase and open nothing there: backups stop
at the first certificate, and nobody sees it was the passphrase. And a run that stops half way leaves some parts on each
passphrase, containers down: until 2.8 the command refused to run again there. Now it goes on.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path

import pytest

from dbabrain.control import passphrase_rotation as R
from dbabrain.lib import secret_text

OLD, NEW = "old pass", "new pass"
FAST = functools.partial(secret_text.encrypt_secret_text, iterations=1000)
A = R.RotatedNode("node-a", "192.0.2.10", "dev", 22, "/opt/dbabrain", "dbabrain", "SSH_A")
B = R.RotatedNode("node-b", "192.0.2.10", "dev", 22, "/opt/dbabrain_b", "dbabrain_b", "SSH_A")


class LostConnection(Exception):
    pass


class _Estate:
    """A master, two nodes on one runtime store, and what was done to them, in order."""

    def __init__(self, data: Path):
        self.data = data
        self.runtime_key = OLD
        self.unopened: list[int] = []
        self.stores = {node.remote_dir: json.dumps(FAST({"W": node.node_id, "X": "3"}, OLD)) for node in (A, B)}
        self.running = {"/opt/dbabrain": True, "/opt/dbabrain_b": True}
        self.unlocked = {"dbabrain": OLD, "dbabrain_b": OLD}
        self.did: list[str] = []
        self.break_at: tuple[int, bool] | None = None     # (which change, after it took effect)
        self.changes = 0

    def change(self, what: str, do) -> None:
        self.changes += 1
        broken = self.break_at is not None and self.break_at[0] == self.changes
        if broken and not self.break_at[1]:
            raise LostConnection(what)
        self.did.append(what)
        do()
        if broken:
            raise LostConnection(what)

    def nothing_runs(self, what: str) -> None:
        assert not any(self.running.values()), f"{what} while a container runs: {self.running}"

    def opens_with(self, key: str) -> bool:
        try:
            secret_text.load_secret_text(self.data, key=key)
            for text in self.stores.values():
                secret_text.decrypt_secret_text(json.loads(text), key)
        except Exception:  # noqa: BLE001 - any refusal is "does not open"
            return False
        return self.runtime_key == key


class _Client:
    def __init__(self, estate: _Estate):
        self.estate = estate
        self.closed = False

    def get(self, remote, local):
        Path(local).write_text(self.estate.stores[remote.split("/data/")[0]], encoding="utf-8")

    def put_bytes(self, content, remote):
        folder = remote.split("/data/")[0]
        self.estate.nothing_runs(f"the store of {folder} written")
        self.estate.change(f"write {folder}", lambda: self.estate.stores.update({folder: content.decode("utf-8")}))

    def close(self):
        self.closed = True


@pytest.fixture
def estate(tmp_path, monkeypatch):
    from dbabrain.db import passphrase_rotation as P

    data = tmp_path / "data"
    data.mkdir()
    (data / "encrypted_secret_text.json").write_text(json.dumps(FAST({"M": "1", "SSH_A": "pw"}, OLD)), encoding="utf-8")
    estate = _Estate(data)
    estate.logins, estate.clients = [], []

    def connect(host, user, password, port, *, remote_dir, passphrase):
        estate.logins.append((host, user, password, port, remote_dir))
        estate.clients.append(_Client(estate))
        return estate.clients[-1]

    def ssh(_client, command, **_kw):
        folder, verb = command.split("cd ")[1].split(" && docker compose ")
        up = verb.startswith("up")
        estate.change(f"{'start' if up else 'stop'} {folder}", lambda: estate.running.update({folder: up}))
        return 0

    def unlock(_client, *, container, secret_key, force, say):
        folder = f"/opt/{container}"
        assert estate.running[folder], "a container that is down is handed nothing"
        try:
            secret_text.decrypt_secret_text(json.loads(estate.stores[folder]), secret_key)
        except Exception:  # noqa: BLE001 - what the daemon answers to a passphrase that does not open its store
            return 1
        estate.change(f"unlock {container}", lambda: estate.unlocked.update({container: secret_key}))
        return 0

    def plan(_target, *, old_passphrase):
        refused = list(estate.unopened) if old_passphrase == estate.runtime_key else [1, 2]
        return {"repository_keys": {"active": 2, "retired": 0, "not_opening": refused}}

    def reseal(_target, *, old_passphrase, new_passphrase, reason):
        estate.nothing_runs("the runtime store re-sealed")
        assert old_passphrase == estate.runtime_key
        estate.change("re-seal", lambda: setattr(estate, "runtime_key", new_passphrase))
        return {"repository_keys": [{"old_id": 1, "new_id": 3}]}

    def rekey_master(path, *, old_key, new_key):
        estate.nothing_runs("the master's store written")
        estate.change("write master", lambda: real_rekey(path, old_key=old_key, new_key=new_key))
        return 2

    real_rekey = secret_text.rekey_secret_text_file
    monkeypatch.setattr(secret_text, "encrypt_secret_text", FAST)
    monkeypatch.setattr(secret_text, "rekey_secret_text_file", rekey_master)
    monkeypatch.setattr(R, "worker_connect", connect)
    monkeypatch.setattr(R, "ssh_run", ssh)
    monkeypatch.setattr(R, "_store_target", lambda _path, key: secret_text.load_secret_text(data, key=key))
    monkeypatch.setattr(R, "_who_schedules", lambda _target: "node-a")
    monkeypatch.setattr(R._support, "worker_key_login", lambda _host: ("", ""))
    monkeypatch.setattr(R._support, "_STORE_KEY", [])
    monkeypatch.setattr(R.worker_unlock, "unlock_worker", unlock)
    monkeypatch.setattr(P, "plan", plan)
    monkeypatch.setattr(P, "reseal_all", reseal)
    return estate


def _rotate(estate, nodes=(A, B), **kw):
    said: list[str] = []
    kw.setdefault("say", said.append)
    estate.said = said
    return R.rotate_passphrase(nodes, **{"old_key": OLD, "new_key": NEW, "data_dir": estate.data, **kw})


ALL = ["stop /opt/dbabrain_b", "stop /opt/dbabrain", "re-seal", "write /opt/dbabrain_b", "write /opt/dbabrain",
       "write master", "start /opt/dbabrain", "unlock dbabrain", "start /opt/dbabrain_b", "unlock dbabrain_b"]


def test_a_plan_reads_everything_and_changes_nothing(estate):
    before = dict(estate.stores), (estate.data / "encrypted_secret_text.json").read_bytes()

    assert _rotate(estate) == 0

    assert estate.did == [] and (dict(estate.stores), (estate.data / "encrypted_secret_text.json").read_bytes()) == before
    plan = estate.said[-1]
    assert "stop node-b (dbabrain_b), node-a (dbabrain), in that order - no schedule and no console" in plan
    assert "seal with the new passphrase: master, runtime store, node-a, node-b" in plan


def test_every_node_stops_the_one_that_schedules_last_and_all_of_them_start_on_the_new_passphrase(estate):
    assert _rotate(estate, apply=True) == 0

    assert estate.did == ALL
    assert estate.opens_with(NEW) and not estate.opens_with(OLD)
    assert estate.unlocked == {"dbabrain": NEW, "dbabrain_b": NEW} and all(estate.running.values())
    assert all(client.closed for client in estate.clients)


def test_each_nodes_secrets_stay_its_own(estate):
    """The two stores differ: a node's tree identity is only in its own. One store sent to both would lock one out."""
    _rotate(estate, apply=True)

    held = {folder: secret_text.decrypt_secret_text(json.loads(text), NEW)["W"] for folder, text in estate.stores.items()}
    assert held == {"/opt/dbabrain": "node-a", "/opt/dbabrain_b": "node-b"}


@pytest.mark.parametrize("took_effect", [False, True], ids=["before-it", "after-it"])
@pytest.mark.parametrize("change", range(1, len(ALL) + 1), ids=[what.replace("/opt/", "") for what in ALL])
def test_stopped_at_any_step_the_same_command_goes_on_and_ends_the_same(estate, change, took_effect):
    """The connection lost before a step, or after it was done and before it was answered: no part is moved twice, none
    is left on the old passphrase, and no node is left down."""
    estate.break_at = (change, took_effect)
    with pytest.raises(LostConnection):
        _rotate(estate, apply=True)
    assert "The same command run again reads each part and goes on from there." in estate.said[-1]
    estate.break_at = None

    assert _rotate(estate, apply=True) == 0

    assert estate.opens_with(NEW)
    assert estate.unlocked == {"dbabrain": NEW, "dbabrain_b": NEW} and all(estate.running.values())
    for once in ("re-seal", "write /opt/dbabrain", "write /opt/dbabrain_b", "write master"):
        assert estate.did.count(once) == 1, once


def test_a_stop_says_which_passphrase_opens_each_part(estate):
    estate.break_at = (5, False)     # node-a's own store, after node-b's
    with pytest.raises(LostConnection):
        _rotate(estate, apply=True)

    assert "STOPPED at step 4. seal node node-a's secret store" in estate.said[-2]
    assert "master: the old passphrase; runtime store: the new passphrase; node-a: the old passphrase; " \
           "node-b: the new passphrase" in estate.said[-1]


def test_a_row_that_opens_with_neither_stops_the_run_before_any_node_is_touched(estate):
    estate.unopened = [7]

    with pytest.raises(R.RotationRefused, match=r"\[7\].*nothing was changed"):
        _rotate(estate, apply=True)
    assert estate.did == []


@pytest.mark.parametrize("whose", ["master", "node-b"])
def test_a_store_that_opens_with_neither_passphrase_stops_the_run_and_is_named(estate, whose):
    other = json.dumps(FAST({"Z": "1"}, "a third one"))
    if whose == "master":
        (estate.data / "encrypted_secret_text.json").write_text(other, encoding="utf-8")
    else:
        estate.stores["/opt/dbabrain_b"] = other

    with pytest.raises(R.RotationRefused, match=f"{whose}.*neither the old passphrase nor the new one - nothing was changed"):
        _rotate(estate, apply=True)
    assert estate.did == [] and all(client.closed for client in estate.clients)


def test_a_node_with_no_password_is_named_before_anything_changes(estate):
    from dataclasses import replace

    with pytest.raises(R.RotationRefused, match="node node-b: no SSH password .* holds no SSH_B"):
        _rotate(estate, nodes=(A, replace(B, password_ref="SSH_B")), apply=True)
    assert estate.did == []


def test_each_node_is_logged_into_as_itself(estate):
    from dataclasses import replace

    _rotate(estate, nodes=(A, replace(B, host="192.0.2.20", user="ops", port=2222)))

    assert estate.logins == [("192.0.2.10", "dev", "pw", 22, "/opt/dbabrain"),
                             ("192.0.2.20", "ops", "pw", 2222, "/opt/dbabrain_b")]


def test_a_node_that_refuses_the_new_passphrase_fails_the_run(estate, monkeypatch):
    monkeypatch.setattr(R.worker_unlock, "unlock_worker", lambda _c, **_kw: 1)

    with pytest.raises(R.RotationRefused, match="node node-a did not accept the new passphrase"):
        _rotate(estate, apply=True)


def test_one_node_alone_is_changed_without_asking_who_schedules(estate, monkeypatch):
    monkeypatch.setattr(R, "_who_schedules", lambda _target: pytest.fail("one node needs no order"))
    estate.running["/opt/dbabrain_b"] = False     # not one of this estate's nodes

    assert _rotate(estate, nodes=(A,), apply=True) == 0
    assert estate.did == ["stop /opt/dbabrain", "re-seal", "write /opt/dbabrain", "write master", "start /opt/dbabrain",
                          "unlock dbabrain"]


def test_the_same_passphrase_twice_is_refused(estate):
    with pytest.raises(R.RotationRefused, match="is the old one"):
        _rotate(estate, new_key=OLD, apply=True)
    assert estate.did == []
