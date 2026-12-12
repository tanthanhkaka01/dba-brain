"""The backup repositories' size and forecast on the backup and restore pages (2.1, 1.564).

The operator, 2026-12-11: *put the size of the repository on the backup and restore reports, to know how much room
is left*; *forecast whether it still has room after running a while - the growth from the stored figures, less what
retention deletes, the day it is expected full, enough for the next N days or not*; *the backups retention already
deleted take no room; an entry that has not run a whole retention cycle still grows until it has*; *assume many
repositories - 20 servers on 4 repositories, 5 on each*. Where a figure is missing the page says what could not be
computed and why, never a guess: a weekly full read over its first two days would be three times its real rate.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from conftest import restore_run

from dbabrain.lib import offload as offload_rules
from dbabrain.lib import repository_capacity as RC
from dbabrain.reports import backup_restore_report as B

NOW = datetime(2026, 12, 11, 4, 0, tzinfo=timezone.utc)
GB = 1024 ** 3
SETTINGS = RC.Settings(warn_used_percent=80, critical_used_percent=90, forecast_days=90, growth_window_days=14)
KEEP = {"FULL": 5184000, "DIFF": 2592000, "LOG": 1209600}


def _entry(backup_id: str, server: str, repo: str = "REPO-1", folder: str = "/mnt/nas", retention=None) -> dict:
    # Every offload field stated, as upgrade-config writes them - a half-written block is refused by its parser.
    return {**offload_rules.OFFLOAD_FIELDS, "backup_id": backup_id, "server_id": server, "db_type": "sqlserver",
            "offload_enabled": True, "offload_server_id": repo, "offload_folder": folder,
            "offload_retention": retention or KEEP}


def _reading(server: str = "REPO-1", mount: str = "/mnt/nas", *, used: float, total: float = 5120.0,
             at: datetime = NOW) -> dict:
    return {"server_id": server, "metric_item": mount, "collected_at": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "message": f"{mount} usage is 34 percent. total_gb={total:.2f}, used_gb={used:.2f}, "
                       f"free_gb={total - used:.2f}, free_percent=66.00, filesystem=nfs4"}


def _flow(backup_id: str, kind: str, *, on: float, came: float, went: float = 0.0, first: str = "2026-11-01",
          repo: str = "REPO-1", server: str = "S1") -> dict:
    return {"offload_server_id": repo, "backup_id": backup_id, "server_id": server, "file_type": kind,
            "on_repo": on * GB, "in_window": came * GB, "out_window": went * GB, "first_in": f"{first}T00:00:00Z"}


def _one(entries, flows, readings, settings=SETTINGS) -> dict:
    [line] = RC.lines(entries, flows=flows, readings=readings, settings=settings, now=NOW)
    return line


def test_twenty_servers_on_four_repositories_are_four_lines_each_naming_its_five_servers():
    entries = [_entry(f"E{n}", f"S{n:02d}", repo=f"REPO-{n % 4}") for n in range(20)]
    readings = [_reading(f"REPO-{r}", used=100.0 * (r + 1)) for r in range(4)]
    lines = RC.lines(entries, flows=[], readings=readings, settings=SETTINGS, now=NOW)
    assert [line["server_id"] for line in lines] == ["REPO-0", "REPO-1", "REPO-2", "REPO-3"]
    assert all(len(line["servers"]) == 5 for line in lines)
    assert lines[2]["servers"] == ["S02", "S06", "S10", "S14", "S18"] and lines[2]["used_gb"] == 300.0
    page = B.render_repositories(lines)
    assert page.count("class='br-repo-line'") == 4 and "REPO-3" in page


def test_two_folders_on_one_mount_are_one_repository_they_fill_the_same_disk():
    entries = [_entry("E1", "S1", folder="/mnt/nas/a"), _entry("E2", "S2", folder="/mnt/nas/b")]
    readings = [_reading(mount="/", used=10, total=95), _reading(mount="/mnt/nas", used=1000)]
    line = _one(entries, [], readings)
    assert line["mount"] == "/mnt/nas" and line["servers"] == ["S1", "S2"] and line["used_gb"] == 1000


def test_a_type_past_its_retention_is_steady_and_one_short_of_it_grows_to_its_rate_times_its_window():
    # LOG kept 14 days: 14 GB came in, 14 GB are there - as much leaves as comes in. FULL kept 60 days:
    # 1 GB a day settles at 60 GB, 20 GB there, 40 GB still to grow.
    flows = [_flow("E1", "LOG", on=14, came=14, went=13), _flow("E1", "FULL", on=20, came=14)]
    line = _one([_entry("E1", "S1")], flows, [_reading(used=1000)])
    parts = {part["file_type"]: part for part in line["parts"]}
    assert parts["LOG"]["state"] == "steady" and parts["LOG"]["to_grow_gb"] == 0
    assert parts["FULL"]["state"] == "growing" and parts["FULL"]["settled_gb"] == 60.0
    assert line["still_to_grow_gb"] == 40.0 and line["settled_used_gb"] == 1040.0
    assert line["horizon_used_gb"] == 1040.0 and line["fits_horizon"] is True and line["full_on"] is None
    # What retention removed takes no room: it is counted only as what went out.
    assert line["in_gb"] == 28.0 and line["out_gb"] == 13.0


def test_a_type_kept_for_good_grows_without_end_and_names_the_day_it_is_full():
    entries = [_entry("E1", "S1", retention={"default": "keep"})]
    line = _one(entries, [_flow("E1", "FULL", on=50, came=140)], [_reading(used=4000)])
    assert line["settled_used_gb"] is None and line["growth_gb_per_day"] == 10.0
    assert line["fits_horizon"] is False
    assert line["critical_in_days"] == 61 and line["full_in_days"] == 112
    assert line["full_on"] == (NOW + timedelta(days=112)).date().isoformat()


def test_a_young_type_is_named_and_left_out_never_guessed_from_its_first_days():
    flows = [_flow("E1", "FULL", on=52.6, came=52.6, first="2026-12-09")]
    line = _one([_entry("E1", "S1")], flows, [_reading(used=1000)])
    assert line["young"] == ["E1 FULL"] and line["young_gb"] == 52.6
    [note] = [n for n in line["not_computed"] if "began less than 14 days ago" in n]
    assert "read from 2026-12-23" in note
    assert "fits_horizon" not in line          # nothing else came in: no forecast, said so
    assert any("growth is not known" in n for n in line["not_computed"])


def test_the_level_follows_the_stated_thresholds():
    entries = [_entry("E1", "S1")]
    assert _one(entries, [], [_reading(used=4000)])["level"] == "OK"          # 78.1 %
    assert _one(entries, [], [_reading(used=4200)])["level"] == "WARNING"     # 82.0 %
    assert _one(entries, [], [_reading(used=4700)])["level"] == "CRITICAL"    # 91.8 %


def test_a_repository_its_host_never_read_says_its_size_was_not_read():
    line = _one([_entry("E1", "S1")], [], [])
    assert line["level"] == "UNKNOWN" and "total_gb" not in line
    assert any("no OS_DISK_USAGE reading" in n for n in line["not_computed"])
    assert "size not read" in B.render_repositories([line])


def test_without_its_settings_the_size_shows_and_no_level_or_forecast_is_made_up():
    settings, why = RC.stated_settings(None)
    assert settings is None and "states no repository_capacity" in why
    assert RC.stated_settings({"warn_used_percent": 90, "critical_used_percent": 80, "forecast_days": 90,
                               "growth_window_days": 14})[0] is None
    [line] = RC.lines([_entry("E1", "S1")], flows=[], readings=[_reading(used=1000)], settings=None,
                      why_no_settings=why, now=NOW)
    assert line["level"] == "UNKNOWN" and line["used_gb"] == 1000 and line["not_computed"] == [why]


def test_the_catalog_counts_an_expired_copy_as_gone_out_never_as_room_used(tmp_path):
    from dbabrain.db.backup_catalog import BackupCatalogStore

    catalog = BackupCatalogStore(tmp_path / "c.sqlite")
    catalog.initialize()
    for n, (state, verified, expired) in enumerate((("verified", "2026-12-10T01:00:00Z", None),
                                                   ("expired", "2026-11-20T01:00:00Z", "2026-12-04T01:00:00Z"),
                                                   ("expired", "2026-12-01T01:00:00Z", "2026-12-08T01:00:00Z"))):
        file_id = catalog.record_backup_file(server_id="S1", backup_id="E1", database_name="APP", engine="sqlserver",
                                             file_name=f"L{n}.trn", file_type="LOG", file_path=f"/b/L{n}.trn",
                                             checksum_after_backup="a" * 64, size_bytes=GB, verdict="ok",
                                             backup_ended_at=verified)
        catalog.set_backup_file(file_id, offload_state="verified", offload_server_id="REPO-1",
                                offload_path=f"/mnt/nas/L{n}.trn", offload_run_id=restore_run(catalog, 1),
                                offload_verified_at=verified)
        if state == "expired":
            catalog.set_backup_file(file_id, offload_state="expired", offload_expired_at=expired)
    [flow] = catalog.repository_flows(since="2026-11-27T00:00:00Z")
    assert (flow["backup_id"], flow["file_type"], flow["offload_server_id"]) == ("E1", "LOG", "REPO-1")
    assert flow["on_repo"] == GB                 # only the verified copy takes room
    assert flow["in_window"] == 2 * GB           # the two that came in since the 27th, one already gone
    assert flow["out_window"] == 2 * GB          # both removals fall in the window
    assert str(flow["first_in"]).startswith("2026-11-20")


def test_both_pages_carry_the_repositories_section_at_their_head():
    section = "<section class='br-sec' id='repositories'><h2>Backup repositories</h2></section>"
    backup = B.render_page(files={}, snapshot_date="2026-12-11", repositories=section)
    restore = B.render_restore_page(snapshot_date="2026-12-11", repositories=section, calendars="<p id='cal'></p>")
    assert "__REPOSITORIES__" not in backup + restore
    assert section in backup and restore.index(section) < restore.index("<p id='cal'></p>")
