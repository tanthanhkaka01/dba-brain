"""What must be true of each block of the server page, whatever server it is of: one rule book, read by two kinds of test.

A block states a number and lists the rows it counted; it grades a server and shows what it graded it by; it is sorted, and
says by what. Each of these can be held against the block itself, with no second source: a head that says 25 over 20 rows was
a fault of this page (2.11.0.28), and so was *none projected to fill* over a disk with 64 days left (.75). The rules are run
on a made-up estate by the suite, and by whoever asks on the pages of real servers (``tests_estate``).

A rule is a function of the page's data for one server (``server-metrics_<server>.json``) and its entry in the page's list of
servers. It yields a sentence for each thing that is not so, and nothing for a block that is as it should be. One per block of
``lib.report_blocks``, by its code: :data:`RULES`.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any

Faults = Iterator[str]
#: The page states a figure of a chart to two decimals and draws it as it was read.
ROUNDED = .0051
RANK = {"CRITICAL": 3, "ERROR": 3, "WARNING": 2, "OK": 1, "LOGGING": 1}
ENGINES = ("sqlserver", "oracle", "postgresql", "mysql", "host")
RULES: dict[str, Callable[[dict[str, Any], dict[str, Any]], Faults]] = {}


def rule(code: str):
    def keep(function):
        RULES[code] = function
        return function
    return keep


def faults(code: str, data: dict[str, Any], server: dict[str, Any]) -> list[str]:
    return list(RULES[code](data, server))


def _counts(what: str, said: Any, counted: Any) -> Faults:
    if said != counted:
        yield f"{what}: says {said}, and there are {counted}"


def _near(what: str, said: float | None, worked_out: float | None, *, within: float) -> Faults:
    if said is not None and worked_out is not None and abs(said - worked_out) > within:
        yield f"{what}: says {said}, and it is {round(worked_out, 2)}"


def _worst_first(what: str, severities: list[str]) -> Faults:
    ranks = [RANK.get(str(one).upper(), 0) for one in severities]
    if ranks != sorted(ranks, reverse=True):
        yield f"{what}: not worst first: {severities}"


def _twice(what: str, names: list) -> Faults:
    more = [name for name, times in Counter(names).items() if times > 1]
    if more:
        yield f"{what}: listed twice: {more[:5]}"


# ------------------------------------------------------------------------------- who it is, and how it is
@rule("title")
def _title(data, server):
    if not server["name"] or not server["file"].startswith("server-metrics_"):
        yield f"the page cannot name the server: {server}"
    if server["name"].lower().replace("_", "-") not in server["file"].replace("_", "-"):
        yield f"{server['file']} is not the file of {server['name']}"


@rule("restarts")
def _restarts(data, server):
    said = server.get("restart") or ""
    if said and server["name"] not in said:
        yield "the restart told is another server's"
    if said and "Restarted in the last" not in said and "restarted cleanly" not in said:
        yield f"a restart block that tells of no restart: {said[:80]}"


@rule("picker")
def _picker(data, server):
    if server["engine"] not in (*ENGINES, "other"):
        yield f"no section for the engine {server['engine']}"
    yield from _counts("the dot of the picker, held to the verdict", server["status"], data["health"]["status"])


@rule("collection")
def _collection(data, server):
    state = data["collection"]
    if state and not state.get("off") and not state.get("collectorsOff"):
        yield "a notice about nothing that is off"
    for one in state.get("collectorsOff") or []:
        if not one.get("collector"):
            yield "a collector that is off and not named"


@rule("verdict")
def _verdict(data, server):
    health = data["health"]
    worst = [problem["severity"] for problem in data["problems"]] + [one["severity"] for one in health["findings"]]
    if not health["stale"] and "CRITICAL" in worst and health["status"] not in ("CRITICAL",) and not health["standingDebt"]:
        yield f"{health['status']} over a CRITICAL finding"
    if health["critical"] and "CRITICAL" not in worst:
        yield f"{health['critical']} critical, and none is listed"
    if health["criticalSilenced"] > health["critical"] or health["warningSilenced"] > health["warning"]:
        yield "more are silenced than there are"
    yield from _counts("metrics seen", health["metricsSeen"], data["freshness"]["seen"])
    yield from _counts("metrics not collected", len(health["metricsNotCollected"]), len(data["freshness"]["notCollected"]))
    if not 0 <= health["score"] <= 100:
        yield f"a score of {health['score']}"
    if health["stale"] != (health["ageSeconds"] is None or health["ageSeconds"] > health["staleAfterSeconds"]):
        yield f"stale is {health['stale']} at {health['ageSeconds']} s of {health['staleAfterSeconds']}"


@rule("server")
def _server(data, server):
    detail = data["serverDetail"]
    yield from _twice("facts", [fact[0] for fact in detail["facts"]])
    for name, value, *_where_from in detail["facts"] + detail["host"] + detail["config"]:
        if str(value).strip() in ("", "None", "nan"):
            yield f"{name}: nothing is said of it"
    yield from _twice("services", [one["name"] for one in detail["services"]])
    for what, most in (("topCpu", "cpu_percent"), ("topMemory", "memory_mb")):
        figures = [one[most] for one in detail[what] if one[most] is not None]
        if figures != sorted(figures, reverse=True):
            yield f"{what}: not the most first"


@rule("status")
def _status(data, server):
    areas = data["areas"]
    yield from _twice("areas", [area["key"] for area in areas])
    for area in areas:
        if area["status"] in ("OK", "WARNING", "CRITICAL") and not str(area["value"]).strip():
            yield f"{area['label']}: graded {area['status']} with no value"
        if area["status"] in ("WARNING", "CRITICAL") and not area["threshold"].strip():
            yield f"{area['label']}: graded and its rule is not said"
        if isinstance(area["collectedAt"], int) and area["collectedAt"] > data["health"]["lastCollected"]:
            yield f"{area['label']}: read after the newest sample of the server"


# ------------------------------------------------------------------------------- what needs doing
@rule("problems")
def _problems(data, server):
    problems = data["problems"]
    yield from _worst_first("problems", [one["severity"] for one in problems])
    yield from _twice("problems", [one["code"] for one in problems])
    for one in problems:
        yield from _counts(f"{one['code']} items", one["count"], len(one["items"]))
        if one["severity"] != max((item["severity"] for item in one["items"]), key=lambda word: RANK.get(word, 0), default=one["severity"]):
            yield f"{one['code']}: {one['severity']}, and its worst item is not"
        if not one["action"].strip():
            yield f"{one['code']}: nothing is said of what to do"


@rule("coverage")
def _coverage(data, server):
    fresh = data["freshness"]
    yield from _counts("metrics seen", fresh["seen"], len(fresh["metrics"]))
    yield from _counts("metrics expected", fresh["expected"], fresh["seen"] + len(fresh["notCollected"]))
    states = Counter(one["state"] for one in fresh["metrics"])
    yield from _counts("late metrics", len(fresh["late"]), states["LATE"])
    yield from _counts("failed metrics", len(fresh["failed"]), states["FAILED"])
    for one in fresh["metrics"]:
        if one["state"] == "OK" and one["ageSeconds"] and one["lateAfterSeconds"] and one["ageSeconds"] > one["lateAfterSeconds"]:
            yield f"{one['code']}: called in time at {one['ageSeconds']} s of {one['lateAfterSeconds']}"


# ------------------------------------------------------------------------------- what it does
def _windows(rows: list[dict], keys: set[str]) -> Faults:
    for row in rows:
        for key, value in row["values"].items():
            if key not in keys:
                yield f"{row.get('label') or row.get('item')}: a figure of {key}, a window nobody declared"
            for name in ("total", "perSecond", "seconds", "sharePct"):
                if value.get(name) is not None and value[name] < 0:
                    yield f"{row.get('label') or row.get('item')}: {value[name]} in {key}"
            if row.get("unit") == "pct" and value.get("total") is not None and value["total"] > 100.5:
                yield f"{row['label']}: {value['total']} % in {key}"


@rule("workload")
def _workload(data, server):
    work = data["workload"]
    if not work["available"]:
        return
    keys = {one["key"] for one in work["windows"]}
    yield from (fault for group in work["groups"] for fault in _windows(group["rows"], keys))
    yield from _windows(work["waits"], keys)
    for key in keys:
        share = sum(one["values"].get(key, {}).get("sharePct") or 0 for one in work["waits"])
        if share > 100.9:
            yield f"the waits of {key} are {share:.1f} % of all"
    if not set(work["shownWindows"]) <= keys:
        yield f"shows {work['shownWindows']} of {sorted(keys)}"


@rule("log")
def _log(data, server):
    for window in data["attribution"]["log"].get("windows") or []:
        for name in ("sharePct", "stallSharePct"):
            share = sum(one.get(name) or 0 for one in window["databases"])
            if share > 100.9:
                yield f"{name} of {window['key']} adds up to {share:.1f}"
        written = [one["logMb"] for one in window["databases"]]
        if written != sorted(written, reverse=True):
            yield f"{window['key']}: not the most written first"
        yield from _twice(f"databases of {window['key']}", [one["database"] for one in window["databases"]])


@rule("queries")
def _queries(data, server):
    block = data["attribution"]["queries"]
    if not block.get("available"):
        return
    asked = {one["key"] for one in block["rankings"]}
    for window in block["windows"]:
        for key, rows in (window.get("rankings") or window.get("top") or {}).items():
            if key not in asked:
                yield f"{window['key']}: ranked by {key}, which the page does not offer"
            if len(rows) > block["topN"]:
                yield f"{window['key']} by {key}: {len(rows)} of the first {block['topN']}"


@rule("memory")
def _memory(data, server):
    for group in data["workload"]["memory"].get("groups") or []:
        for row in group["rows"]:
            for key, value in row["values"].items():
                if None not in (value["min"], value["avg"], value["max"]) and not value["min"] - .01 <= value["avg"] <= value["max"] + .01:
                    yield f"{row['label']} in {key}: {value['avg']} is not between {value['min']} and {value['max']}"
                if None not in (value["min"], value["latest"], value["max"]) and not value["min"] - .01 <= value["latest"] <= value["max"] + .01:
                    yield f"{row['label']} in {key}: the latest, {value['latest']}, is outside its own range"
    for table in data["tables"]:
        if table["under"] == "memory":
            yield from _listed(table)


@rule("latency")
def _latency(data, server):
    latency = data["latency"]
    rows = [(one["name"], row) for one in latency["sqlserver"]["databases"] for row in one["intervals"]]
    rows += [(one["target"], one) for one in latency["probe"]["targets"]]
    for name, row in rows:
        steps = [row[key] for key in ("p50_ms", "p95_ms", "p99_ms", "max_ms") if row.get(key) is not None]
        if steps != sorted(steps):
            yield f"{name}: p50, p95, p99 and the most are {steps}"
    others = [one for one in ("sqlserver", "oracle", "postgresql") if latency[one]["collected"] and one != server["engine"]]
    if others:
        yield f"a {server['engine']} with percentiles of {others}"


@rule("query_store_findings")
def _query_store_findings(data, server):
    block = data["queryStoreFindings"]
    said, rows = block["summary"], block["findings"]
    yield from _counts("findings", said["count"], len(rows))
    yield from _counts("still there", said["now"], sum(1 for one in rows if one["now"]))
    yield from _counts("cleared", said["cleared"], sum(1 for one in rows if not one["now"]))
    yield from _counts("critical now", said["criticalNow"], sum(1 for one in rows if one["now"] and one["severity"] == "CRITICAL"))
    for one in rows:
        if one["firstSeen"] > one["lastSeen"]:
            yield f"{one['queryId']}: first seen after it was last"


@rule("query_store")
def _query_store(data, server):
    block = data["queryStore"]
    said, rows = block["summary"], block["databases"]
    yield from _counts("databases", said["databases"], len(rows))
    yield from _counts("capturing", said["capturing"], sum(1 for one in rows if one["capturing"]))
    yield from _counts("off", said["off"], sum(1 for one in rows if not one["on"]))
    for one in rows:
        if one["maxStorageMB"] and one["storageMB"] is not None:
            yield from _near(f"{one['name']} storage %", one["storagePct"], 100 * one["storageMB"] / one["maxStorageMB"], within=.6)


@rule("diagnostics")
def _diagnostics(data, server):
    if not data["diagnostics"]:
        return
    sources = data["diagnostics"]["sources"]
    yield from _twice("sources", [one["code"] for one in sources])
    worst = max((RANK.get(one["status"], 0) for one in sources), default=0)
    if RANK.get(data["diagnostics"]["worst"], 0) != worst:
        yield f"the worst is {data['diagnostics']['worst']}, its sources say otherwise"
    for one in sources:
        if one["status"] in ("CRITICAL", "WARNING") and not one["findings"]:
            yield f"{one['label']}: {one['status']}, and nothing is shown for it"


# ------------------------------------------------------------------------------- Oracle's own
def _oracle_alone(what: str, held: Callable[[dict], list]) -> Callable:
    def check(data, server):
        rows = held(data)
        if server["engine"] != "oracle" and rows:
            yield f"{what} on a {server['engine']}: {len(rows)} row(s)"
    return check


@rule("oracle_instance")
def _oracle_instance(data, server):
    block = data["oracleInstance"]
    yield from _oracle_alone("pools and limits", lambda d: block["pools"] + block["limits"] + block["libraryCache"])(data, server)
    yield from _counts("pools", block["summary"]["pools"], len(block["pools"]))


@rule("oracle_objects")
def _oracle_objects(data, server):
    block = data["oracleObjects"]
    yield from _oracle_alone("segments", lambda d: block["topSegments"] + block["invalidObjects"])(data, server)
    yield from _counts("unusable indexes", block["summary"]["unusableIndexes"], len(block["unusableIndexes"]))


@rule("oracle_top_sql")
def _oracle_top_sql(data, server):
    block = data["oracleTopSql"]
    yield from _oracle_alone("statements", lambda d: block["byDiskReads"] + block["byBufferGets"])(data, server)
    yield from _counts("by disk reads", block["summary"]["byDiskReads"], len(block["byDiskReads"]))


@rule("tablespaces")
def _tablespaces(data, server):
    block = data["tablespaces"]
    yield from _oracle_alone("tablespaces", lambda d: block["tablespaces"])(data, server)
    yield from _counts("tablespaces", block["summary"]["tablespaces"], len(block["tablespaces"]))


@rule("redo")
def _redo(data, server):
    block = data["oracleRedo"]
    yield from _oracle_alone("archive destinations", lambda d: block["destinations"])(data, server)
    yield from _counts("destinations", block["summary"]["destinations"], len(block["destinations"]))


# ------------------------------------------------------------------------------- what it holds
@rule("databases")
def _databases(data, server):
    said, rows = data["databases"]["summary"], data["databases"]["databases"]
    yield from _counts("databases", said["count"], len(rows))
    yield from _counts("online", said["online"], sum(1 for one in rows if one["online"]))
    yield from _twice("databases", [one["name"] for one in rows])
    for one in rows:
        if one["logUsedPct"] is not None and not 0 <= one["logUsedPct"] <= 100:
            yield f"{one['name']}: its log is {one['logUsedPct']} % used"
    if server["engine"] == "host" and rows:
        yield f"a host with {len(rows)} database(s)"


@rule("volumes")
def _volumes(data, server):
    said, rows = data["volumes"]["summary"], data["volumes"]["volumes"]
    if not rows:
        return
    yield from _counts("volumes", said["count"], len(rows))
    yield from _twice("volumes", [one["name"] for one in rows])
    sized = [one for one in rows if one["totalGB"]]
    for one in sized:
        if one["usedGB"] is not None and one["freeGB"] is not None and one["usedGB"] > one["totalGB"] + .1:
            yield f"{one['name']}: {one['usedGB']} GB used of {one['totalGB']}"
        yield from _near(f"{one['name']} used + free %", one["usedPct"], None if one["freePct"] is None else 100 - one["freePct"], within=.2)
    yield from _near("total GB", said["totalGB"], sum(one["totalGB"] for one in sized), within=.2)
    if sized and all(one["usedPct"] is not None for one in sized):
        fullest = max(sized, key=lambda one: one["usedPct"])
        yield from _near(f"the fullest is said to be {said['fullest']}", said["fullestPct"], fullest["usedPct"], within=.05)


@rule("files")
def _files(data, server):
    block = data["files"]
    for kind in block["kinds"]:
        of = [one for one in block["physicalFiles"] if one["kind"] == kind["kind"]]
        yield from _counts(f"{kind['kind']} files", kind["files"], len(of))
        yield from _near(f"{kind['kind']} files MB", kind["sizeMB"], sum(one["sizeMB"] or 0 for one in of), within=1)
    yield from _counts("kinds", {one["kind"] for one in block["kinds"]}, {one["kind"] for one in block["physicalFiles"]})
    for one in block["physicalFiles"]:
        if one["usedMB"] is not None and one["sizeMB"] and one["usedMB"] > one["sizeMB"] * 1.001 + 1:
            yield f"{one['path']}: {one['usedMB']} MB used of {one['sizeMB']}"


@rule("capacity")
def _capacity(data, server):
    rows = data["capacity"]
    yield from _twice("disks", [one["item"] for one in rows])
    for one in rows:
        if one["enough"] and one["perDay"] and one["perDay"] < 0 and one["daysToFull"] and one["freeGb"]:
            worked_out = (one["freeGb"] - (one["reserveGb"] or 0)) / -one["perDay"]
            yield from _near(f"{one['item']} days to full", one["daysToFull"], worked_out, within=max(1, worked_out * .05))
        if one["daysToFull"] is not None and one["daysToFull"] < 0:
            yield f"{one['item']}: full in {one['daysToFull']} days"
        if one["enough"] and one["perDay"] is not None and one["perDay"] >= 0 and one["daysToFull"] is not None:
            yield f"{one['item']}: loses nothing and is full in {one['daysToFull']} days"


# ------------------------------------------------------------------------------- whether it can be brought back
@rule("backup")
def _backup(data, server):
    said, rows = data["backup"]["summary"], data["backup"]["databases"]
    asked = [one for one in rows if one["status"] != "NOT_REQUIRED"]
    if said["configured"] and rows:
        yield from _counts("databases a backup is asked of", said["eligible"], len(asked))
        yield from _counts("within policy", said["compliant"], sum(1 for one in asked if one["status"] == "OK"))
        worst = max((RANK.get(one["status"], 0) for one in asked), default=0)
        if asked and RANK.get(said["status"], 0) != worst:
            yield f"{said['status']} over databases that are {sorted({one['status'] for one in asked})}"
    for one in asked:
        if one["status"] in ("WARNING", "CRITICAL") and not one["reason"].strip():
            yield f"{one['database']}: {one['status']} and no reason"


@rule("backup_files")
def _backup_files(data, server):
    block = data["backupFiles"]
    rows = block["files"]
    yield from _counts("files shown", block["shown"], len(rows))
    yield from _counts("kinds of file", sorted(block["types"]), sorted({one["type"] for one in rows}))
    yield from _counts("used for a restore", block["used"], sum(1 for one in rows if one["usedCount"]))
    yield from _counts("not ok", block["notOk"], sum(1 for one in rows if one["kind"] == "backup" and one["verdict"] != "ok"))
    for one in rows:
        if one["repo"] and one["repo"].get("state") == "verified" and not one["repo"].get("verifiedAt"):
            yield f"{one['name']}: verified on the repository, and nobody knows when"
        if one["kind"] == "backup" and one["verdict"] == "ok" and not one["sha256"] and one["sizeBytes"]:
            yield f"{one['name']}: ok, and no checksum was taken"


@rule("restores")
def _restores(data, server):
    block = data["restores"]
    if not block:
        return
    ended = [re.search(r"<td class='st-(\w+)'>", run)[1] for run in block["html"].split("<div class='rs-run'>run ")[1:]]
    yield from _counts("restores", block["shown"], len(ended))
    yield from _counts("failed", block["failed"], sum(1 for how in ended if how in ("failed", "error", "timeout")))
    if block["shown"] > block["limit"]:
        yield f"{block['shown']} of the newest {block['limit']}"


# ------------------------------------------------------------------------------- jobs, links, who gets in
@rule("jobs")
def _jobs(data, server):
    said, rows = data["jobs"]["summary"], data["jobs"]["jobs"]
    if rows:
        yield from _counts("jobs that failed in the window, or the last time", said["failing"],
                           sum(1 for one in rows if one["failed"] or one["lastOutcome"] == "FAILED"))
        yield from _counts("jobs that never ran", said["neverRun"], sum(1 for one in rows if one["lastRun"] in ("", "never")))
        yield from _counts("jobs enabled", said["enabled"], len(rows))
    yield from _twice("jobs", [(one["schema"], one["name"]) for one in rows])
    for one in rows:
        if one["lastRun"] and one["lastOutcome"].lower() in ("", "never"):
            yield f"{one['name']}: ran at {one['lastRun']}, and no outcome"


@rule("linked_servers")
def _linked_servers(data, server):
    rows = data["linkedServers"]
    yield from _twice("linked servers", [one["name"] for one in rows])
    for one in rows:
        if not one["verdict"] or not one["why"].strip():
            yield f"{one['name']}: no verdict, or no reason for it"
        if one["usable"] and one["error"]:
            yield f"{one['name']}: usable, with an error"
    if server["engine"] != "sqlserver" and rows:
        yield f"linked servers on a {server['engine']}"


@rule("access")
def _access(data, server):
    block = data["access"]
    said = block["summary"]
    yield from _counts("logins", said["logins"], len(block["logins"]))
    yield from _counts("logins with high rights", said["highPrivilegeLogins"], sum(1 for one in block["logins"] if one["high"]))
    yield from _counts("disabled logins", said["disabledLogins"], sum(1 for one in block["logins"] if one["disabled"]))
    yield from _counts("database users", said["databaseUsers"], len(block["databaseUsers"]))
    yield from _counts("orphaned users", said["orphanedUsers"], sum(1 for one in block["databaseUsers"] if one["orphaned"]))
    for one in block["logins"]:
        if "sysadmin" in one["roles"] and not one["high"]:
            yield f"{one['name']}: sysadmin, and not counted as high"


@rule("refused")
def _refused(data, server):
    block = data["refused"]
    if not block:
        return
    rows = block["rows"]
    yield from _counts("times", block["times"], sum(one["times"] for one in rows))
    yield from _counts("addresses", block["addresses"], len({one["address"] for one in rows}))
    for one in rows:
        if one["first"] > one["last"]:
            yield f"{one['address']}: first after last"
        if one["times"] < 1:
            yield f"{one['address']}: refused {one['times']} times"


@rule("protection")
def _protection(data, server):
    block = data["serverDetail"].get("protection") or {}
    for one in (block.get("encryption") or {}).get("items") or []:
        if one["encrypted"] and one["notEncrypted"]:
            yield f"{one['name']}: encrypted and not encrypted"
    yield from _twice("databases", [(one["scope"], one["name"]) for one in (block.get("encryption") or {}).get("items") or []])


def _listed(table: dict[str, Any]) -> Faults:
    where = table["title"]
    yield from _counts(f"{where}: remarks", table["remarked"], sum(1 for row in table["rows"] if row["remark"]))
    fields = [column["field"] for column in table["columns"]]
    yield from _twice(f"{where}: columns", fields)
    for row in table["rows"]:
        if not any(str(row["cells"].get(field) or "").strip() for field in fields):
            yield f"{where}: a row with nothing in it"
            break
    ranks = [bool(row["remark"]) for row in table["rows"]]
    if table["key"] not in ("memory",) and any(ranks) and ranks != sorted(ranks, reverse=True):
        yield f"{where}: a row with a remark stands under one without"


@rule("tables")
def _tables(data, server):
    yield from _twice("tables", [table["key"] for table in data["tables"]])
    for table in data["tables"]:
        yield from _listed(table)


# ------------------------------------------------------------------------------- what happened, and the curves
@rule("incidents")
def _incidents(data, server):
    for one in data["timeline"]:
        what = f"{one['code']} {one['item']}"
        if one["state"] == "ongoing" and one["end"] is not None:
            yield f"{what}: ongoing, and ended"
        if one["state"] == "cleared" and one["end"] is None:
            yield f"{what}: cleared, and nobody knows when"
        if one["end"] is not None and one["start"] > one["end"]:
            yield f"{what}: over before it began"
        if one["first"] > one["last"] or one["times"] < 1:
            yield f"{what}: {one['times']} times from {one['first']} to {one['last']}"


def _chart(one: dict[str, Any]) -> Faults:
    what = f"{one['code']} {one['item']}"
    figures = [point[1] for point in one["points"] if point[1] is not None]
    moments = [point[0] for point in one["points"]]
    if moments != sorted(moments):
        yield f"{what}: its points go back in time"
    if figures and one["observedMin"] is not None and not one["observedMin"] - ROUNDED <= min(figures) <= max(figures) <= one["observedMax"] + ROUNDED:
        yield f"{what}: drawn from {min(figures)} to {max(figures)}, said {one['observedMin']} to {one['observedMax']}"
    if figures and one["last"] is not None and not one["observedMin"] - ROUNDED <= one["last"] <= one["observedMax"] + ROUNDED:
        yield f"{what}: the last, {one['last']}, is outside its range"


def _charts_of(tier: str) -> Callable:
    def check(data, server):
        of = [one for one in data["series"] if one["tier"] == tier]
        yield from _twice(f"{tier} charts", [(one["code"], one["item"]) for one in of])
        for one in of:
            yield from _chart(one)
    return check


for _code, _tier in (("indicators", "primary"), ("database_sizes", "database_size"), ("performance", "diagnostics"), ("raw", "detail")):
    RULES[_code] = _charts_of(_tier)


@rule("checks")
def _checks(data, server):
    charted = {(one["code"], one["item"]) for one in data["series"]}
    both = [(one["code"], one["item"]) for one in data["cards"] if (one["code"], one["item"]) in charted]
    if both:
        yield f"drawn as a chart and listed as a word: {both[:3]}"
    yield from _twice("checks", [(one["code"], one["item"]) for one in data["cards"]])
    for one in data["cards"]:
        if not one["label"].strip():
            yield f"{one['code']}: no name"


@rule("not_charted")
def _not_charted(data, server):
    yield from _twice("metrics", [one["code"] for one in data["omitted"]])
    for one in data["omitted"]:
        if one["dropped"] < 1:
            yield f"{one['code']}: named, and nothing of it is left out"
