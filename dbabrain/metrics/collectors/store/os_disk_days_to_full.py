"""OS_DISK_DAYS_TO_FULL - in how many days a volume of the host is full, at the pace of the last two weeks (2.11).

A ``store`` collector (docs/04): it runs on the dbabrain node, reaches no host, and reads what the catalog hands it - the
newest read of each of the last days (``source: metric_results_by_day``) of ``OS_DISK_USAGE``, or where nobody may ask the host,
of the engine's own ``STORAGE_DISK_FREE_SPACE``, with the node's ``capacity_policy.json``. How the pace is made of them is ``lib.capacity_forecast``.

A row a volume of the newest read, its value the days, empty where it does not fill or where there are too few days to say:
the message says which. A target whose disks nobody could read answers one row that says so. The pace is the disk's, whatever fills it; STORAGE_DAYS_TO_FULL is what the databases of a SQL
Server alone would take, by their backups.

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python os_disk_days_to_full.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import capacity_forecast, store_reads

UNIT = "days"


def _volumes(entry: dict) -> dict[str, dict]:
    """``{volume: {free, total, id}}`` of one read. A row of the metric that is no volume - a throughput, a queue - has no size."""
    found = {}
    for item, values in (entry.get("items") or {}).items():
        free, total = store_reads.number(values.get("free_gb")), store_reads.number(values.get("total_gb"))
        if free is not None and total:
            found[item] = {"free": free, "total": total, "id": str(values.get("result_id"))}
    return found


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The rows for one hand-over - pure, so a test holds each outcome without a process."""
    if str(handover.get("state") or "") == "store_error":
        return [store_reads.row("volumes", None, UNIT, "UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'}")]
    reads = [(str(entry.get("collected_at") or ""), _volumes(entry)) for entry in handover.get("reads") or []]
    if not reads:
        # No read is no disk that is well: a login that may ask neither the host nor the engine, or a target that is new.
        return [store_reads.row("volumes", None, store_reads.UNREADABLE_UNIT, "LOGGING",
                                "no forecast: no disk of this server was read in the last two weeks by its host or its engine, days_to_full=unknown, days_read=0")]
    source = str(handover.get("metric_code") or "")
    policy, server_id = handover.get("capacity_policy") or {}, str(handover.get("server_id") or "")
    rows = []
    for volume, now in reads[0][1].items():
        held = [(at, volumes[volume]) for at, volumes in reversed(reads) if volume in volumes]
        reserve = capacity_forecast.reserve_gb(policy, server_id=server_id, item=volume)
        critical, warning = capacity_forecast.horizons(policy, server_id=server_id, item=volume)
        result = capacity_forecast.forecast([(at[:10], one["free"]) for at, one in held], total=now["total"], reserve=reserve)
        days = result["days_to_full"]
        status = ("LOGGING" if result["per_day"] is None
                  else capacity_forecast.severity_for(days, policy, server_id=server_id, item=volume))
        facts = {"days_to_full": "unknown" if result["per_day"] is None else "not filling" if days is None else f"{days:g}",
                 "free_gb": f"{now['free']:g}", "total_gb": f"{now['total']:g}",
                 "gb_per_day": "" if result["per_day"] is None else f"{result['per_day']:g}", "days_read": result["days_read"],
                 "since": result["since"], "cleaned_on": result["cleaned_on"], "reserve_gb": f"{reserve:g}",
                 "warning_days": warning, "critical_days": critical, "source_metric": source,
                 "source_ids": "|".join(one["id"] for _at, one in held), "source_at": "|".join(at for at, _one in held)}
        rows.append(store_reads.row(volume, None if days is None else f"{days:g}", UNIT, status,
                                    f"{capacity_forecast.said(result)}, " + ", ".join(f"{name}={value}" for name, value in facts.items())))
    return rows or [store_reads.row("volumes", None, UNIT, "OK", f"the newest read of {source} names no volume")]


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
