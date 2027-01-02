"""What must be true of what a server's page says of its security: each list by itself, and one list held to another.

A list that is wrong here is worse than one that is missing. *Firewall on* over a port said to be open to everybody, an
antivirus that is *on* beside a table that says nothing looks for malware, a door that stands open with no word on it: each was
or could be a sentence somebody acts on. Two lists come from two collectors that ask the host in two ways, so each is a second
count of the other: the ports say what the firewall lets in, the services what listens, the logins who is an administrator.

A rule is a function of the page's data for one server. It yields a sentence for each thing that is not so. :data:`RULES` has
one a subject; :data:`DANGERS` is what may not stand on a page without a remark.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any

Faults = Iterator[str]
RULES: dict[str, Callable[[dict[str, Any]], Faults]] = {}
EVERYBODY = "every address"
#: Doors that hand over a password in the clear, or the whole desktop, or the host.
OLD_DOORS = {21, 23, 512, 513, 514, 2375, 5800, 5900, 5901}


def rule(subject: str):
    def keep(function):
        RULES[subject] = function
        return function
    return keep


def faults(subject: str, data: dict[str, Any]) -> list[str]:
    return list(RULES[subject](data))


def table(data: dict[str, Any], key: str) -> dict[str, Any] | None:
    return next((one for one in data["tables"] if one["key"] == key), None)


def rows(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The cells of a list's rows, each with its ``remark``; none for a server that has no such list."""
    found = table(data, key)
    return [{**row["cells"], "remark": row["remark"]} for row in found["rows"]] if found else []


def head(data: dict[str, Any], key: str) -> dict[str, str]:
    """``{name: value}`` of what the list says of itself: ``firewall=on, dynamic_range=...``."""
    found = table(data, key)
    parts = re.split(r" \| | · |, (?=\w+=)", found["summary"]) if found else []
    return {name.strip(): value.strip() for name, sign, value in (part.partition("=") for part in parts) if sign}


def doors(one: dict[str, Any]) -> list[int]:
    """The ports of a row: a service of the system may hold several, and they are one row."""
    return [int(float(port)) for port in str(one["port"]).split()]


def door(one: dict[str, Any]) -> str:
    return f"{one['protocol']} {' '.join(map(str, doors(one)))}"


def _counts(what: str, said: str | None, counted: int) -> Faults:
    if said is not None and said.replace(",", "").isdigit() and int(said.replace(",", "")) != counted:
        yield f"{what}: says {said}, and there are {counted}"


# ------------------------------------------------------------------------------- doors: ports and the firewall
@rule("ports")
def _ports(data):
    listed, said = rows(data, "ports"), head(data, "ports")
    yield from _counts("ports on every address", said.get("on_every_address"), sum(one["scope"] == "any" for one in listed))
    yield from _counts("ports the firewall lets everybody to", said.get("let_in_from_every_address"),
                       sum(str(one["let_in"]).startswith(EVERYBODY) for one in listed))
    twice = [door for door, times in Counter((one["protocol"], one["port"], one["scope"]) for one in listed).items() if times > 1]
    if twice:
        yield f"listed twice: {twice[:4]}"
    for one in listed:
        if (one["scope"] == "loopback") != (one["let_in"] == "this host alone"):
            yield f"{door(one)}: listens on {one['scope']}, and the firewall lets in {one['let_in']}"
        if not str(one["program"]).strip():
            yield f"{door(one)}: nobody says which program"


@rule("firewall")
def _firewall(data):
    listed, state = rows(data, "ports"), head(data, "ports").get("firewall")
    if not listed:
        return
    of_the_networks = [one for one in rows(data, "defences") if one["kind"] == "firewall"]
    in_use = [one["state"] for one in of_the_networks if one.get("in_use_now") == "yes"] or [one["state"] for one in of_the_networks]
    if state not in ("on", "off"):
        yield f"the ports do not say whether the firewall is on: {state}"
    if in_use and state == "on" and "off" in in_use or in_use and state == "off" and "off" not in in_use:
        yield f"the ports say the firewall is {state}, and on the networks in use it is {in_use}"
    for one in listed:
        if one["scope"] == "loopback":
            continue
        open_by_it = one["let_in"] == f"{EVERYBODY}: the firewall is off"
        if (state == "off") != open_by_it:
            yield f"{door(one)}: the firewall is {state}, and it lets in {one['let_in']}"


@rule("remote desktop")
def _remote_desktop(data):
    door = next((one for one in rows(data, "defences") if one["what"] == "Remote Desktop"), None)
    listens = [one for one in rows(data, "ports") if one["protocol"] == "tcp" and 3389 in doors(one)]
    if door and listens and door["state"] == "on" and door["let_in"] != listens[0]["let_in"]:
        yield f"Remote Desktop lets in {door['let_in']}, and its port {listens[0]['let_in']}"
    if door and door["state"] == "off" and listens:
        yield "Remote Desktop is off, and its port listens"


@rule("the database's own port")
def _own_port(data):
    engine = [one for one in rows(data, "ports") if re.match(r"(?i)mssqlserver|mssql\$|postgres|sqlservr|oracle|tnslsnr", str(one["program"]))]
    if rows(data, "ports") and rows(data, "highest_rights") and not [one for one in engine if one["scope"] != "loopback"]:
        yield "an engine this page reads over the network, and no port of it is listed"


# ------------------------------------------------------------------------------- what runs: services, what starts, what is called
@rule("services")
def _services(data):
    listed, said = rows(data, "services"), head(data, "services")
    yield from _counts("services running", said.get("running"), len(listed))
    if said.get("total") and int(said["running"]) + int(said["not_running"]) != int(said["total"]):
        yield f"{said['running']} running and {said['not_running']} not, of {said['total']}"
    twice = [name for name, times in Counter(one["item"] for one in listed).items() if times > 1]
    if twice:
        yield f"listed twice: {twice[:4]}"


@rule("processes behind the ports")
def _behind_the_ports(data):
    """What listens is what runs: the ports are read from the network's table, the services from the service manager."""
    running = {str(one["item"]).lower() for one in rows(data, "services")}
    if not running:
        return
    for one in rows(data, "ports"):
        for name in str(one.get("services") or "").split():
            if name.lower() not in running:
                yield f"{door(one)} is held by the service {name}, which is not among those that run"


@rule("what starts by itself")
def _autostart(data):
    listed, said = rows(data, "autostart"), head(data, "autostart")
    if not listed:
        return
    own = [one for one in listed if not str(one["what"]).startswith("(")]
    if int(said["listed"]) > len(own):
        yield f"{said['listed']} listed, and there are {len(own)}"
    if said.get("not_read") not in (None, "nothing") and not table(data, "autostart")["notRead"]:
        yield f"not read, and the list does not say so: {said['not_read']}"
    if int(said["warnings"]) > sum(bool(one["remark"]) for one in listed):
        yield f"{said['warnings']} warnings, and fewer remarks"


@rule("what the host calls")
def _connections(data):
    listed, said = rows(data, "connections"), head(data, "connections")
    yield from _counts("connections opened", said.get("opened"), round(sum(one["connections"] or 0 for one in listed)))
    if listed and int(said["public_addresses"]) and not [one for one in listed if one["kind"] == "public"]:
        yield f"{said['public_addresses']} public addresses, and none is listed"
    if said.get("watched_seen") not in (None, "0") and not [one for one in listed if one["watched"] == "yes" and one["remark"]]:
        yield "a watched address was called, and no row says so"


# ------------------------------------------------------------------------------- what guards it: the antivirus and what it found
@rule("antivirus")
def _antivirus(data):
    if not rows(data, "defences"):
        return
    guards = [one for one in rows(data, "defences") if one["kind"] == "antivirus"]
    found = rows(data, "threats")
    nobody_looks = [one for one in found if one["what"] == "none" and one["became"] == "none found"]
    said = head(data, "threats").get("read_from", "")
    on = [one["what"] for one in guards if one["state"] == "on" and "Tamper" not in one["what"]]
    if on and nobody_looks:
        yield f"{on} is on, and the threats say that nothing looks for malware"
    if not on and not nobody_looks and said == "nothing":
        yield "no antivirus is on, and the threats do not say that nobody looks"
    if any("Defender" in name for name in on) and "Defender" not in said:
        yield f"Defender is on, and what it found was read from {said}"
    for one in guards:
        if one["what"] == "Microsoft Defender" and one["state"] == "on" and not re.search(r"signatures \d+ day", str(one["detail"])):
            yield "Defender is on, and nobody says how old its signatures are"


@rule("threats")
def _threats(data):
    listed, said = rows(data, "threats"), head(data, "threats")
    warned = sum(bool(one["remark"]) for one in listed)
    if int(said.get("still_standing") or 0) > warned:
        yield f"{said['still_standing']} threats still stand, and {warned} rows have a remark"


# ------------------------------------------------------------------------------- who gets in
@rule("sessions")
def _sessions(data):
    listed, said = rows(data, "sessions"), head(data, "sessions")
    yield from _counts("sessions of domain administrators", said.get("domain_admins"), sum(one["power"] == "domain admin" for one in listed))
    if int(said.get("left_behind") or 0) > sum(one["power"] == "domain admin" and one["state"] == "disconnected" for one in listed):
        yield f"{said['left_behind']} left behind, and fewer are listed"


@rule("accounts of the host")
def _accounts(data):
    """Who is signed in is somebody the host has, and one that is switched on."""
    listed = rows(data, "accounts")
    twice = [name for name, times in Counter(str(one["account"]).lower() for one in listed).items() if times > 1]
    if twice:
        yield f"listed twice: {twice[:4]}"
    known = {str(one["account"]).lower(): one for one in listed}
    machines = {name.split("\\")[0] for name in known if "\\" in name}
    for one in rows(data, "sessions"):
        name = str(one["account"]).lower()
        if name.split("\\")[0] in machines and (name not in known or known[name].get("switched_on") == "no"):
            yield f"{one['account']} is signed in, and among the accounts it is {'switched off' if name in known else 'missing'}"


@rule("credentials kept")
def _credentials(data):
    listed, said = rows(data, "credentials"), head(data, "credentials")
    yield from _counts("passwords of domain administrators", said.get("domain_admins"), sum(one.get("power") == "domain admin" for one in listed))


@rule("shares")
def _shares(data):
    listed, said = rows(data, "shares"), head(data, "shares")
    yield from _counts("shares anyone writes to", said.get("anyone_writes"), sum(one["value"] == "anyone writes" for one in listed))


@rule("failed logons")
def _logons(data):
    listed, said = rows(data, "logons"), head(data, "logons")
    if not listed:
        return
    audited = said.get("failed_logons") != "not audited"
    if not audited and not [one for one in listed if one["kind"] == "audit policy" and one["remark"]]:
        yield "no failed logon is written down, and no row says so"
    if not audited and not table(data, "logons")["notRead"]:
        yield "no failed logon can be counted, and the list does not say that it was not read"
    if "covers_seconds" in said and int(said["covers_seconds"]) < int(said["window_seconds"]) and said.get("cut") == "no" and "log_begins" not in said:
        yield f"covers {said['covers_seconds']} s of {said['window_seconds']}, and does not say why"


@rule("failed logins of the engine")
def _instance_logons(data):
    listed, said = rows(data, "instance_logons"), head(data, "instance_logons")
    yield from _counts("failed logins of a day", said.get("total_failed_24h"), round(sum(one["times"] or 0 for one in listed)))


@rule("highest rights")
def _highest_rights(data):
    """Two collectors: the list of the highest rights and the logins of *Access*."""
    listed, said = rows(data, "highest_rights"), head(data, "highest_rights")
    if not listed:
        return
    yield from _counts("grants", said.get("grants"), len(listed))
    holders = {one["holder"] for one in listed if one["right"] == "sysadmin"}
    logins = {one["name"] for one in data["access"]["logins"] if "sysadmin" in one["roles"]}
    yield from _counts("sysadmins", said.get("sysadmin"), len(holders))
    if holders != logins:
        yield f"sysadmin in one list alone: {sorted(holders ^ logins)[:5]}"


@rule("the engine's defences")
def _instance_defences(data):
    said = head(data, "instance_defences")
    if said.get("encrypted") and int(said["encrypted"]) > int(said["connections_over_the_network"]):
        yield f"{said['encrypted']} encrypted of {said['connections_over_the_network']} connections"
    door = {re.sub(r"^linked server ", "", str(one["what"])) for one in rows(data, "instance_defences") if str(one["what"]).startswith("linked server ")}
    links = {one["name"] for one in data["linkedServers"]}
    if door - links:
        yield f"a door to a linked server the page does not list: {sorted(door - links)[:4]}"


@rule("rights on a database")
def _database_grants(data):
    logins = {str(one["name"]).split("@")[0].lower() for one in data["access"]["logins"]} | {"public"}
    unknown = sorted({str(one["grantee"]) for one in rows(data, "database_grants") if str(one["grantee"]).lower() not in logins})
    if unknown:
        yield f"a right held by somebody *Access* does not list: {unknown[:4]}"


@rule("containers")
def _containers(data):
    """A port a container publishes is one the host listens on."""
    listed, said = rows(data, "containers"), head(data, "containers")
    yield from _counts("containers", said.get("of"), len(listed))
    yield from _counts("containers running", said.get("running"), sum(one["value"] == "running" for one in listed))
    open_here = {number for one in rows(data, "ports") for number in doors(one)}
    published = {int(number): one["name"] for one in listed if one["value"] == "running" for number in re.findall(r"(\d+)->", str(one.get("ports") or ""))}
    if open_here and set(published) - open_here:
        yield f"published by a container, and not among the ports: { {number: name for number, name in published.items() if number not in open_here} }"


# ------------------------------------------------------------------------------- nothing dangerous stands without a word
def _nobody_guards(data, kind: str) -> bool:
    """A host where no guard of ``kind`` is on, whatever the system calls it."""
    guards = [one for one in rows(data, "defences") if one["kind"] == kind]
    if kind == "antivirus":
        return any(one["what"] == "none" and one["became"] == "none found" for one in rows(data, "threats"))
    in_use = [one for one in guards if one.get("in_use_now") == "yes"] or guards
    return bool(in_use) and all(one["state"] == "off" for one in in_use)


#: ``(what it is, which list, which of its rows)``: each such row has a remark.
DANGERS: tuple[tuple[str, str, Callable[[dict[str, Any]], bool]], ...] = (
    ("an old door open to the network", "ports", lambda one: one["protocol"] == "tcp" and OLD_DOORS & set(doors(one)) and one["scope"] != "loopback"),
    ("a program for remote control", "services", lambda one: bool(re.match(r"(?i)tvnserver|ultravi|teamviewer|anydesk|winvnc|vncserver|rustdesk|radmin|a1agent", str(one["item"])))),
    ("Tamper Protection off", "defences", lambda one: "Tamper Protection" in one["what"] and one["state"] == "off"),
    ("SMB 1", "defences", lambda one: one["what"] == "file sharing, SMB 1" and one["state"] == "on"),
    ("Remote Desktop that does not ask first who one is", "defences", lambda one: "(NLA)" in one["what"] and one["state"] == "not asked first"),
    ("an account nobody locks", "defences", lambda one: one["state"] == "never locked"),
    ("an empty password taken", "defences", lambda one: one["state"] == "none at all is taken"),
    ("a share anyone writes to", "shares", lambda one: one["value"] == "anyone writes"),
    ("a domain administrator signed in", "sessions", lambda one: one["power"] == "domain admin"),
    ("a domain administrator's password kept here", "credentials", lambda one: one.get("power") == "domain admin"),
    ("failed logons nobody writes down", "logons", lambda one: one["kind"] == "audit policy" and one["value"] == "off"),
    ("sa switched on", "highest_rights", lambda one: one["right"] == "the first login (sa)" and one["value"] == "enabled"),
    ("a linked server that takes everybody", "instance_defences", lambda one: str(one["state"]).startswith("everybody as")),
    ("connections that need not be encrypted", "instance_defences", lambda one: one["what"] == "encryption of every connection" and one["state"] == "off"),
    ("an administrator who is switched off", "accounts", lambda one: (one.get("switched_on"), one.get("administrator")) == ("no", "yes")
     and not str(one["account"]).lower().endswith("\\administrator")),  # Windows' own cannot be taken out of its group
    ("an account that has no password", "accounts", lambda one: one.get("password") == "none"),
    ("Analysis Services that lets in who does not say who he is", "analysis_services", lambda one: one["what"] == "who does not say who he is" and one["state"] == "let in"),
    ("commands of the system from SQL", "instance_settings", lambda one: one["item"] == "xp_cmdshell" and str(one["value"]) == "1"),
    ("a way out of the engine switched on", "instance_settings", lambda one: one["item"] in ("Ole Automation Procedures", "Ad Hoc Distributed Queries") and str(one["value"]) == "1"),
    ("a container that is root on its host", "containers", lambda one: one.get("on_the_host") == "root"),
)


@rule("nothing dangerous without a remark")
def _dangers(data):
    for what, key, dangerous in DANGERS:
        for one in rows(data, key):
            if dangerous(one) and not one["remark"]:
                yield f"{what}, and no remark: {one.get('what') or one.get('item') or one.get('port') or one.get('name')}"
    for kind in ("firewall", "antivirus"):
        told = [one for one in rows(data, "defences") if one["kind"] == kind and one["remark"]] + (
            [one for one in rows(data, "threats") if one["remark"]] if kind == "antivirus" else [])
        if _nobody_guards(data, kind) and not told:
            yield f"no {kind} at work on this host, and no remark"
