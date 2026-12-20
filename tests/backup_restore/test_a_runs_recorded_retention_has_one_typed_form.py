"""The retention a backup run records has one typed form (2.2, 1.632).

The operator, 2026-12-15: *JSON in, JSON out, declared - with real types*. Each run records its entry's retention in
``backup_runs.retention_json`` (1.233), and it recorded the config's own value: an integer for one window, or an
object whose windows were seconds or the word ``keep``. A reader had two shapes to tell apart and a word to read.
A run now records ``output_retention_record``: ``default_seconds``, ``uniform`` and ``by_type`` - every window
seconds, or ``null`` for keep. The page still reads what runs recorded before.
"""

from __future__ import annotations

import json

import pytest

from dbabrain.backup_restore import backup as backup_module
from dbabrain.lib import cleanup_retention as R
from dbabrain.lib import shared_objects
from dbabrain.reports import backup_catalog_sections
from tests.backup_restore.test_the_pages_print_each_entrys_retention_and_reach import DAY, _catalog, _job_with, _run


def _recorded(job) -> dict:
    return json.loads(backup_module._retention_of(job)["retention_json"])


def _problems(record) -> list:
    return shared_objects.check_record("output_retention_record", record, where="test", in_config=False)


@pytest.mark.parametrize("stated", [8 * DAY, {"FULL": 14 * DAY, "LOG": "keep", "default": 7 * DAY}],
                         ids=["one window", "a window per type, one kept"])
def test_each_form_of_the_config_is_recorded_in_one_typed_form(stated):
    record = _recorded(_job_with(stated))

    assert _problems(record) == []
    assert all(item["seconds"] is None or isinstance(item["seconds"], int) for item in record["by_type"])
    assert "keep" not in json.dumps(record)


def test_one_window_is_every_type_at_it_cert_included():
    assert _recorded(_job_with(8 * DAY)) == {"default_seconds": 8 * DAY, "uniform": True, "by_type": []}


def test_a_kept_type_is_null_not_the_word():
    record = _recorded(_job_with({"FULL": 14 * DAY, "LOG": "keep", "default": 7 * DAY}))

    assert record == {"default_seconds": 7 * DAY, "uniform": False,
                      "by_type": [{"file_type": "FULL", "seconds": 14 * DAY}, {"file_type": "LOG", "seconds": None}]}


def test_the_page_says_a_new_record_and_one_written_before_it_alike():
    new = R.describe_record({"default_seconds": 7 * DAY, "uniform": False,
                             "by_type": [{"file_type": "LOG", "seconds": None}]})
    before = R.describe_record({"LOG": "keep", "default": 7 * DAY})

    assert new == before == "LOG keep, default 604800s (7.0 days)"
    assert R.describe_record({"default_seconds": 8 * DAY, "uniform": True, "by_type": []}) == R.describe_record(8 * DAY)


def test_a_run_records_the_typed_form_and_the_page_reads_it(tmp_path):
    catalog = _catalog(tmp_path)
    _run(catalog, _job_with({"FULL": 14 * DAY, "LOG": 7 * DAY, "default": 14 * DAY}), 1)

    (row,) = catalog.retention_by_entry()
    assert _problems(json.loads(row["retention_json"])) == []
    (shown,) = backup_catalog_sections.build_retention([row])
    assert "LOG 604800s (7.0 days)" in shown["windows"]


def test_a_window_said_as_the_word_is_caught():
    said = _problems({"default_seconds": 7 * DAY, "uniform": False, "by_type": [{"file_type": "LOG", "seconds": "keep"}]})

    assert [finding["field"] for finding in said] == ["seconds"]
