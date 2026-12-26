"""A registration's and a secret check's answer hold the types their declarations name (2.2, 1.626).

The operator, 2026-12-15: *JSON in, JSON out, declared in the shared config - with real types*. Two answers said
another type than their declaration: ``add-sql`` and ``sql-target-add`` answered ``output`` as the format word
(``"xlsx"``) where ``output_registration`` declares the ``output`` object the task was written with, and
``check-secret`` / ``rotate-password`` answered ``selected`` as a count where ``output_secret_check`` declared a
list. Each answer is now held to its declaration here, by the code that builds it.
"""

from __future__ import annotations

from dbabrain.common import password_rotation as rot
from dbabrain.common import secret_check as sc
from dbabrain.common import sql_task_admin
from dbabrain.common.config_admin import add_sql_task
from dbabrain.lib import shared_objects
from tests.common.test_common_config_admin import _seed
from tests.common.test_password_rotation import _Connection, _target
from tests.sql_tasks.test_registering_a_sql_command_and_its_targets import (  # noqa: F401 - the fixture
    add_command, add_target, estate)


def _problems(object_name: str, record: dict) -> list:
    return shared_objects.check_record(object_name, record, where="test", in_config=False)


def test_add_sql_answers_the_output_block_it_wrote(tmp_path):
    result = add_sql_task(
        db_type="sqlserver", server_id="ACME-192-0-2-250", sql_name="Nightly cleanup", sql_text="SELECT 1;",
        instance_name="APPDB", credential_name="cred_x", output="xlsx",
        time_window={"from_hour": 20, "to_hour": 23, "repeat_interval": 3600, "timeout": 600},
        data_dir=_seed(tmp_path), tool_root=tmp_path)

    assert isinstance(result["output"], dict) and result["output"]["format"] == "xlsx"
    assert _problems("output_registration", result) == []


def test_sql_target_add_answers_the_output_block_it_wrote(estate):  # noqa: F811 - the fixture
    add_command(estate)
    result = add_target(estate, output={"format": "txt", "telegram_chat": "sql"})

    assert result["output"]["format"] == "txt" and result["output"]["telegram_chat"] == "sql"
    assert _problems("output_registration", result) == []


def test_a_format_word_where_the_output_object_belongs_breaks_the_declaration():
    assert _problems("output_registration", {"ok": True, "output": "xlsx"})


def test_check_secret_answers_how_many_refs_it_chose_as_a_number(tmp_path, monkeypatch):
    monkeypatch.setattr(sc.data_sources, "load_secret_text", lambda *a, **k: {})
    result = sc.check({}, data_dir=tmp_path)

    assert result["selected"] == 0
    assert _problems("output_secret_check", result) == []


def test_rotate_password_answers_its_count_and_its_rows_as_declared(monkeypatch):
    monkeypatch.setattr(rot.data_sources, "load_secret_text", lambda *a, **k: {"A_DBA": "x", "B_DBA": "y"})
    monkeypatch.setattr(rot, "resolve_ref_target", lambda ref, **k: _target(password_ref=ref))
    monkeypatch.setattr(rot.sql_run, "connect_target", lambda t, **k: _Connection([]))
    result = rot.strip_secrets(rot.rotate({"match": "_DBA", "confirm": "yes"}))

    assert result["selected"] == 2 and result["authorization"]["authorized"] is True
    assert _problems("output_secret_check", {**result, "stored": 2, "stranded": []}) == []
    assert _problems("output_secret_check", {**result, "selected": ["A_DBA", "B_DBA"]}), "a list is not its count"
