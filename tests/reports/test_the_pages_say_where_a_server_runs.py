"""The server page says what a server runs on: its host's name, a machine or a virtual one and what its host calls it, a container or not.

The operator, 2026-12-26: *the server's page does not say whether the database or the operating system is in Docker or native, nor
whether the machine is physical or virtual, and if it is virtual what it is called on the physical host*; and: *show the host name of
a physical one, for Oracle and PostgreSQL too, and of a virtual one*.

Nothing is guessed. A physical host with the Hyper-V role answers SQL Server as a virtual machine does, a container that shares the
host's network holds its port as a program of the host would, and most hypervisors tell a guest nothing: each of these is a case here.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from dbabrain.lib import inventory_render, server_place
from dbabrain.metrics import collector
from dbabrain.reports import inventory_health, inventory_report, server_sections

COLLECTORS = Path(collector.__file__).parent / "collectors"
GIT_BASH = Path(r"C:\Program Files\Git\bin\bash.exe")
BASH = str(GIT_BASH) if GIT_BASH.is_file() else shutil.which("bash")
HYPERV = "kind=virtual, hypervisor=Hyper-V, manufacturer=Microsoft Corporation, model=Virtual Machine, vm_name=ERP-DB, vm_host=HOST06"
DELL = "kind=physical, manufacturer=Dell Inc., model=PowerEdge T550"


# -- what the host is asked --------------------------------------------------------------------------------------------------------- #
def _linux(tmp_path, maker, model, *, seen="", kvp=None):
    dmi = tmp_path / "dmi"
    dmi.mkdir()
    for name, text in (("sys_vendor", maker), ("product_name", model)):
        if text is not None:
            (dmi / name).write_text(text + "\n", encoding="utf-8")
    pool = tmp_path / "kvp"
    if kvp is not None:
        pool.write_bytes(b"".join(k.encode().ljust(512, b"\0") + v.encode().ljust(2048, b"\0") for k, v in kvp))
    done = subprocess.run([BASH, (COLLECTORS / "os/linux/010_os_info.sh").as_posix()], capture_output=True, text=True, timeout=60,
                          env={**os.environ, "DMI_DIR": dmi.as_posix(), "KVP_FILE": pool.as_posix(), "DETECT_VIRT": seen})
    [row] = [row for row in json.loads(done.stdout) if row["metric_item"] == "machine"]
    return row["metric_value"], inventory_health.parse_os_kv(row["message"])


needs_bash = pytest.mark.skipif(not BASH, reason="the collector is shell")


@needs_bash
def test_a_hyper_v_guest_names_itself_and_its_host_where_the_exchange_service_runs(tmp_path):
    kind, facts = _linux(tmp_path, "Microsoft Corporation", "Virtual Machine", seen="microsoft",
                         kvp=[("HostName", "HOST06"), ("PhysicalHostName", "HOST06"), ("VirtualMachineId", "7-7"), ("VirtualMachineName", "ERP-DB")])
    assert (kind, facts["hypervisor"], facts["vm_name"], facts["vm_host"]) == ("virtual", "Hyper-V", "ERP-DB", "HOST06")


@needs_bash
@pytest.mark.parametrize("maker, model, seen, hypervisor, why", [
    ("Microsoft Corporation", "Virtual Machine", "microsoft", "Hyper-V", "hv_kvp_daemon"),
    ("VMware, Inc.", "VMware Virtual Platform", "vmware", "VMware", "does not tell"),
    ("QEMU", "Standard PC (i440FX + PIIX, 1996)", "kvm", "KVM", "does not tell"),
    ("Some Cloud", "c5.large", "amazon", "amazon", "does not tell")])
def test_a_guest_that_is_not_told_its_name_says_why(tmp_path, maker, model, seen, hypervisor, why):
    kind, facts = _linux(tmp_path, maker, model, seen=seen)
    assert (kind, facts["hypervisor"]) == ("virtual", hypervisor) and why in facts["names"] and "vm_name" not in facts


@needs_bash
def test_a_physical_host_is_its_maker_and_model_and_silence_is_unknown(tmp_path):
    kind, facts = _linux(tmp_path, "Dell Inc.", "PowerEdge T550", seen="none")
    assert kind == "physical" and (facts["manufacturer"], facts["model"]) == ("Dell Inc.", "PowerEdge T550")
    (tmp_path / "x").mkdir()
    assert _linux(tmp_path / "x", None, None)[0] == "unknown"


def test_no_script_takes_a_running_hypervisor_for_a_virtual_machine():
    """`HypervisorPresent` is True on a physical host with the Hyper-V role, and on a PC with WSL; SQL Server says HYPERVISOR there."""
    windows = (COLLECTORS / "os/windows/010_os_info.ps1").read_text(encoding="utf-8")
    assert "$cs.HypervisorPresent" not in windows and "Guest\\Parameters" in windows
    build = (COLLECTORS / "sqlserver/123_sqlserver_build_support.sql").read_text(encoding="utf-8")
    assert "container_type_desc FROM sys.dm_os_sys_info" in build and "virtual_machine_type_desc" not in build


# -- the words ---------------------------------------------------------------------------------------------------------------------- #
@pytest.mark.parametrize("message, said", [
    (HYPERV, "Virtual machine · Hyper-V · ERP-DB on the physical host HOST06"),
    (DELL, "Physical server · Dell Inc. PowerEdge T550"),
    ("kind=virtual, hypervisor=VMware, manufacturer=VMware Inc., model=VMware7 1, names=VMware does not tell a machine its own name or its host",
     "Virtual machine · VMware · its name on the physical host is not readable from inside: VMware does not tell a machine its own name or its host"),
    ("kind=unknown, manufacturer=not read, model=not read", "not known: the firmware names no manufacturer and no model"), ("", "")])
def test_the_machine_in_one_line(message, said):
    assert server_place.machine_text(inventory_health.parse_os_kv(message)) == said


# -- the three lines ---------------------------------------------------------------------------------------------------------------- #
AT = "2026-12-26T03:00:00Z"


def _map(*rows):
    return {(code, item): {"metric_code": code, "metric_item": item, "metric_value": value, "message": message, "status": "OK", "collected_at": AT}
            for code, item, value, message in rows}


def _host(message=HYPERV, name="ERP-SQL"):
    return [("OS_INFO", "hostname", name, f"hostname={name}"), ("OS_INFO", "machine", "virtual", message)]


def _entry(db_type="sqlserver", port=1433, **more):
    return {"db_type": db_type, "port": port, "cmd_access": {"enabled": True}, **more}


def _lines(rows):
    return {row[0]: tuple(row[1:]) for row in rows}


@pytest.mark.parametrize("db_type, port, held", [
    ("sqlserver", 1433, ("owner:tcp:1433", "MSSQLSERVER", "the program that holds tcp:1433")),
    ("postgresql", 5432, ("owner:tcp:5432", "postgres", "the program that holds tcp:5432")),
    ("oracle", 1521, ("dynamic:tcp:OracleTNSListener", "any", "protocol=tcp, port=1521 2481, scope=any, program=OracleTNSListener"))])
@pytest.mark.parametrize("machine, said", [(HYPERV, "ERP-DB on the physical host HOST06"), (DELL, "Physical server · Dell Inc. PowerEdge T550")])
def test_every_engine_shows_its_hosts_name_its_machine_and_that_it_is_installed_there(db_type, port, held, machine, said):
    lines = _lines(inventory_health.build_place(_map(*_host(machine), ("SECURITY_HOST_LISTENERS", *held)), _entry(db_type, port)))
    assert lines["Host name"] == ("ERP-SQL",) and said in lines["Machine"][0]
    assert lines["Database runs"][0].startswith("installed on the operating system: ") and f"holds port {port}" in lines["Database runs"][0]


def test_a_database_in_docker_names_its_container_though_its_host_is_another_entry():
    host = _map(*_host(), ("SECURITY_HOST_LISTENERS", "published:tcp:5433", "any, store", "protocol=tcp, port=5433, scope=any, program=container store, container_port=5432"),
                ("SECURITY_HOST_LISTENERS", "owner:tcp:5433", "docker-proxy", "the program that holds tcp:5433"))
    database = _map(("INSTANCE_STATUS", "store", "OPEN", "version=18.7"))
    machines = inventory_health._by_machine({"HOST": ("192.0.2.5", host), "PG": ("192.0.2.5", database)})
    lines = _lines(inventory_health.build_place(database, _entry("postgresql", 5433), machines["192.0.2.5"]))
    assert lines["Database runs"] == ("in the container store: port 5433 of the host is published for it",)
    assert lines["Host name"] == ("ERP-SQL",) and "HOST06" in lines["Machine"][0]


def test_a_container_that_shares_the_hosts_network_is_never_called_installed():
    held = ("SECURITY_HOST_LISTENERS", "owner:tcp:1433", "sqlservr", "the program that holds tcp:1433")
    shared = ("OS_CONTAINER_INVENTORY", "container:node-1", "running", "name=node-1, image=mssql, network=host")
    said = _lines(inventory_health.build_place(_map(*_host(), held, shared), _entry()))["Database runs"][0]
    assert said.startswith("not certain") and "node-1" in said
    known = _map(*_host(), held, shared, ("SQL_BUILD_SUPPORT", "container", "LINUX CONTAINER", "container=LINUX CONTAINER"))
    assert _lines(inventory_health.build_place(known, _entry()))["Database runs"] == (
        "in a Linux container, by SQL Server's own word: node-1, which shares the host's network",)


def test_what_only_the_inventory_states_is_marked_as_stated():
    assert _lines(inventory_health.build_place(_map(*_host()), _entry(container_name="lab-pg")))["Database runs"] == ("in the container lab-pg", "static")


def test_a_host_nobody_can_sign_in_to_says_so_and_the_engine_still_names_it():
    entry = _entry(cmd_access={"enabled": False})
    lines = _lines(inventory_health.build_place(_map(("INSTANCE_STATUS", "X", "ONLINE", "instance=X; machine=ERP-CLUSTER; physical=ERP-NODE2")), entry))
    assert lines["Host name"] == ("ERP-NODE2, by the engine's own word",)
    assert lines["Machine"] == lines["Database runs"] == (server_place.UNREAD_HOST,)
    inside = _map(("INSTANCE_STATUS", "X", "ONLINE", "instance=X; machine=3f2a; physical=3f2a"), ("SQL_BUILD_SUPPORT", "container", "LINUX CONTAINER", ""))
    assert _lines(inventory_health.build_place(inside, entry))["Host name"] == (server_place.UNREAD_HOST,), "a container's name is not the host's"


def test_a_host_with_no_database_has_two_lines_and_before_the_first_night_says_when():
    lines = _lines(inventory_health.build_place(_map(("OS_INFO", "hostname", "FILES-1", "hostname=FILES-1")), _entry("host", None)))
    assert lines == {"Host name": ("FILES-1",), "Machine": (server_place.UNREAD_YET,)}


def test_the_server_page_has_them_beside_its_operating_system_and_once():
    place = [["Host name", "ERP-SQL"], ["Machine", "Physical server"], ["Database runs", "in the container x", "static"]]
    page = server_sections.build_server_detail({"company": "A", "platform": "SQL Server 2022", "os": "Windows", "ramGB": 64, "place": place,
                                                "detail": [*place, ["Edition", "Standard"]]})
    labels = [row[0] for row in page["facts"]]
    at = labels.index("Host name")
    assert labels[at - 1] == "Operating system" and labels[at:at + 3] == ["Host name", "Machine", "Database runs"]
    assert labels.count("Machine") == 1 and page["facts"][at + 2][2] == "static" and "Edition" in labels


# -- the whole way: a stored reading to the page ------------------------------------------------------------------------------------- #
def test_what_the_store_holds_reaches_the_page_through_every_step_between(monkeypatch):
    """Each step passed its own test and the live page had none of the three lines: the merge into the inventory file copies the blocks
    it knows by name, and this one was not among them. So the readings go in here as rows and come out as the page's facts."""
    rows = [{"server_id": sid, "ip": "192.0.2.5", **row} for sid, read in (
        ("ERP-HOST", _map(*_host(), ("SECURITY_HOST_LISTENERS", "published:tcp:5433", "any, store", "protocol=tcp, port=5433, scope=any, program=container store"))),
        ("ERP-PG", _map(("INSTANCE_STATUS", "store", "OPEN", "version=18.7")))) for row in read.values()]
    servers = inventory_health.index_by_server(rows)
    machines = inventory_health._by_machine(servers)
    records = {"ERP-HOST": _entry("host", None), "ERP-PG": _entry("postgresql", 5433)}
    overlay = {"servers": [inventory_health.build_server_overlay(sid, ip, code_map, record=records[sid], machine=machines[ip], db_type=records[sid]["db_type"])
                           for sid, (ip, code_map) in servers.items()]}
    kept = {"servers": [{"server_id": sid, "ip": "192.0.2.5", "databases": [{"db_type": records[sid]["db_type"]}] if sid == "ERP-PG" else []} for sid in records]}
    assert inventory_render._merge_overlay(json.loads(json.dumps(overlay)), kept) == 2
    _scope, models = inventory_report.build_models(kept)
    pages = {model["server_id"]: _lines(server_sections.build_server_detail(model)["facts"]) for model in models}

    for facts in pages.values():
        assert facts["Host name"] == ("ERP-SQL",) and facts["Machine"] == ("Virtual machine · Hyper-V · ERP-DB on the physical host HOST06",)
    assert pages["ERP-PG"]["Database runs"][0].startswith("in the container store") and "Database runs" not in pages["ERP-HOST"]


def test_no_block_of_a_servers_reading_stops_at_the_merge():
    """The fourth block left out of the list since 0.28: whatever the reading builds is named there, or the page never has it."""
    built = set(inventory_health.build_server_overlay("S", "192.0.2.5", {})) - {"server_id", "ip"}
    assert built <= set(inventory_render.HEALTH_BLOCKS), sorted(built - set(inventory_render.HEALTH_BLOCKS))
