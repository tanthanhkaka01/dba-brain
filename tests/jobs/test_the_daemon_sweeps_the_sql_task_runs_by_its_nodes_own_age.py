"""The daemon's own loop moves aged SQL task runs, by the age the node's ``store_config.json`` states - and only then.

The sweep, the store's move and the setting are each held elsewhere. What none of those would notice is a loop that never calls
the one with the other: the table would go on growing on a node that asked for it to be swept, and nothing would say so.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from dbabrain.common import scaffold
from dbabrain.db import DbaBrainStore

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.mark.parametrize("stated, left", [(True, 1), (False, 3)], ids=["an age", "none"])
def test_one_pass_of_the_daemon_moves_what_is_older_than_the_node_states(tmp_path, stated, left) -> None:
    scaffold.initialise(tmp_path, app_name="probe")
    data = tmp_path / "data"
    # Nothing to start: this is about what the loop does beside starting commands.
    schedule = json.loads((data / "app_commands.json").read_text(encoding="utf-8-sig"))
    for command in schedule["app_commands"]:
        command["active"] = False
    (data / "app_commands.json").write_text(json.dumps(schedule), encoding="utf-8")
    config = json.loads((data / "store_config.json").read_text(encoding="utf-8-sig"))
    if not stated:
        del config["sql_runs_archive_after_seconds"]
        (data / "store_config.json").write_text(json.dumps(config), encoding="utf-8")
    store = DbaBrainStore(tmp_path / config["sqlite"]["path"])
    store.initialize()
    with store.connect() as conn:
        for year in (2019, 2020, 2021):
            conn.execute("INSERT INTO sql_runs (created_at, run_key, sql_id, sql_code, target_no, server_id, db_type, "
                         "service_name, credential_name, status, level, message) VALUES (?, '9|1', 9, 'X-9', 1, "
                         "'ACME-192-0-2-10', 'sqlserver', 'svc', 'cred', 'done', 'logging', 'm')", (f"{year}-01-01T00:00:00Z",))

    env = {name: value for name, value in os.environ.items() if not name.startswith("DBABRAIN_")}
    done = subprocess.run([sys.executable, "-m", "dbabrain.cli", "daemon", "--config", "config.json", "--once"], cwd=tmp_path,
                          env={**env, "PYTHONPATH": ROOT, "DBABRAIN_HOME": str(tmp_path), "PYTHONIOENCODING": "utf-8"},
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)

    assert done.returncode == 0, done.stderr[-2000:]
    with store.connect() as conn:
        counts = [conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("sql_runs", "sql_runs_history")]
    assert counts == [left, 3 - left], done.stderr[-2000:]
