"""A lab move's bundle lies in a folder only its login opens, is unpacked only as it was transferred, and is always removed.

The bundle is the whole database with its password, as plain tars. It lay in `/tmp/dbabrain_move/<name>`, readable by
every login of both hosts, and stayed there after a move that failed: only the last lines of a move that worked removed it.
And whoever made `/tmp/dbabrain_move` first owned the folder above the bundle, so they could put an `instance.tar.gz` of
theirs in it after its hash was compared and before it was unpacked - as root - and its compose file started.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from dbabrain.common import ssh_relay
from dbabrain.common.docker_db import mover
from tests.lib.test_docker_db_move import (DESTINATION_ANSWERS, PROVED, SHA, SOURCE_ANSWERS, STAGE, FakeHost,
                                           _spec, _transferred)

OTHER = "6" * 64
DATA = "volume_ora11g_lab_ora11g_lab_data.tar.gz"
#: Where a move can stop: what fails on which host.
STOPS = {"packing": ("source", "tar czf /dbabrain_out/instance.tar.gz"), "docker save": ("source", "docker save"),
         "docker load": ("destination", "docker load"), "unpacking": ("destination", "tar xzf /dbabrain_out/instance.tar.gz"),
         "compose create": ("destination", "docker compose create"), "compose up": ("destination", "docker compose up")}


def _hosts(*, source_fails=None, destination_fails=None, destination_answers=None):
    return (FakeHost("192.0.2.249", answers=SOURCE_ANSWERS, failures=source_fails),
            FakeHost("192.0.2.11", answers={**DESTINATION_ANSWERS, **(destination_answers or {})}, failures=destination_fails))


def _go(monkeypatch, source, destination, *, healthy=True, transfer=None, said=None, **spec):
    monkeypatch.setattr(mover, "transfer_bundle", transfer or (lambda *a, **k: _transferred()))
    monkeypatch.setattr(mover.healthcheck, "wait_healthy",
                        lambda services, engine, **_k: {name: "healthy" if healthy else "timeout" for name in services})
    monkeypatch.setattr(mover.healthcheck, "failure_detail", lambda *a, **k: "")
    return mover.move(_spec(**spec), source=source, destination=destination,
                      log=(said.append if said is not None else lambda *_: None))


def _removed(host) -> int:
    return host.commands.count(f"rm -rf {STAGE}")


def test_a_move_that_worked_leaves_no_bundle_on_either_host(monkeypatch):
    source, destination = _hosts()
    _go(monkeypatch, source, destination)

    assert (_removed(source), _removed(destination)) == (1, 1)


@pytest.mark.parametrize("which, fails", STOPS.values(), ids=STOPS)
def test_a_move_that_failed_leaves_no_bundle_on_either_host(monkeypatch, which, fails):
    source, destination = _hosts(**{f"{which}_fails": {fails: 2}})
    with pytest.raises(mover.MoveError):
        _go(monkeypatch, source, destination)

    assert (_removed(source), _removed(destination)) == (1, 1)


def test_neither_does_one_whose_transfer_broke_or_whose_stack_is_not_healthy(monkeypatch):
    def broken(*_a, **_k):
        raise mover.MoveError("the line dropped")

    for options in ({"transfer": broken}, {"healthy": False}):
        source, destination = _hosts()
        with pytest.raises(mover.MoveError):
            _go(monkeypatch, source, destination, **options)
        assert (_removed(source), _removed(destination)) == (1, 1), options


def test_a_destination_that_makes_no_folder_stops_the_move_and_the_sources_is_removed(monkeypatch):
    source, destination = _hosts(destination_fails={"mktemp -d": 1})
    with pytest.raises(mover.MoveError, match="making the staging directory"):
        _go(monkeypatch, source, destination)

    assert _removed(source) == 1 and not source.ran("docker save") and not source.ran("docker stop")


def test_a_bundle_that_could_not_be_removed_is_said(monkeypatch):
    said: list[str] = []
    source, destination = _hosts(source_fails={f"rm -rf {STAGE}": 1})
    _go(monkeypatch, source, destination, said=said)

    assert any(f"{STAGE} on 192.0.2.249 was not removed - it holds the database and its password" in line for line in said)


def test_a_kept_stage_is_said_where_it_is(monkeypatch):
    said: list[str] = []
    source, destination = _hosts()
    _go(monkeypatch, source, destination, said=said, keep_stage=True)

    assert (_removed(source), _removed(destination)) == (0, 0)
    assert [line for line in said if STAGE in line] == [f"Kept (keep_stage): {STAGE} on {host}"
                                                        for host in ("192.0.2.249", "192.0.2.11")]


@pytest.mark.parametrize("archive, unpacks", [(mover.IMAGES_ARCHIVE, "docker load"),
                                              (mover.INSTANCE_ARCHIVE, "tar xzf /dbabrain_out/instance.tar.gz"),
                                              (DATA, f"tar xzf /dbabrain_out/{DATA}")])
def test_an_archive_that_is_not_the_one_transferred_is_not_unpacked(monkeypatch, archive, unpacks):
    source, destination = _hosts(destination_answers={f"sha256sum {STAGE}/{archive}": f"{OTHER}  x"})
    with pytest.raises(mover.MoveError, match=f"{archive} on 192.0.2.11 is not the file the transfer proved"):
        _go(monkeypatch, source, destination)

    assert not destination.ran(unpacks) and not destination.ran("docker compose up")


def test_an_archive_the_transfer_said_nothing_of_is_not_unpacked_either():
    _source, destination = _hosts()
    with pytest.raises(mover.MoveError, match="transferred none"):
        mover.held_to(destination, STAGE, "volume_other.tar.gz", PROVED)
    assert mover.held_to(destination, STAGE, DATA, PROVED).endswith(DATA) and SHA


def test_nothing_of_a_move_is_written_under_a_name_known_beforehand(monkeypatch):
    relayed = []
    monkeypatch.setattr(ssh_relay, "relay", lambda source, destination, from_path, to_path, **k: relayed.append(
        (from_path, to_path, k["make_dirs"], k.get("overwrite", False))) or {"size_bytes": 1, "sha256": SHA})
    source, destination = _hosts(source_fails=None)
    source.session = destination.session = "session"
    destination.answers["mktemp -d"] = "/tmp/dbabrain_move.Zz98Yy76Xx"
    _go(monkeypatch, source, destination, transfer=mover.transfer_bundle)

    assert relayed and all(frm.startswith(STAGE + "/") and to.startswith("/tmp/dbabrain_move.Zz98Yy76Xx/")
                           and (makes, overwrites) == (False, False) for frm, to, makes, overwrites in relayed)
    assert not any("/tmp/dbabrain_move/" in command for command in source.commands + destination.commands)


# --------------------------------------------------------------------------- #
# The folder itself, made by a real shell
# --------------------------------------------------------------------------- #
class _Here:
    host = "here"

    def run(self, argv, **_k):
        return subprocess.run(argv, capture_output=True, text=True, timeout=30)


posix = pytest.mark.skipif(sys.platform == "win32", reason="owners and modes are a POSIX host's")


@posix
def test_the_folder_opens_for_its_login_alone_and_is_never_the_same(tmp_path):
    made = [mover.make_stage(_Here(), _spec(stage_dir=where)) for where in ("/tmp", "/tmp", str(tmp_path / "own"), "/tmp/")]
    try:
        assert len(set(made)) == 4 and all("/dbabrain_move." in path for path in made)
        assert {oct(os.stat(path).st_mode & 0o7777) for path in made} == {"0o700"}
        assert oct(os.stat(tmp_path / "own").st_mode & 0o7777) == "0o700"
    finally:
        for path in made:
            mover.drop_stage(_Here(), path)
    assert not any(os.path.exists(path) for path in made)


@posix
@pytest.mark.parametrize("mode", [0o755, 0o770, 0o777, 0o1777])
def test_a_folder_others_can_enter_is_refused(tmp_path, mode):
    """1777 too, when it is not root's: who owns the folder above can rename what is in it."""
    folder = tmp_path / "shared"
    folder.mkdir()
    folder.chmod(mode)
    if os.getuid() == 0 and mode == 0o1777:
        pytest.skip("run as root: a sticky folder of root's is /tmp's own case")
    with pytest.raises(mover.MoveError, match="can be entered by others: chmod 700"):
        mover.make_stage(_Here(), _spec(stage_dir=str(folder)))
    assert list(folder.iterdir()) == []
