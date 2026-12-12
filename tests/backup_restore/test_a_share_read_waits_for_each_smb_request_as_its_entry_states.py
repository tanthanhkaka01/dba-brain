"""A share read waits for each SMB request as long as its backup entry states (1.532).

The operator, 2026-12-10: 50.253's FULL of DtradeProduction (14 GB) failed its repository copy eight
times, every time "smbclient exit 1: parallel_read returned NT_STATUS_IO_TIMEOUT". The worker reads that
server's share at about 3.6 MB/s, and smbclient gives each SMB request 20 seconds of its own: one read
outwaited it and the whole 14 GB transfer failed - not the copy's own limits (offload_copy_timeout_seconds,
offload_stall_seconds), which nothing reached. The wait is now the entry's ``offload_smb_timeout_seconds``,
stated in restore_config.json like every other offload number, and reaches smbclient as its ``-t``.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from dbabrain.backup_restore import offload
from dbabrain.common import smb
from dbabrain.lib import offload as L


def _stated(**overrides):
    entry = {name: value for name, value in L.OFFLOAD_FIELDS.items()}
    entry.update({"offload_enabled": True, "offload_server_id": "R", "offload_folder": "/repository"})
    entry.update(overrides)
    return entry


def test_the_entry_states_its_smb_wait_and_it_is_read_and_written_back():
    parsed = L.parse_backup_offload(_stated(offload_smb_timeout_seconds=120))
    assert parsed.smb_timeout_seconds == 120
    assert parsed.as_record()["offload_smb_timeout_seconds"] == 120


def test_an_entry_without_it_is_refused_by_name_and_upgrade_config_writes_smbclients_own_20():
    entry = _stated()
    del entry["offload_smb_timeout_seconds"]
    with pytest.raises(L.OffloadConfigError, match="offload_smb_timeout_seconds"):
        L.parse_backup_offload(entry)
    document = {"backup_restore": {"backups": [copy.deepcopy(entry) | {"backup_id": "B"}], "restores": []}}
    L.state_offload(document)
    assert document["backup_restore"]["backups"][0]["offload_smb_timeout_seconds"] == 20


@pytest.mark.parametrize("value", [4, 3601, "120", True, 12.5])
def test_a_wait_out_of_its_range_is_refused_by_name(value):
    with pytest.raises(L.OffloadConfigError, match="offload_smb_timeout_seconds"):
        L.parse_backup_offload(_stated(offload_smb_timeout_seconds=value))


def test_a_stated_wait_reaches_smbclient_as_its_t_beside_the_dialect():
    assert smb.smbclient_options({"io_timeout_seconds": 120}) == ["-t", "120"]
    assert smb.smbclient_options({"min_protocol": "NT1", "io_timeout_seconds": 60}) == [
        "--option=client min protocol=NT1", "-t", "60"]


def test_a_share_request_that_states_no_wait_keeps_smbclients_own():
    assert smb.smbclient_options({}) == []
    assert smb.smbclient_options({"io_timeout_seconds": None}) == []


@pytest.mark.parametrize("value", [4, 3601, "120", True])
def test_a_share_request_with_a_wait_out_of_range_is_refused_before_smbclient_runs(value):
    with pytest.raises(smb.SmbError, match="io_timeout_seconds"):
        smb.smbclient_options({"io_timeout_seconds": value})


def test_the_offload_puts_the_entrys_wait_on_the_source_share_it_copies_from(monkeypatch):
    import dbabrain.backup_restore.spec_builder as spec_builder

    monkeypatch.setattr(spec_builder, "host_block", lambda target, **_k: {
        "runtime": "windows", "host": target.host, "port": 5985, "username": "u", "password": "p", "access": "winrm"})
    entry = SimpleNamespace(backup_id="B", server_id="S", backup_dir="F:\\SQLBK_DBOPS",
                            offload=SimpleNamespace(source_share="\\\\192.0.2.53\\F$\\SQLBK_DBOPS",
                                                    source_username="u", source_password_ref="REF",
                                                    smb_timeout_seconds=120, folder="/mnt/nas",
                                                    hash_timeout_seconds=60, server_id="REPO"))
    hosts = offload._Hosts(entry, source=SimpleNamespace(host="192.0.2.53", container_name="", smb_min_protocol=""),
                           repository=SimpleNamespace(host="192.0.2.18", container_name=""),
                           secrets={"REF": "pw"}, data_dir=None)
    assert hosts.copy_source["source_share"]["io_timeout_seconds"] == 120
    assert "min_protocol" not in hosts.copy_source["source_share"], "no dialect stated, none assumed"
