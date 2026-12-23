"""The moment a restore is asked for says which clock it is in, or the restore does not start - on every engine.

Until 2026-12-23 a moment with no offset was read in the source's clock for Oracle and PostgreSQL and as UTC for SQL
Server. Somebody on +07 who asked a SQL Server restore for 14:00 got the database as it was at 21:00, and a message
that it had stopped at the moment asked: nobody would have known but by a row that should not be there. The operator:
*strict - UTC+0, always*. What is stated is turned into UTC once, and carried so to the chain, the engine and the store.
"""

import json
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import cli, restore_by_id, workflow
from dbabrain.lib.restore.moment import MomentError, utc_moment_text

BARE = ["2026-12-23 14:00:00", "2026-12-23T14:00:00", "2026-12-23 14:00"]


@pytest.mark.parametrize("text, utc", [
    ("2026-12-23 14:00:00 +07:00", "2026-12-23 07:00:00 +00:00"),
    ("2026-12-23 14:00:00 +00:00", "2026-12-23 14:00:00 +00:00"),
    ("2026-12-23T14:00:00Z", "2026-12-23 14:00:00 +00:00"),
    ("2026-12-23T14:00:00+07:00", "2026-12-23 07:00:00 +00:00"),
    ("2026-12-23 01:30:00 +05:30", "2026-12-22 20:00:00 +00:00"),   # a half-hour zone, across a day
    ("2026-12-22 22:00:00 -05:00", "2026-12-23 03:00:00 +00:00"),
])
def test_a_moment_that_states_its_offset_is_carried_in_utc(text, utc):
    assert utc_moment_text(text) == utc


@pytest.mark.parametrize("text", BARE)
def test_a_moment_without_one_is_refused_saying_how_to_write_it(text):
    with pytest.raises(MomentError) as refused:
        utc_moment_text(text)

    assert "does not say which clock" in str(refused.value)
    assert f"'{text} +00:00' for UTC" in str(refused.value) and "+07:00" in str(refused.value)


@pytest.mark.parametrize("text", ["", "yesterday", "2026-13-40 14:00:00 +07:00", "14:00 +07:00"])
def test_what_is_no_moment_is_refused(text):
    with pytest.raises(MomentError):
        utc_moment_text(text)


@pytest.mark.parametrize("engine", ["sqlserver", "oracle", "postgresql"])
def test_every_engine_refuses_it_before_the_entry_is_even_read(monkeypatch, engine):
    from dbabrain.backup_restore import restore_script

    monkeypatch.setattr(restore_script, "load_script_restores", lambda *_a: pytest.fail(f"{engine}: read an entry"))
    with pytest.raises(restore_by_id.RestoreByIdError, match="DRILL: .*which clock.*Nothing was copied or restored"):
        restore_by_id.prepare({"restore_id": "DRILL", "point_in_time": BARE[0]}, data_dir=None, key=None,
                              key_base64=None)


def test_nothing_asked_is_the_newest():
    assert restore_by_id.moment_asked(None, restore_id="DRILL") == restore_by_id.moment_asked(" ", restore_id="D") == ""


def test_the_workflow_refuses_it_before_a_run_is_claimed_or_a_store_opened(monkeypatch):
    monkeypatch.setattr(workflow, "load_script_restores", lambda *_a: pytest.fail("read the entries"))
    monkeypatch.setattr(workflow.DbaBrainStore, "from_config", classmethod(lambda *_a: pytest.fail("opened the store")))

    with pytest.raises(ValueError, match="which clock"):
        workflow.run_scheduled_restores(app_config=None, config_path="x", restore_id="DRILL", force=True, on_demand=True,
                                        point_in_time=BARE[0])


def test_restore_by_id_refuses_it_before_the_run_is_claimed_or_said(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(cli, "_claim_restore_by_id", lambda *_a: pytest.fail("claimed a run"))
    monkeypatch.setattr(cli, "emit_backup_restore_event", lambda **_k: pytest.fail("sent a message"))
    monkeypatch.setattr(cli, "load_config", lambda _p: SimpleNamespace())
    monkeypatch.setattr(cli, "_restore_entry_notify", lambda *_a: None)

    code = cli.main(["restore-by-id", json.dumps({"restore_id": "DRILL", "point_in_time": BARE[0]})])

    answer = json.loads(capsys.readouterr().out)
    assert code != 0 and answer["success"] is False and "which clock" in answer["error"]


def test_a_message_never_calls_a_moment_utc_that_does_not_say_so():
    assert "point_in_time_utc" not in workflow.restore_mode_metadata(BARE[0])
    assert workflow.restore_mode_metadata("2026-12-23 14:00:00 +07:00")["point_in_time_utc"] == "2026-12-23T07:00:00+00:00"
