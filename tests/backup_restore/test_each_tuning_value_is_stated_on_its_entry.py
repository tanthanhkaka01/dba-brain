"""A backup or restore run's tuning values are its entry's, never the code's (1.518 phase 3, the operator
2026-12-09: *tuning values in each entry*).

How far from its history a backup's size may drift, how recently written a file the backfill leaves alone,
how long apart the repository encryption looks at a partial, how long one round of a staging copy may run:
each was a constant in the code, the same for a 200 MB lab database and a 2 TB production one, and
invisible in the configuration that ran it. Each is now a field of the entry - left out, the entry loads
on the value it ran on and its run is refused by name; ``upgrade-config`` writes that value. The SSH
session to a Linux restore target took 30 s from the code when its stated limit was 0: it is refused.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import copy_backup
from dbabrain.lib import errors
from dbabrain.lib import integrity as I
from dbabrain.lib.restore import stated as S

BACKUP_TUNING = ("size_anomaly_factor", "size_history_min", "backfill_settle_seconds")


def _backup_entry(**over):
    entry = {"backup_id": "ACME_PG", "db_type": "postgresql", "server_id": "S", "jobs": []}
    entry.update(over)
    return entry


def test_a_backup_entry_that_leaves_a_tuning_value_out_names_it():
    missing = set(S.unstated(_backup_entry(), kind=S.BACKUP_ENTRY))
    assert set(BACKUP_TUNING) <= missing
    assert "partial_settle_seconds" not in missing, "only an entry that offloads encrypts at the repository"
    assert "partial_settle_seconds" in S.unstated(_backup_entry(offload_enabled=True), kind=S.BACKUP_ENTRY)


def test_upgrade_writes_the_values_the_code_had_decided():
    entry = _backup_entry(offload_enabled=True)
    S.state_record(entry, kind=S.BACKUP_ENTRY)
    assert (entry["size_anomaly_factor"], entry["size_history_min"], entry["backfill_settle_seconds"],
            entry["partial_settle_seconds"]) == (3.0, 5, 600, 15)


def test_a_script_restore_that_stages_states_its_copy_limit():
    entry = {"restore_id": "ACME_TO_DRILL", "script": "s", "db_type": "postgresql", "server_id": "A",
             "target_server_id": "B", "target_backup_dir": "/opt/staging/acme"}
    assert "staging_copy_timeout_seconds" in S.unstated(entry)
    S.state_record(entry)
    assert entry["staging_copy_timeout_seconds"] == 24 * 3600


def test_the_size_judgement_reads_the_entrys_factor_and_history():
    history = [100] * 5
    assert I.size_anomaly(250, history, factor=3.0, history_min=5) == ""
    assert I.size_anomaly(250, history, factor=2.0, history_min=5), "a tighter entry reports it"
    assert I.size_anomaly(1000, history, factor=3.0, history_min=6) == "", "too short a history for this entry"


@pytest.mark.parametrize("value", [0.5, "3", True, None, 1000])
def test_a_malformed_tuning_value_is_refused_by_name(value):
    with pytest.raises(I.IntegrityConfigError, match="size_anomaly_factor"):
        I.tuning_value({"size_anomaly_factor": value}, "size_anomaly_factor", ran_on=3.0, low=1.1, high=100,
                       label="ACME_PG", whole=False)


def test_a_linux_target_whose_command_limit_is_zero_is_refused_not_given_thirty_seconds():
    config = SimpleNamespace(is_linux=True, remote_command_timeout_seconds=0, restore_id="ACME_TO_DRILL",
                             vm_credential_target="10.0.0.9", vm_password_env="", vm_username="u")
    with pytest.raises(errors.Refused, match="remote_command_timeout_seconds must be 1 or more"):
        copy_backup.open_ssh_connection(config)


def test_a_script_restore_states_its_sid_or_its_postgresql_folders_never_the_codes():
    """restore-by-id read FREE and two PostgreSQL folders when the env said nothing (1.518 phase 4)."""
    oracle = {"restore_id": "ACME_ORA_DRILL", "script": "s", "db_type": "oracle", "server_id": "A", "env": {}}
    postgresql = {**oracle, "restore_id": "ACME_PG_DRILL", "db_type": "postgresql"}
    assert "env.ORACLE_SID" in S.unstated(oracle)
    assert {"env.PGDATA", "env.PG_STAGING"} <= set(S.unstated(postgresql))
    assert "env.PGDATA" not in S.unstated(oracle) and "env.ORACLE_SID" not in S.unstated(postgresql)
    S.state_record(postgresql)
    assert postgresql["env"] == {"PGDATA": "/var/lib/postgresql/18/docker",
                                 "PG_STAGING": "/var/lib/postgresql/dbabrain_staging"}


@pytest.mark.parametrize("over", [
    {"database_mappings": ["APPDB"]},
    {"database_mappings": [{"source": "APPDB", "target_database": "APPDB_DR"}]},
    {"database_mappings": [{"source_database": "APPDB", "restore_database": "APPDB_DR"}]},
])
def test_a_mapping_is_source_database_and_target_database_and_nothing_else(over):
    """1.518 phase 4: a bare name or another key was a second way to say the same thing."""
    from dbabrain.backup_restore import config as share

    with pytest.raises(ValueError, match="database mapping"):
        share._parse_database_mappings(over["database_mappings"])


@pytest.mark.parametrize("raw", [
    {"restore_id": "ACME_DRILL", "source_database_name": "APPDB"},
    {"restore_id": "ACME_DRILL", "target": {"restore_database": "APPDB_DR"}},
    {"restore_id": "ACME_DRILL", "target": {"data_file": "D:/x.mdf"}},
])
def test_a_single_database_spelling_is_refused_by_name(raw):
    from dbabrain.backup_restore import config as share

    with pytest.raises(ValueError, match="single-database spelling is not read"):
        share.parse_restore_config(raw)


@pytest.mark.parametrize("engine,what", [("oracle", "RMAN's report"), ("postgresql", "the directory walk")])
def test_a_listing_through_a_shell_runs_on_the_limit_its_request_states(engine, what):
    """1.518 phase 4: list-backup-files waited 600 s for RMAN and 300 s for a directory walk of its own."""
    from dbabrain.common.backupfiles import BackupListError, listing_timeout

    with pytest.raises(BackupListError, match=f"timeout_seconds is required.*{what}"):
        listing_timeout({"db_type": engine, "path": "/b"}, what=what)
    with pytest.raises(BackupListError, match="10 or more"):
        listing_timeout({"timeout_seconds": 5}, what=what)
    assert listing_timeout({"timeout_seconds": 900}, what=what) == 900


@pytest.mark.parametrize("engine,ran_on", [("oracle", 600), ("postgresql", 300), ("postgres", 300)])
def test_an_entry_listed_through_a_shell_states_its_listing_limit_at_what_it_ran_on(engine, ran_on):
    from dbabrain.lib.restore import stated as S

    row = next(f for f in S.BACKUP_ENTRY_FIELDS if f.name == "listing_timeout_seconds")
    assert row.applies({"db_type": engine}, None)
    assert row.ran_on({"db_type": engine}, None, None) == ran_on
    assert not row.applies({"db_type": "sqlserver"}, None)


def test_a_prune_hands_the_entrys_listing_limit_to_the_listing():
    from types import SimpleNamespace

    from dbabrain.backup_restore import prune

    target = SimpleNamespace(container_name="", host="192.0.2.5", port=22, username="u")
    job = SimpleNamespace(db_type="postgresql", backup_dir="/b", cleanup_retention=86400, retention=None,
                          listing_timeout_seconds=420, server_id="X", env={}, env_secrets={})
    with pytest.MonkeyPatch.context() as mp:
        from dbabrain.backup_restore import spec_builder
        mp.setattr(spec_builder, "_resolved_key_file", lambda *a, **k: "")
        mp.setattr(spec_builder, "_key_passphrase", lambda *a, **k: "")
        mp.setattr(spec_builder, "_ssh_password", lambda *a, **k: "")
        request = prune.prune_job_request(job, target=target)
    assert request["timeout_seconds"] == 420


def test_a_sql_server_prune_never_lists_an_instance_on_a_port_it_does_not_state(tmp_path):
    """1.518 phase 4: the listing's login took the inventory's port or 1433."""
    import json
    from types import SimpleNamespace

    from dbabrain.backup_restore import prune

    def inventory(**port):
        (tmp_path / "db_instances.json").write_text(json.dumps({"db_instances": [
            {"server_id": "ACME-SQL", "db_type": "sqlserver", "ip": "192.0.2.40", **port}]}), encoding="utf-8")

    job = SimpleNamespace(db_type="sqlserver", server_id="ACME-SQL", env={"MSSQL_USER": "backup_svc"},
                          env_secrets={"MSSQL_PASSWORD": "ACME_SQL_PW"})
    secrets = {"ACME_SQL_PW": "p"}
    inventory()
    why = prune.not_listable(job, secrets=secrets, data_dir=tmp_path)
    assert "port is not stated" in why and "1433" not in why
    inventory(port=14330)
    assert prune.not_listable(job, secrets=secrets, data_dir=tmp_path) == ""
    assert prune.sql_login(job, secrets=secrets, data_dir=tmp_path)["port"] == 14330
