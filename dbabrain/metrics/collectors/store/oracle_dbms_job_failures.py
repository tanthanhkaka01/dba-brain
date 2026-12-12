"""ORACLE_DBMS_JOB_FAILURES - which DBMS_JOB jobs failed since the last read (2.1.0).

A ``store`` collector (plan audits/20261211_plan_metrics_read_from_the_store.md): it runs on the dbabrain
node, reaches no host and no database, and reads only ``DBABRAIN_STORE_READS`` - the two newest reads of
``JOB_FAILED`` on an Oracle instance, whose ``dbms_job:<job>`` rows carry ``dba_jobs.failures`` (the
consecutive failures since the job's last success) and ``broken`` - and its thresholds in its environment.

Why: ``JOB_FAILED`` grades a failing DBMS_JOB WARNING on every read while its count stays above 0, so a job
that failed again tonight reads like the one that failed last week (gap 30 of
audits/20261211_audit_metrics_oracle_gap.md: Enterprise Manager's Failed / Broken Job Count). What this file
tells is the moment: a job's count rose since the last read - it failed again - WARNING from
``JOB_FAILURES_WARN_COUNT`` (1) failures; and a job Oracle **broke** after failing (16 in a row, ``broken=Y``)
since the last read - it will not run again until somebody mends it - at ``JOB_BROKEN_STATUS``.

How the pair is read: ``JOB_FAILED`` lists only jobs failing or broken, so a job absent from a read had 0
failures then. ``failures`` counts since the last success, so a count that fell (5 -> 2) is a success and
then 2 new failures, and a count that rose (2 -> 5) is at least 3 - the figure is the fewest failures the
two reads prove. ``dba_jobs`` is a table: a restart does not reset it. The newest read must be this
pass's (``FRESH_READ_SECONDS``); a failure is an event, so the pair is not refused for its age - the reads
handed over are bounded by the catalog's ``max_age_seconds`` - and the message names the span.

Every outcome is a row: one per job that failed since the last read (``dbms_job:<job>``, value the failures
proven), and one ``dbms_jobs`` row - what was compared, or why nothing was (first read, stale newest read,
store error UNKNOWN). A job row names the stored rows it was made from (``source_ids``).

Runs by hand: ``DBABRAIN_STORE_READS='{"state": "ok", "reads": [...]}' python oracle_dbms_job_failures.py``.
"""

from __future__ import annotations

import os

from dbabrain.lib import store_reads

SOURCE = "JOB_FAILED"
PREFIX = "dbms_job:"
SUMMARY_ITEM = "dbms_jobs"


def _row(item: str, value: object, status: str, message: str, unit: str = "failures") -> dict:
    return {"metric_item": item, "metric_value": value, "metric_unit": unit, "status": status, "message": message}


def _jobs(entry: dict) -> dict[str, dict]:
    jobs = {}
    for item, fields in (entry.get("items") or {}).items():
        if not str(item).startswith(PREFIX):
            continue
        failures = store_reads.number((fields or {}).get("metric_value"))
        if failures is None:
            continue
        jobs[str(item)] = {"failures": failures, "broken": str((fields or {}).get("broken") or "").upper() == "Y",
                           "id": (fields or {}).get("result_id")}
    return jobs


def evaluate(handover: dict, env: dict | None = None) -> list[dict]:
    """The rows for one hand-over - pure, so a test holds each outcome without a process."""
    env = os.environ if env is None else env
    warn = store_reads.setting(env, "JOB_FAILURES_WARN_COUNT", 1)
    fresh = store_reads.setting(env, "FRESH_READ_SECONDS", 600)
    # A word, the metric's to state: no fallback of the file's own. Unstated, a job broken after failing is
    # told at the level of its failures.
    broken_status = str(env.get("JOB_BROKEN_STATUS", "") or "").strip().upper()
    broken_status = broken_status if broken_status in store_reads.EVENT_STATUSES else ""
    limits = f"warn_from={warn:g}, broken_status={broken_status or 'unstated'}"

    def summary(status: str, message: str) -> dict:
        return _row(SUMMARY_ITEM, None, status, f"{message}, {limits}", unit="summary")

    if str(handover.get("state") or "") == "store_error":
        return [summary("UNKNOWN", f"store could not answer: {handover.get('error') or 'no reason given'} - "
                                   "nothing compared")]
    entries = handover.get("reads") or []
    if len(entries) < 2:
        return [summary("OK", f"first read - nothing to compare yet ({len(entries)} read(s) of {SOURCE} "
                              "handed over)")]
    age = store_reads.newest_age_seconds(handover)
    if age is not None and age > fresh:
        return [summary("OK", f"the newest read is {age:.0f}s old - this pass's read of {SOURCE} failed; "
                              f"not compared again (FRESH_READ_SECONDS {fresh:g})")]
    newer_at, older_at = str(entries[0].get("collected_at") or ""), str(entries[1].get("collected_at") or "")
    newer, older = _jobs(entries[0]), _jobs(entries[1])
    start, end = store_reads.epoch(older_at), store_reads.epoch(newer_at)
    span = "unknown" if start is None or end is None else f"{end - start:.0f}"
    rows = []
    for item, now in sorted(newer.items()):
        was = older.get(item, {"failures": 0.0, "broken": False, "id": None})
        # failures counts since the last success: a lower count is a success, then that many failures.
        proven = now["failures"] - was["failures"] if now["failures"] >= was["failures"] else now["failures"]
        newly_broken = now["broken"] and now["failures"] > 0 and not was["broken"]
        if proven <= 0 and not newly_broken:
            continue
        status = "OK"
        if proven >= warn:
            status = "WARNING"
        if newly_broken and broken_status and _rank(broken_status) > _rank(status):
            status = broken_status
        said = (f"failed {proven:.0f} time(s) since the last read" if proven > 0 else "no new failure")
        if newly_broken:
            said += " and Oracle broke it after failing - it no longer runs"
        ids = [value for value in (was["id"], now["id"]) if value is not None]
        moments = [older_at, newer_at] if was["id"] is not None else [newer_at]
        rows.append(_row(item, f"{proven:.0f}", status, (
            f"job={item[len(PREFIX):]} {said}, failures_since_last_read={proven:.0f}, "
            f"consecutive_failures={now['failures']:.0f}, previous_consecutive_failures={was['failures']:.0f}, "
            f"broken={'Y' if now['broken'] else 'N'}, span_seconds={span}, {limits}, "
            + store_reads.cite(SOURCE, ids, moments))))
    failing = sum(1 for job in newer.values() if job["failures"] > 0)
    rows.append(summary("OK", f"{len(rows)} DBMS_JOB job(s) failed or broke since the last read; {failing} "
                              f"failing now, span_seconds={span}"))
    return rows


def _rank(status: str) -> int:
    return {"OK": 0, "LOGGING": 1, "WARNING": 2, "ERROR": 3, "CRITICAL": 4}.get(status, 0)


if __name__ == "__main__":
    print(store_reads.answer(evaluate, os.environ))
