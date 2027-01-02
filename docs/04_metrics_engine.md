# Metrics Engine

## Purpose

The Metrics Engine is the component that actually goes and looks. It connects to every enabled
target in `data/db_instances.json`, runs the metrics `data/metric_definitions.json` says apply to
that engine and version, normalises what comes back into one shape, writes it to the runtime store,
and rebuilds a health summary per target.

Everything downstream reads what it produces: the reports app turns the rows into findings, and
the SLA app grades them against objectives. Neither ever connects to a monitored database itself.

| | |
| --- | --- |
| Run it | `python -m dbabrain.metrics.cli --config config.json collect` |
| Look first | add `--dry-run`: it names every metric that would run against every target, and opens no connection |
| Configured by | `data/db_instances.json` (targets), `data/metric_definitions.json` (the catalogue), `data/metric_importance_overrides.json` (what matters here) |
| Least privilege | a read-only login per engine — see [`docs/security.md`](./security.md) |

---

# Distinctions that cost an incident to learn

The sections below are not edge cases. Each one is a place where two things look like one thing,
the collector treated them as one, and the result was a confident wrong answer. They are first
because they are what a reader gets wrong; the reference material follows them.

## What the reports call a metric and tell a reader to do (`report_policy.label`, `action`, 0.39.0)

Each metric states its own words for the report pages: `report_policy.label` (what a page calls
it) and `report_policy.action` (the *What to do* sentence), with `action_by_platform` (`windows`,
`linux`) and `action_by_db_type` (`sqlserver`, `postgresql`, `oracle`, `mysql`) for the words that
differ. The collector does not read them - they are the reports' (docs/06) - but they live with the
metric so that a new metric, or a new variant, brings its own words: a sentence is written only for
a platform or engine one of the metric's variants collects on. `upgrade-config` (`report-texts`)
gives a node's own file the shipped ones where it states none.

## Metrics that are collected but not reported (`report_policy.collect_only`)

Most metrics are a **signal**: a row means something needs attention. A few are an **inventory**.
`MAINTENANCE_INDEX_USAGE` emits one row per index — roughly 29,000 on a single large database — and
by design nearly all of them are status OK. Those rows belong in the store, where the inventory
report renders them and an operator queries them; sending them through the hourly warning/critical
report would bury every real alert under thousands of lines that were never alerts.

Declare it on the metric, not in the report:

```json
"report_policy": { "collect_only": true }
```

`dbabrain/reports/metrics_reports.py::_filter_rows_for_reports` drops those metric codes from the
scheduled reports. Collection, storage and the inventory report are untouched.

Two safeguards, because the dangerous failure is the filter removing too much rather than too
little: a row with no `metric_code` column is **kept**, and an unreadable
`metric_definitions.json` excludes **nothing** — a report missing its rows is far worse than one
inventory metric appearing for a cycle.

### `collect_only` is not a substitute for grading the rows

An inventory metric still has to say *whether there is a finding*, and it does that with a summary
row while the detail rows stay `LOGGING`, as `MAINTENANCE_INDEX_FRAGMENTATION` and
`MAINTENANCE_STATISTICS_AGE` do: a WARNING on every stale object would put the one that matters in the
middle of four thousand.

Three grains, and the shape is worth copying for any inventory metric:

| Row | Status | What it is for |
| --- | --- | --- |
| `<db>\<table>.<object>` | `LOGGING` | the worklist — "which object" is one query away |
| `<metric> :: <db>` | `LOGGING` | the grain maintenance is scheduled at — names the database to act on |
| `<metric> :: summary` | grades | the one line a person reads |

The summary carries the bands, not just a count. "Stale" alone cannot tell a schedule that slipped
a week from one that stopped two years ago, so the message names `over_90d`, `stale_and_modified`
and `oldest_days`, and the per-database row names its worst object. On 192.0.2.115 that row picks
out `NUMBERSEQUENCELIST(15778679 mods/330110 rows)` by itself — the table that appears by name in
that instance's blocking chains.

## A database replaced under its backup: `BACKUP_CHAIN_IDENTITY` (2.1)

A database swapped for a restored copy, restored over, attached from copied files, or dropped and recreated keeps
its name, and nothing said so the day it happened. This metric (SQL Server 2005 on, hourly, read only)
asks of each online user database: **will the next DIFF and the next LOG taken here build on this server's own
backups?** It answers from what SQL Server itself records, never from a name:

* the next DIFF builds on the primary file's `differential_base_guid` - the `backup_set_uuid` of a FULL (or of a file /
  partial backup of the primary filegroup);
* the next LOG starts at `sys.database_recovery_status.last_log_backup_lsn` - the `last_lsn` of the LOG before it;
* a backup **taken here** is a `msdb.dbo.backupset` row no RESTORE wrote. A RESTORE copies the header of another server's
  backup into msdb as a row of its own, with the source's server name and `database_guid`, and points `restorehistory`
  at it: such a row is not this server's backup. A backup taken here and restored here has one row, the BACKUP's own,
  and `restorehistory` points at that one too: it still counts (2.10.0). So a row is a RESTORE's when `restorehistory`
  names it **and** its `server_name` is not `SERVERPROPERTY('ServerName')` - the name BACKUP writes; `@@SERVERNAME`
  keeps the old name of a renamed machine. `BACKUP_AGE`, `BACKUP_LAST_RESULT` and `BACKUP_INTEGRITY` read by the same rule.

| Seen | Status |
| --- | --- |
| the DIFF base is a backup this server never took - restored from another server (msdb names it), or not in msdb at all (attached) | CRITICAL - its DIFFs and LOGs cannot be restored from this server's backups until a new FULL |
| no differential base, after a FULL taken here under this name | CRITICAL - recreated or attached: the next DIFF fails |
| the DIFF base is an older backup taken here, not the name's last FULL | WARNING - restored from that FULL or swapped in; a restore needs that backup |
| `last_log_backup_lsn` before the end of the last LOG taken here | WARNING - the log chain forked |
| FULL / BULK_LOGGED, LOG backups taken here, `last_log_backup_lsn` NULL | WARNING - the log truncates as in SIMPLE (the recovery model switched, or no FULL since) |
| no FULL taken here (a lab loaded by restores) | OK - `BACKUP_AGE` judges a missing backup |
| the base in no msdb row while a BACKUP runs on the database | OK - a FULL has just finished; judged next time (without VIEW SERVER STATE: while the base is under a day old) |
| the primary file not visible to the login; an availability-group instance with a base from no backup here | OK - not judged, and said so |

A LOG that has just finished moves `last_log_backup_lsn` forward, never back, so a fork is no race.

It only says: taking the FULL stays the operator's, or the next scheduled FULL's. It **ships off** -
`python -m dbabrain.metrics.cli definition-active '{"metric_codes": ["BACKUP_CHAIN_IDENTITY"], "active": true}'`
switches it on. Oracle (a new DBID or RESETLOGS) and PostgreSQL (a new system identifier) are not built.

## A live condition and a configuration fact are two metrics, not one

The cadence a metric needs is decided by **how often its answer can change**, and mixing two
answers with different cadences into one SQL file makes the slow one as noisy as the fast one.

`QUERY_STORE_QUERY_ISSUES` reported both "is a query misbehaving right now" (`repeat_interval`
900 — a query regression is worth knowing about within the quarter hour) and "does this database
have Query Store switched on". The second only changes when somebody changes it, so every database
with Query Store off produced a WARNING **every 15 minutes**: 96 identical alerts a day, per
database, on an estate where whole instances have it off. The alert stream became mostly that one
line, which is how a real finding gets missed.

The coverage half is now its own metric:

| Metric | SQL | Cadence | Answers |
| --- | --- | --- | --- |
| `QUERY_STORE_QUERY_ISSUES` | `sqlserver/023_...query_issues.sql` | every 15 min | is a query heavy / regressed / blocked right now |
| `QUERY_STORE_COVERAGE` | `sqlserver/070_...coverage.sql` | `repeat_interval` 72000, `from_hour` 8 → `to_hour` 10 | **every** database's Query Store state and settings — one row each, OK ones included |

A metric's `from_hour`/`to_hour` are hours in the **configured timezone** (`config.json` →
`timezone`), not on the host clock. That matters most for the 22 metrics declared `from_hour: 1,
to_hour: 6` — the heavy overnight scans — which ran during the working day on any node whose OS
clock was not the operator's. `collected_at` is stored in UTC and is unaffected. See "Timezone
convention" in [`docs/13_common.md`](./13_common.md).

A `repeat_interval` longer than the window makes the **window** the thing that schedules it: one
report each morning. Its `condition_grouping` keys on `instance_key` + `issue_type` rather than the
database, so the finding reads "9 databases have Query Store off on this instance" instead of nine
alerts — grouping per database would put the noise back one alert at a time.

The issues metric keeps its `#qs_cov` table even though it no longer reports from it: that table is
what decides which databases may be scanned, and without it the cursor reaches an AG secondary and
fails with error 976. Reporting coverage *somewhere* is still the point — a database with Query
Store off returns no rows from the issues metric, which is indistinguishable from a database with
no query problems.

### How deep a metric scans and how recent a finding must be are two windows

**`QUERY_STORE_COVERAGE` reports every database, not only the broken ones.** It emitted rows only
where Query Store was off, which raises an alert and answers nothing else: a healthy database
produced no row, so "is Query Store on for APPDB" was indistinguishable from "APPDB was never
collected". The fleet page's per-database Query Store column and the server page's Query Store
section are both built from these rows, so the OK ones are the point rather than overhead — the
same shape `DATABASE_STATUS` already has. `metric_item` is the database name (it used to be the
constant `query_store_coverage`), and the message carries the settings: desired vs **actual**
state, `readonly_reason`, storage used against the limit, capture/cleanup mode, retention.

The actual state is the one that matters. A Query Store that reaches its `max_storage_size` flips
itself to READ_ONLY and stops capturing while `sys.databases.is_query_store_on` still reads 1, so a
report built on the configured flag calls that database covered when it has recorded nothing since
the day it filled up.

`QUERY_STORE_QUERY_ISSUES` scans six hours and runs every fifteen minutes: reported again each time it is seen,
one finished statement would be twenty-four identical alerts.

Shortening the scan is not the fix. The scan's depth *is* the baseline: `best_logical_reads` is the
cheapest plan the query has recently used, and that is what `logical_read_ratio` divides by. Scan
only the last half hour and the regressed plan becomes its own best — ratio 1.00, regression gone.

So the SQL carries two windows:

| Variable | Length | Decides |
| --- | --- | --- |
| `@p_FromLocal` | 6 hours | how far back `#qs_raw` reads — the plan baseline `query_best` is built from |
| `@p_AlertFromLocal` | 30 minutes | which rows are *reported*: `issue_rows` keeps a plan only if its newest execution is inside it |

The alert window must be **at least the collection cadence**, or a query that finishes just after
one run and long enough before the next falls into a blind spot and is never reported at all —
30 minutes against `repeat_interval` 900 leaves none, at the cost of each finding being sent twice.
Both windows are printed in the message (`alert_window` / `alert_from` next to `checked_window` /
`checked_from`), because a six-hour window shown alone next to a two-hour-old `last_execution_time`
reads as an alert arriving late rather than as a baseline.

### A small query on a worse plan, run often

Every finding above is about **one execution being huge** — the lowest thresholds are 300 M reads,
1,800 s of CPU, 1,800 s elapsed. A statement recompiled into a worse plan can go from 25 ms to 1,300 ms and
run a thousand times in half an hour, every caller ten times slower, with no execution near a threshold.

`QUERY_PLAN_REGRESSED_FREQUENT` is the finding for that. It needs all three:

| Leg | WARNING | CRITICAL |
| --- | --- | --- |
| executions of this plan in the recent rows | ≥ 20 | ≥ 20 |
| CPU the query's **bad plans together** burned in the recent rows (`query_bad_cpu_sec`) | ≥ 300 s | ≥ 1,200 s |
| its recent average CPU ÷ the cheapest **other** plan of the same query (`cpu_ratio`) | ≥ 5 | ≥ 10 |

A *bad plan* is one with ≥ 20 recent executions at the warning ratio or worse; the CPU leg sums them, so a statement that flips between several bad plans is judged on what it burned in all of them. The finding is reported once per query, on its heaviest bad plan; the message carries `query_bad_plan_count` and `query_bad_cpu_sec` beside that plan's own `recent_total_cpu_sec`, and the server page's Query Store findings show the query's total when there is more than one plan.

Its baseline is not the six-hour scan. A flip that survives the night leaves no good plan inside six
hours, the bad plan becomes its own best and the finding goes quiet while the query is still slow.
So `@p_BaselineFromLocal` reads **seven days**, but only for candidate queries (those already past
the CPU leg), which is usually none and never more than a handful. The baseline plan must itself
have ≥ 20 executions. It is the cheapest plan, so a query with a legitimately cheap plan for some
parameters and an expensive one for others can show up here — the message names both plan ids
(`plan_id`, `best_cpu_plan_id`) so that is checkable.

**At its CRITICAL legs it outranks a single-metric WARNING** (0.27.0). Both the kind and the
severity are `CASE` lists that stop at the first match, and this finding's CRITICAL came after every
WARNING: a plan that was both - one long execution and a frequent regression - was reported as the
WARNING. Every CRITICAL now comes before the first WARNING, and the kind follows.

Four defects in the same file were fixed with it:

- **Findings are judged on the recent rows, not the six-hour maxima.** The alert filter only asked
  whether the plan's *newest* execution was recent. A plan with one heavy execution at 09:00 that
  kept running normally passed that test at every collection until 15:00. `recent_agg` now holds
  what the plan did in the rows touched inside the alert window; `plan_agg` (six hours) stays the
  baseline. A runtime-stats row spans one Query Store interval, so "recent" reaches back to the
  start of that interval, not further.
- **Averages are weighted by executions.** `AVG(avg_cpu_sec)` over interval rows gave an hour with
  one execution the same say as an hour with ten thousand.
- **The windows follow the server's own UTC offset**, not a named time zone written into the SQL -
  read once, `DATEPART(TZOFFSET, SYSDATETIMEOFFSET())`, since 0.27.0: the difference of
  `GETUTCDATE()` and `GETDATE()` is two calls, and counted a minute (metric 23) or an hour
  (metric 15, the deadlock count) when one turned between them.
- **The query text is no longer read.** It was copied into `#qs_raw` once per runtime-stats row and
  never reached the message; the scan now joins two catalog views instead of four.

## One PostgreSQL database is not the cluster (`variants[].per_database`)

PostgreSQL cannot read another database's catalog from one connection. `executor._metric_database`
sends a PostgreSQL metric to `connection_info.database`, falling back to `postgres` — and **a
target that does not set it silently gets that fallback**. So every per-database PostgreSQL metric
was describing `postgres`, which on a cluster whose user tables live elsewhere holds nothing at
all, while the real data sat in a database nothing looked at. Four metrics reported OK from an empty database:

| Metric | Reported | Actually |
| --- | --- | --- |
| `POSTGRES_TABLE_BLOAT` | `bloated_tables=0` | from 0 tables |
| `POSTGRES_INVALID_INDEXES` | `SQL returned no rows` | reads as healthy |
| `POSTGRES_VACUUM_HEALTH` | `SQL returned no rows` | reads as healthy |
| `DATABASE_CONSTRAINT_HEALTH` | `postgres :: constraints` | named the database it was looking at |

A variant may now declare `"per_database": true`, and the collector runs its SQL once per database
on that target, concatenating the rows.

**It is opt-in per variant, not per engine.** Most PostgreSQL metrics are cluster-wide —
`pg_database`, `pg_stat_replication`, `pg_settings` are the same from any connection — and
iterating those would store identical rows once per database. The nine that read a per-database
catalog carry the flag (the four above, `MAINTENANCE_INDEX_USAGE`, `SECURITY_DATA_ENCRYPTION`, `DATABASE_KEY_EXHAUSTION`,
`POSTGRES_AUTOVACUUM_DISABLED` and `POSTGRES_XID_OLDEST_TABLES`); the rest deliberately do not.

**PostgreSQL only, enforced at load.** `definitions.py` rejects the flag on any other engine:
SQL Server already iterates databases inside the SQL with a cursor and `USE`, so looping the
connection as well would collect everything twice.

Four rules - the walk is `common.metric_batch._per_database`, the rows `executor._per_database_rows`:

- **One database failing costs its own rows and nothing else** — the same rule
  `load_metric_targets` applies to a broken `cmd_access`. A database dropped mid-run, or one this
  login cannot enter, must not take the rest of the cluster with it.
- **A failed database is reported as a row, never skipped.** A per-database metric that quietly
  visits half a cluster is the exact fault being fixed here, not an acceptable degradation.
- **`MAX_DATABASES_PER_METRIC` (50) bounds the connection cost**, and passing it emits a
  `databases :: truncated` row naming what was skipped. Each database is a login; an unbounded
  loop turns a 200-database cluster into 200 logins per metric per run.
- **The caller's target is copied, not mutated.** A metric that left it pointing at the last
  database it visited would silently redirect every metric collected afterwards.

The connected database is visited **first**, so a truncated run is a superset of the old
behaviour rather than a different arbitrary slice.

### What the SQL must then not do

A metric declared `per_database` must not emit a row calling itself a cluster total: it would be
written once per database under the same `metric_item`, and the report keeps whichever arrived
last. That is how a server with 66 indexes came to report 1. Emit the per-database summary only —
`index_report._fill_totals_from_databases` adds them up.

## A metric that cannot fail is not a check

`DATABASE_CHECKDB` returned status `OK` for every row, including when the value was `unknown`, so
an instance that has never proven its integrity looked exactly like one that proves it nightly.
Both audited targets reported `unknown` for every database while the page said OK.

`unknown` was also **two different findings wearing one label**, which is why it could not be
alerted on safely:

| Cause | It is a finding about | Now reported as |
| --- | --- | --- |
| DBINFO ran, value is the `1900-01-01` sentinel | the **database** — CHECKDB never recorded a known-good | `never`, WARNING, `issue_type=CHECKDB_NEVER` |
| DBINFO could not run (`User 'guest' does not have permission`) | the **monitoring** — the collector lacks rights | one instance-level `checkdb_coverage` row, `issue_type=CHECKDB_UNREADABLE` |

The permission case is probed once up front and emitted as a single row, because the grant is
instance-wide: reporting it per database blamed 11 databases for one missing GRANT. Age thresholds
are `DECLARE`d at the top of the SQL (the convention `063_login_health` already uses):
`@stale_warn_days = 7`, `@stale_crit_days = 30`.

**`tempdb` is excluded from the cursor.** It is recreated from `model` at every
service start, so its DBINFO page — and with it `dbi_dbccLastKnownGood` — is new after every
restart. Running CHECKDB on tempdb therefore never durably records a known-good, and the row came
back `never` forever: 11 permanent WARNINGs, one per instance, that no action could clear. A check
nobody can pass is the mirror image of the bug this section is about — a metric that cannot fail is
not a check, and one that cannot pass is not either. `master`/`model`/`msdb` stay in, because their
known-good **is** durable, so `never` there is a real finding somebody can close.

The metric produces one row per database and the estate has 112 of them, so it carries
`condition_grouping` on `instance_key` + `issue_type` — the finding is "this instance never runs
CHECKDB", not 112 separate findings. Adding severity to a per-database metric **without** grouping
is how `QUERY_STORE_QUERY_ISSUES` came to emit 96 identical warnings a day per database.

The `legacy_2008r2` variant exists because `TRY_CONVERT` is 2012+ and fails the whole batch at compile
time. It converts one value at a time inside the cursor rather than in a set-based `CASE`: a guard and a conversion in the same `CASE` are not ordered, so
one unparseable value would raise 241 and take every row with it. `CONVERT` is pinned to style
`121` because `dbi_dbccLastKnownGood` comes back as `'yyyy-mm-dd hh:mm:ss.mmm'`, a shape that
`datetime` reads through the session `DATEFORMAT` — under `dmy` the age would be silently wrong by
up to eleven months.

## Truncation must never be silent

The shared result cap is 100 rows (`lib.sql_text.MAX_RESULT_ROWS`), sized for a Telegram-shaped
answer. Inventory-shaped metrics exceed it, and a cut result set was **indistinguishable from a
complete one**: `STORAGE_FILE_PLACEMENT` reporting exactly 100 rows meant "the first 100 of an
unknown number".

Two halves to the fix, and both are needed:

- The reader fetches one row past the cap and reports `truncated`; the metric executor logs a
  warning naming the metric and the cap. A future truncation announces itself instead of quietly
  deleting findings. The reader was `sql_execution.execute_cursor_batches` then; since 0.25.0 it is
  `sql_run.execute_capture`, the one `run-sql` runs on (rules R11), read at the 100-row preview cap
  unless the metric sets `max_rows`.
- Metrics whose output is an inventory declare their own `max_rows` in
  `data/metric_definitions.json`: `MAINTENANCE_STATISTICS_AGE` 20000,
  `DATABASE_CONSTRAINT_HEALTH` / `STORAGE_FILE_PLACEMENT` / `MAINTENANCE_HEAP_FRAGMENTATION` 5000
  (`MAINTENANCE_INDEX_USAGE` already had 100000).

Writing a metric that returns one row per object? Declare `max_rows`, or it silently stops at 100.

The same rule applies to what a collector reads *before* it produces rows. `OS_EVENTLOG_CRITICAL`
derives three facts — a count, the newest timestamp, the top 3 event ids — and reading a whole 24h window of a
screaming log for them would time out exactly while the log screams. Both variants read at most `OS_EVENTLOG_MAX_EVENTS` (default 500) of the
**newest** events and report `truncated=yes, count_is_a_floor=yes` when they hit it.
`metric_value` stays a plain number so the chart and any `warning_threshold` still parse it.

## An FCI is not an Availability Group

`AVAILABILITY_DATABASE_HEALTH` queries Always On AG DMVs. On a Failover Cluster Instance it
truthfully answers `NOT_CONFIGURED`, and that was being read as "HA is fine" — the ERP FCI
(192.0.2.115 / .113, listener `SALESCLUSTER`) had no cluster monitoring at all.

`CLUSTER_FCI_HEALTH` (`dbabrain/metrics/collectors/os/windows/015_os_failover_cluster.ps1`, `collector_type:
cmd`) reports what an FCI's health actually lives in: nodes, quorum and witness, roles and which
node owns them, resources that are not Online, failover events in the last 24h, and services.

Two rules it cannot break:

- **Role-aware, or it reports a healthy cluster as broken.** Exactly one node runs SQL at a time;
  on the passive node the service is stopped and that is *correct*. The script works out whether
  this node owns the SQL role, then judges `MSSQLSERVER` / `SQLSERVERAGENT` against that.
  `ClusSvc` is the exception — it must run on every node. A naive "is MSSQLSERVER running" check
  calls the passive node down on every poll, forever.
- **Not every resource carries the service.** `SQL Server CEIP` is Microsoft telemetry and is
  routinely switched off deliberately; it is also what puts the SQL group into `PartialOnline`.
  Reporting either as CRITICAL made a serving cluster permanently red on its first run. Ancillary
  resources are LOGGING, `PartialOnline` is WARNING, and a SQL role that is genuinely `Offline` or
  `Failed` is still CRITICAL.

A host that is not a cluster node reports `NOT_CLUSTERED` / OK, the same way the AG metric reports
`NOT_CONFIGURED` — most targets are not cluster nodes and must not alert about it.

## Cumulative counters are not current performance

`sys.dm_io_virtual_file_stats` and `sys.dm_os_wait_stats` are totals **since the engine started**.
Dividing them gives an average over that whole period, never the current value. One bad afternoon last winter keeps the tile red forever, and a problem starting
this morning is diluted to invisibility by the good months behind it.

Read `PERFORMANCE_IO_LATENCY` with that in mind. **It grades nothing** (every row LOGGING, on SQL
Server, Oracle 9i and PostgreSQL alike): it stores the raw counters (`io_stall_read_ms`,
`io_stall_write_ms`, `reads`, `writes`, `counters_since`, `file_type`) and store metrics grade the
interval between two of its reads (*Store reads*: `SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL`,
`ORACLE_FILE_READ_LATENCY_INTERVAL`, `POSTGRES_IO_READ_LATENCY_INTERVAL`; log writes
`PERFORMANCE_LOG_WRITE_INTERVAL`). The report pages difference the same counters into the last hour for the figure
they show, under the interval metrics' grade (`docs/06`, *Disk latency and page life expectancy*). Oracle's two
variants (`v$filestat`, 9i+ and 8i) write the same five fields, the stall in milliseconds (`readtim` / `writetim`
are centiseconds, and stay 0 where `timed_statistics` is off).

### `PERFORMANCE_WAIT_STATS` samples its own interval

`014_sqlserver_wait_stats.sql` (both variants) no longer reads the DMV once. It reads it, waits
five seconds, reads it again, and reports the **difference** — so `metric_value` is seconds of wait
accumulated during that sample, not since boot.

The reason is measured. On 192.0.2.115 with 22 days of uptime, the cumulative reading made
`SOS_WORK_DISPATCHER` the top wait on **all 350 samples** at 361,631,036 seconds, graded OK every
time, while users were blocked on `LCK_M_U` for up to 30 minutes. An idle-scheduler counter accrues
a second per scheduler per second, so on a long-running instance it out-ranks every real wait
forever and no threshold placed on it can ever move.

This does **not** reopen the design below. Both samples are taken inside one execution, so nothing
is stored on the target or in the runtime store, and the metric still grades itself in its own SQL.
No policy module, no store lookup, no per-metric branch in the collector.

Three things that fix required, each found by running it against the estate rather than by reading:

- **The benign list is load-bearing now.** On a cumulative reading an idle wait is a big number; on
  an interval it *is* the whole interval. `SOS_WORK_DISPATCHER`, the Query Store, HADR and
  parallel-redo idle waits were all missing, and each one topped the chart on some instance until
  it was added. Both variants now carry the same list.
- **Each sample is materialised into a table variable before it is aggregated.** Aggregating
  straight out of the DMV returns split groups on some builds: on a major-version-10 instance the
  DMV held 490 rows and 490 distinct wait types under either collation, and
  `INSERT … SELECT … GROUP BY wait_type` still failed with a duplicate-key violation.
- **Two gates keep it quiet.** A top wait under one second is OK, and so is any interval whose
  average waiting-task count (total wait ÷ elapsed) is below 10% of `cpu_count`. Without the second
  gate, 4.79 s of total wait over a 5 s sample on a 60-core box — an instance doing almost nothing —
  raised WARNING on a 49% signal-wait ratio, every 150 seconds, forever.

Lock waits are deliberately **not** in the pressure list that raises WARNING. `LOCK_BLOCKING_SESSIONS`
already alerts on blocking with the session, the chain and the SQL text. This metric's job for locks
is to be the evidence, not a second siren.

**PostgreSQL, sampled.** PostgreSQL keeps no cumulative wait counters - only
`wait_event` at the instant it is read - so `014_postgresql_wait_stats.sql` reads the active client
sessions ten times, half a second apart, inside one statement, and counts: a session seen in
`DataFileRead` at 7 of 10 samples spent about 70% of the sample reading pages (`metric_value` is that
share of the span, in seconds). The samples are independent only because each one calls
`pg_stat_get_activity()` with an argument that depends on the sample row, after its own `pg_sleep`
and `pg_stat_clear_snapshot()`: a function in `FROM` with a constant argument - the
`pg_stat_activity` view - is materialised once and rewound, and would return the first sample every time. The grading is SQL Server's: fewer than 2 sessions
waiting on average is idle and OK (the floor's minimum - PostgreSQL cannot read its CPU count from
SQL); WARNING when the top wait is I/O, `LWLock`, `BufferPin` or `SyncRep` and holds 50% of the
sampled waits; `Lock` ranked as evidence, never graded; `Client`, `Timeout`, `Extension` not the
server waiting; an active session with no wait event is on CPU, reported and not graded - there is no
run queue to read.

`PERFORMANCE_IO_LATENCY` takes no in-query sample: one gives a file's latency over five seconds, and the question
asked of I/O — *how much did this instance read and write in the last hour* — is a sum over every file that no single
execution can produce cheaply. `PERFORMANCE_WORKLOAD_COUNTERS` carries that sum.

### An interval is graded by a store metric, never by the collector

A collector that differenced its own rows would take a policy module, a store lookup and a
`if metric.metric_code == ...` branch in the layer every metric passes through. A metric is collected and it grades
itself, in its SQL or its command; what needs an earlier reading is a metric of its own with the method `store`
(*Store reads*, below), which any cumulative metric can have.

### Interval *reporting*, which is a different thing

Three collectors record cumulative counters and grade **nothing**; the arithmetic lives in
`dbabrain/lib/interval_rates.py` and runs in the **report**, not in the collector. No policy module,
no store lookup in the collect path, no per-metric branch, and no metric's severity depends on it.
A collector that records a number and never judges it is the same shape as `PAGE_LIFE_EXPECTANCY`.

| Metric | Source | Cadence | What it carries |
| --- | --- | --- | --- |
| `PERFORMANCE_WORKLOAD_COUNTERS` | SQL Server: `sys.dm_os_performance_counters`, `sys.dm_resource_governor_resource_pools`, `sys.dm_io_virtual_file_stats`, `sys.dm_os_ring_buffers`. Oracle 10g+: `v$sys_time_model`, `v$osstat`; 8i/9i: `v$sysstat` | 900 s | SQL Server: 27 totals - CPU ms (only where the pools count it, below), batch requests, transactions, compilations, page lookups, physical page reads/writes, read-ahead, checkpoint and lazy-write pages, full scans, page splits, work files/tables, lock waits and lock wait ms, deadlocks, log flushes and log bytes, and the instance-wide sum of file reads/writes, bytes and stalls - plus three scheduler-monitor **gauges** (`sql_cpu_pct_sampled`, `host_cpu_pct_sampled`, `cpu_sample_minutes`). Oracle: `cpu_usage_ms` (DB CPU + background cpu time), `host_busy_ms` / `host_idle_ms`. Every message carries `cpu_count`, `schedulers_online` (the CPUs the engine may use) and `edition` |
| `PERFORMANCE_QUERY_STATS_TOTALS` | `sys.dm_exec_query_stats` | 1800 s | CPU, elapsed, logical reads/writes, physical reads, executions — plus `cached_plans` and `cache_baseline_minutes`, which are gauges and are marked as such |
| `PERFORMANCE_WAIT_TOTALS` | `sys.dm_os_wait_stats` | 900 s | cumulative wait ms for a **fixed** watch list, plus `lock_waits` (every `LCK_M_*` together) and `all_waits` (every non-benign wait, the denominator for a share) |
| `PERFORMANCE_MEMORY_GAUGES` | `sys.dm_os_performance_counters`, `sys.dm_os_sys_memory`, `sys.dm_os_process_memory`, `sys.dm_os_memory_brokers` | 900 s | 16 **gauges**, not totals: total/target server memory, the data/stolen/free split (2008 R2: from Buffer Manager's pages, since 2.11), memory grants pending and outstanding, page life expectancy plus the per-NUMA-node minimum and node count, host physical and available memory, the two low-memory flags, and how many memory brokers are being told to shrink |

Four things about them are load-bearing:

- **`counters_since` is carried in every message.** After a restart the totals begin at zero, so a
  delta across one is the new absolute value — a burst of work that never happened. A busy instance
  can pass its own previous totals within the hour, so nothing about the values themselves says the
  baseline moved. A pair whose markers disagree is refused.
- **Only `cntr_type = 272696576` is read** from `sys.dm_os_performance_counters`. That is the
  cumulative family. `Log Flush Wait Time` and `Processes blocked` sit in the same DMV as
  instantaneous gauges, and a differenced gauge is a number that looks like a rate and is not one.
- **The wait item set is fixed, never a top-N.** Two collections that do not share an item cannot
  be subtracted, so a top-N collector would have nothing to difference for exactly the wait that
  just became interesting. Every watched type is emitted every run, zero included.
- **CPU comes from the resource pools, not from the plan cache.** Summing
  `sys.dm_exec_query_stats.total_worker_time` undercounts by an unknown amount — an evicted plan
  takes its totals with it, and an uncached ad-hoc batch was never in the sum. Both are reported so
  the page can divide them: query CPU far below pool CPU means the expensive work is not in the
  cache, and the plan-cache rows are a fragment of the hour rather than its total.
- **…and only where the pools count it.** Resource Governor is an Enterprise feature:
  on Standard, Web and Express the DMV lists the internal pool alone and its total never moves. `cpu_usage_ms` is written only when the `default` pool is listed
  (`pools_account_cpu=1` in the message). Every edition also writes the scheduler monitor's
  per-minute readings from `RING_BUFFER_SCHEDULER_MONITOR`, averaged over the 15 minutes since the
  previous collection - the SQL Server process's share of the host, and the host's busy share
  except on Linux, where SystemIdle reads 0. Those are gauges, listed in `workload.GAUGE_ITEMS` and
  never differenced. `schedulers_online` is the `VISIBLE ONLINE` count: Standard stops at 24 cores,
  so a 60-CPU host gives SQL Server 48, and a percentage of 60 reads 80 at full load.
- **Oracle: CPU, then throughput.** From 10g
  `v$sys_time_model` holds DB CPU and background cpu time in microseconds and `v$osstat` the host's
  BUSY_TIME and IDLE_TIME in hundredths of a second - in-memory V$ views, not AWR, so no Diagnostics
  Pack. 8i and 9i have only `v$sysstat` *CPU used by this session*, which counts a call when it ends.
  `schedulers_online` is the instance's `cpu_count`, held to 16 on Standard Edition 2 and 2 on Free
  and Express. The rest of `v$sysstat` goes under the table's keys where it means the same thing -
  `transactions` (user commits + rollbacks), `page_lookups` (session logical reads), `page_reads` /
  `page_writes`, `log_bytes_flushed` (redo size), `log_flushes` (redo synch writes), `logins`,
  `deadlocks` (enqueue deadlocks), `sql_compilations` (hard parses), `workfiles_created` (disk sorts),
  `io_*` (physical read / write total requests and bytes, 10g+) - and under its own where SQL Server
  has none: `user_calls`, `executions`.
- **PostgreSQL: `075_postgresql_workload_counters.sql`.** `pg_stat_database` summed
  over the cluster: `transactions`, `page_lookups` (blks_hit + blks_read), `page_reads`, `rows_read`,
  `rows_written`, `temp_files` / `temp_bytes`, `deadlocks`, `logins` (`sessions`, 14+, read through
  `to_jsonb` so 10 - 13 parse); `io_reads` / `io_stall_read_ms` only with `track_io_timing` on - off,
  `blk_read_time` is a flat 0 the page would print as a measured latency; `log_bytes_flushed` from
  `pg_current_wal_lsn()` on a primary only. `counters_since` is the later of the postmaster's start
  and the newest `stats_reset`. No CPU - PostgreSQL keeps none; it comes from `OS_CPU_COUNTERS`.

`PERFORMANCE_QUERY_STATS_TOTALS` is the expensive one and runs at half the others' cadence for a
measured reason. Aggregating the plan cache scans it: on an instance with some 80,000 cached plans it can exceed
the 60-second timeout cold and return in 0.4 s once warm. Raising the timeout is the wrong fix; holding a
plan-cache scan open on a production instance for minutes is worse than a missing reading. An
instance where it keeps timing out is telling you about its own plan cache (`optimize for ad hoc
workloads`); disable it for that target through `metric_overrides` until that is fixed.

All four are `report_policy.collect_only` (a counter that ticks is not an alert) **and**
`chart_summary_only` (a since-boot total plots as a straight ramp, on every item). What renders
them is the Workload section of `server-metrics.html` and the workload chips on
`database-inventory.html` — see `docs/06_reports_app.md`.

#### Attribution: `PERFORMANCE_LOG_BY_DATABASE` and `PERFORMANCE_TOP_QUERIES`

They say which database wrote the log and which statements did the work. Same contract as the three counters above (raw, cumulative,
`counters_since`, never graded, `collect_only` + `chart_summary_only`), with one difference in
shape: **one row per entity** — per database, per `query_hash` — with the totals as `key=value`
fields in the message, the way `PERFORMANCE_IO_LATENCY` stores one row per file.

| Metric | Source | Cadence | What it carries |
| --- | --- | --- | --- |
| `PERFORMANCE_LOG_BY_DATABASE` | `sys.dm_os_performance_counters` (object `Databases`, per database), `sys.dm_io_virtual_file_stats` joined to the **log** files | 900 s | log bytes flushed, log flushes, log flush waits (commits that waited), transactions, write transactions; the log files' writes, bytes written and **write stall** |
| `PERFORMANCE_TOP_QUERIES` | `sys.dm_exec_query_stats` grouped by `query_hash`, text from `sys.dm_exec_sql_text`, database from the object or `sys.dm_exec_plan_attributes` | 1800 s | per statement: executions, CPU, elapsed, logical/physical reads, logical writes, min/max elapsed per execution **since cached**, plan count, first-cached and last-execution time (UTC), database, object, a 200-character snippet |

What is load-bearing:

- **Per-database flush *wait time* comes from the log files, not from the perf counter.**
  `Log Flush Wait Time` and `Log Flush Write Time (ms)` are gauges in `Databases` (the value for the
  last second) and are not read — the `272696576` rule above. The log file's cumulative
  `io_stall_write_ms` is the time this database's log writes took; divided by its writes over the
  window it is the log write latency the committing sessions waited on.
- **The top-query row set is a union of six rankings, 25 deep** (CPU, elapsed, logical reads,
  physical reads, logical writes, executions) — at most 150 rows, usually 50–80. The page shows 20;
  the depth is what lets the next collection find this one's rows to subtract. Same scan, cadence
  and 60-second timeout as `PERFORMANCE_QUERY_STATS_TOTALS`, for its measured reason.
- **The snippet is last and neutralised.** `interval_rates.message_fields` keeps the *last* value of
  a key, so a statement reading `WHERE cpu_ms=5` would overwrite the row's own `cpu_ms`. Every `=`
  in the statement is spaced out and the snippet is the final field, read by the report as
  everything after `text=`. 200 characters: the page is served and ad hoc statements carry literal
  values.
- **Two things the engine does not have, stated rather than approximated.** No DMV attributes log
  bytes to a procedure — logical writes per query is the proxy, and the page calls it that. And no
  DMV keeps a latency distribution, so there are no P50/P95/P99: min and max per execution since the
  plan was cached is a spread and is labelled as one. Real percentiles need an Extended Events
  session on each instance, which is DDL on production and is not made.

#### `PERFORMANCE_MEMORY_GAUGES` is the same shape and the opposite arithmetic

It records like the three above and grades like them (nothing), but **every value in it is a gauge**:
a reading of the moment rather than a total since start-up. That single difference decides all of
its handling, and it runs the other way from the rule above it:

- **Nothing here is ever subtracted.** The difference between two page-life-expectancy readings is
  a figure that looks like a rate and means nothing. The report summarises several readings into
  latest / lowest / highest over the same windows instead — `interval_rates.window_gauge`, beside
  `window_delta`, under a name that says which arithmetic it is.
- **Only `cntr_type = 65792` is read** from `sys.dm_os_performance_counters` — the plain-gauge
  family, the exact mirror of the `272696576` filter above, and for the same reason in reverse.
- **`counters_since` is carried anyway.** A gauge survives a restart in a way a counter does not,
  so the window is kept rather than refused — but page life expectancy starts near zero after a
  restart and climbs, so a minimum drawn across one is the restart and the page must say so.
- **Per-NUMA-node page life expectancy is carried separately.** On a NUMA instance the Buffer
  Manager figure is a combination of the nodes, not the worst of them. Measured on
  192.0.2.250: the instance read 141 with its five nodes at 298 / 265 / 170 / 60 / 168.
- **Buffer cache hit ratio is deliberately absent.** It counts a read-ahead page as a hit, so it
  reads 99.99% on exactly the scan-heavy workload the section exists to describe.

It does not replace `SYSTEM_CPU_MEMORY` or `PAGE_LIFE_EXPECTANCY`, which grade and alert on the
moment they ran — the same split as `PERFORMANCE_WAIT_TOTALS` beside `PERFORMANCE_WAIT_STATS`. An
alert has no use for a series and a report cannot be built from an alert.

### Row caps are per metric

`lib.sql_text.MAX_RESULT_ROWS` (100) is the shared default and is right for a signal metric: a
hundred blocking sessions is already an incident and the rest is noise. An inventory metric is the
opposite — truncating it to 100 turns a complete picture into an arbitrary sample that still looks
complete. Set `"max_rows"` on the metric definition instead of raising the global constant, which
would change every metric at once.


## Severity Policy

| Situation | Status | Report |
| --- | --- | --- |
| Metric value breaches critical threshold | `CRITICAL` | critical report, `[CRITICAL EVENTS]` |
| Failed Agent / scheduler jobs (`JOB_FAILED`) | by the 24-hour fail rate: >= 70 % `CRITICAL`, >= 50 % `WARNING`, any failure `LOGGING` | by resulting status |
| Metric value breaches warning threshold | `WARNING` | warning report, `[WARNING EVENTS]` |
| Target unreachable / no connection / auth rejected | the metric's `connection_error_severity` (default `WARNING`) | by resulting status |
| Collection failure after connecting (query error, subprocess error, parse error, missing tool) | the metric's `execution_error_severity` (default `WARNING`) | by resulting status |
| No data collected within window | `NO_DATA` | warning report |
| Metric collected and within thresholds | `OK` | logging report only |

**Key rules:**

- Beyond a threshold breach, `CRITICAL` is also what a metric may declare for its *own* failure —
  see **Failure severity** below.
- The `ERROR` status in stored results means a collection failure. For routing purposes it is treated identically to `WARNING`: the warning report takes `WARNING`, `NO_DATA` and `ERROR` rows (`reports/metrics_reports.py::_rows_for_level`).
- The level reports do not group by kind of finding: each row is one line, `host / METRIC_CODE / item: value; message`.

**Report format** (`reports/metrics_reports.py::_format_metric_event_report`):

```
[WARNING REPORT TITLE]
Run: ...
Duration: ...
Raw Warning Rows: N
Warning Events: N

[WARNING EVENTS]
- host / METRIC_CODE / item: value; message
```

```
[CRITICAL REPORT TITLE]
Run: ...
Duration: ...
Raw Critical Rows: N
Critical Events: N

[CRITICAL EVENTS]
- host / METRIC_CODE / item: value; message (3 readings, the latest shown)
```

`Raw ... Rows` counts every row in the window; `... Events` counts one per server / metric / item, printed at its
newest reading with how many readings the window held. A metric runs every 150 s and the window is 900 s, so a state
that held used to print the same line up to six times.

## Failure severity — `connection_error_severity` / `execution_error_severity`

Every metric in `data/metric_definitions.json` declares what a **failed collection** of it is
worth, split by which half of the attempt broke:

```json
{
  "metric_code": "INSTANCE_STATUS",
  "active": true,
  "connection_error_severity": "CRITICAL",
  "execution_error_severity": "CRITICAL"
}
```

| Field | Applies when | Typical value |
| --- | --- | --- |
| `connection_error_severity` | the collector never reached the target — connect refused, host unreachable, auth rejected, no usable credential | `CRITICAL` for availability metrics, `WARNING` elsewhere |
| `execution_error_severity` | the collector connected, then the check failed — SQL error, permission denied, non-zero exit, unparsable output | `WARNING` |

Accepted values: `OK`, `LOGGING`, `WARNING`, `CRITICAL`, `ERROR`, `NO_DATA` (`WARN` is read as
`WARNING`). A value outside that set is a load error, not a silent fall back — a typo would
otherwise downgrade the one metric the operator most wanted paged. A metric that omits the fields
defaults to `WARNING` on both, which is the flat behavior every collection failure used to get; a
missing field must never stop the catalog from parsing, because that would stop the whole estate's
monitoring.

**Why the split.** Collection failures were graded flat `WARNING` on the theory that `CRITICAL`
belonged to threshold breaches. For an availability metric that inverts the meaning of the result:
when `INSTANCE_STATUS` cannot connect, "the instance did not answer" *is* the finding, and
reporting it below a full transaction log understates the estate's most serious event. But "the
server is down" and "this check is broken" are different claims, and a capacity query failing on
one host genuinely is a warning — so the answer belongs to each metric, per phase, in config.

**Which phase a failure is.** The raiser says so; the message is only a fallback. The connect and
the execute are held apart where they run - `common.cli metric-batch` answers each item's error
with the phase it declared - and `dbabrain/metrics/executor.py` raises `MetricConnectionError` /
`MetricExecutionError` from that answer. The script transports' verdict is read off the
`remote_exec` exception class, in `common` too (auth rejected and host unreachable are the session;
a timeout is the session only when no command had been sent yet). Anything that declares no phase is
classified from its message by `dbabrain/lib/event_policy.py::resolve_failure_phase` — the legacy
Oracle bridge is the real case, since it connects and queries in one call. **Unknown counts as an
execution failure**, never a connection one: the louder claim is never made on a guess.

**Per-target tuning still wins - over the alert, not the grade.** `metrics.severity_map` (target-level, metric-level
or item-level in `db_instances.json`) decides the level a row's **alert** is told at, so an instance that is *expected*
to refuse every connect — a mounted Data Guard physical standby answering ORA-01033 — can be told at `LOGGING` without
weakening the metric for the rest of the estate. The collector **stores the grade** and never reads the
map: the
map's one reader is `lib.severity_map`, called where an alert is decided - the warning / critical and backup health
reports (`reports.metrics_reports._filter_rows_for_reports`), `metrics.cli alert-summary` and the pages' restart
block - and by the server and fleet pages to mark a finding *silenced*. A row a map lowers is told as a copy at its
alert level whose message ends with `Policy: severity remapped X->Y by metric_overrides.` Rows stored before 2.4
keep their lowered status (no history is rewritten); the SLA reads the stored status. The target-level map is
written by `common.cli metric-severity` with `"metric_code": "*"` (a machine that is switched off on
purpose), with its reason in `metrics.severity_map_note`; a metric's or an item's own
map still wins over it key by key.

`INSTANCE_STATUS` is `CRITICAL`/`CRITICAL` and `OS_SERVICE_INVENTORY` `LOGGING`/`LOGGING`; every other metric in the
catalog is `WARNING`/`WARNING`. `INSTANCE_STATUS` is one multi-engine metric with SQL Server, Oracle, MySQL
and PostgreSQL variants, so that setting covers every engine at once.

## Where a metric runs: `common.cli metric-batch` (0.24.0)

`metrics` decides; `common` runs. Deciding is this app's: which metrics are due, the file that fits
the target, a script's environment and `env_secrets`, the password, the argv of a local script -
and what an answer means: the JSON-rows contract, the phase that grades a failure, the severity map,
the stored row. Running is an operation, and operations are `common`'s (rules R03, R10): the
driver connect, the per-database walk, the 8i bridge, a script over SSH/WinRM or on this machine.

A target's due metrics go to `common.cli metric-batch` **as one request** - still one after
another, in catalog order, inside it - because a process per metric was measured at 43-138 s of
interpreter start-up a pass (`tests/tree/test_app_common_imports.py`). **A windowed metric runs in a
batch of its own**, so the minutes a CHECKDB takes never hold the quick metrics' rows back from the
store. Each row is stamped with when *its* metric started, not the batch. A batch that does not
answer at all - a driver hung below its own timeout - fails its items with the reason after a
bound well past what its items may take, where in-process it held that server's worker for the rest
of the pass.

### A pass keeps a few `metric-batch` processes

A batch run as a **process** of its own pays for an interpreter, the tool's imports, the answer models and a
driver, most of the time to run one statement (`INSTANCE_STATUS`, every 30 s).

A pass now **keeps** `metric-batch` processes - the command's standing form,
`metric-batch - --standing` ([13](./13_common.md)), reached through `transport.standing`
([15](./15_transport.md)) - and hands them its batches one after another:

- **It opens them at its first batch, and its process closes them when it ends**, whichever way it
  ends. They are its children, reached over pipes only. A pass a person runs closes them before it
  writes its run row; the process the scheduler starts hands them on to its next pass
  ([below](#one-collect-process-goes-on-from-pass-to-pass-28)).
- **How many, for how long, how long one is waited for on its way out, and how long the process that
  keeps them goes on, are the node's four numbers**, in `data/metric_definitions.json`:

  ```json
  "collection": { "max_parallel_servers": 16, "batch_workers": 16, "batch_worker_max_batches": 200,
                  "batch_worker_leave_seconds": 5, "collect_process_seconds": 60,
                  "refused_login_sign_ins": 3 }
  ```

  `batch_workers` is the most processes a pass has at once; `batch_worker_max_batches` how many
  batches one serves before it is ended and replaced (what bounds its memory);
  `batch_worker_leave_seconds` how many seconds a process that was asked to leave - the pass closing,
  its batches served - or was ended is waited for before it is ended by force;
  `collect_process_seconds` is the next section's. **None has a default
  in code, and the code holds no other number for the kept processes.** A pass with a batch to run
  and any of them missing fails before it writes anything - no run row, no archived rows - with the
  field's name and the step that writes it: `upgrade-config` step **`batch-workers`**
  (`batch_workers` = the node's own `max_parallel_servers`, 1 where it states none; the others as
  the shipped catalog states them - the step holds no number of its own; a node's own values are
  kept). A pass with nothing due, and a dry run, start no process and read none of them.
- **A process is started only when a batch finds none free, one start at a time**, so a pass of
  short batches uses far fewer than `batch_workers`: while the second process imports, the first
  has answered several batches. A pass runs `min(max_parallel_servers, batch_workers, batches)`
  batches at once - never more than it keeps processes, so a batch that holds its
  `(server, category)` claim always has a process to go to.
- **A batch is answered exactly as before** - the same response, built by the same function, held
  to the same request and answer models - and **a batch that got no answer costs only itself**:
  its metrics fail with `metric-batch did not answer: <why>` (`ran past its deadline of Ns and was
  stopped`, `exited N without a JSON response: ...`, `could not run: ...`) as they always did, the
  process and everything it started is ended, and the next batch that needs one starts another.
  **A batch is never sent a second time.** The deadline is the one a batch always had
  (`_batch_timeout`), counted from the moment it is handed a process.
- **Nothing of one batch is there for the next.** The standing process runs each request in a copy
  of its first context, puts its environment, working directory and socket default timeout back,
  and says when it must not be asked again (a thread still running - a WinRM call abandoned at its
  timeout - or any of those three changed); the pass then ends it. A script a batch starts cannot
  read the next request or write into an answer. `tests/common/test_metric_batch_standing_answers_as_the_one_shot_does.py`
  sends two different targets to one process in a row and reads the second answer for anything of
  the first.
- **A kept process opens no store.** A metric does not read dbabrain's store: what a metric declares as `store_reads` is read by the pass and travels in the
  batch's request, as it reached the one-shot. The rows are in the collector's environment, never
  the process's own, so they are not there for the next batch
  (`tests/common/test_a_standing_process_remembers_nothing_of_a_request.py`, its last test: the
  real command in a node's folder whose `store_config.json` names a store nobody connects to).
- **There is no going back to a process a batch.** If the processes cannot be started, the batches
  that needed them fail and say so.

The whole path - a node's files, a pass, real `metric-batch` processes, the rows and the run message
a person reads - is `tests/metrics/test_a_collect_pass_from_the_nodes_files_to_its_rows_through_kept_processes.py`:
it happens, the next pass, it must not happen (a catalog that states no number), it fails (a batch
that stops answering).

**The run message says what it cost**: a pass that ran a batch ends
`metric_runs.message` with `metric-batch processes: 3 started for 17 batch(es) answered`, and with
the reason for any process ended before the pass closed; `0 started` is a pass served by the processes
of the one before it. That line is how the reuse is read on a node.

Measured on the build PC, offline (25 batches a pass in the worker's mix, 16 at once, against an
address that refuses at once - so the start and nothing else): 0.53 CPU seconds and 2.16 processes
a batch before, 0.08 and 0.50 after; a pass used 5 processes for its 25 batches. What it saves on
the worker is read there, from the line above.

`metric-batch` by hand is the one-shot form and is unchanged.

`tests/metrics/test_metric_outcomes_survive_the_batch.py` was written against the in-process code before
the move, its 23 scenarios held to the rows that code stored; it holds 24 now. The request, the answer and the item
kinds: [`13_common.md`](./13_common.md) → `metric-batch`.

### One collect process goes on from pass to pass (2.8)

On a busy estate a pass ends with the next metrics already due. Its process ended all the same and
the scheduler started another within two seconds: the tool again, and a `metric-batch` process for
each its batches wanted. On an estate of 77 targets that was 17 passes and 118 `metric-batch` starts
a minute, as much CPU as the statements themselves.

So the process the scheduler starts begins the next pass itself, with the processes it keeps - **where
the scheduler would have started one, and nowhere else**. Before each further pass it asks what the
scheduler asks, of the same files and the same store (`db/another_pass.py`):

- the pass before ran something: a pass that finds nothing due is the last, as it always was;
- fewer than `collection.collect_process_seconds` have gone since the process started. The pass under
  way when they are over is finished; `1` is a process a pass;
- the command is still in `app_commands.json`, active, this node's, inside its hours, and due again -
  `repeat_interval` after its newest start. A command that repeats every 120 s still runs every 120 s;
- the scheduler lease still names this node under the number the process was started with: a hand-over
  to the other node waits for the pass that is running, not for a process that goes on;
- nobody asks for a run of the command: a *Run now* is started by the scheduler, in the place the
  process leaves;
- the time left of the command's `timeout`, which the scheduler counts from the start of the process,
  is at least the longest metric timeout of the catalog: the nightly scan that may take 1800 s of a
  timeout of 2400 is never begun where it would be cut.

Each pass is a pass as before: it reads `config.json`, the catalog, the inventory, the logins and the
overrides afresh, claims each batch, has a run row of its own, and says how many processes it started.
`job_runs` holds one row for the process, so `APP-METRICS` shows fewer and longer runs. A collection a
person asks for - `--target-id`, `--metric-code`, `--force`, `--dry-run`, `--test-run`, or `collect` at a
prompt - is one pass. A question that cannot be asked (the store away) ends the process with its pass
done; the one the scheduler starts next meets the outage and says it.

### A server that does not connect is one row, not one per metric (1.5.0)

A SQL Server at an address that answered nothing gave `INSTANCE_STATUS` CRITICAL and a WARNING
`CONNECT_FAILED` row for every other SQL metric due - ~36 on a new install - each after its own
connect attempt (ODBC, then pymssql, each to its timeout): over a minute a pass, and an alert per row,
for one fact. Three things now hold it to one row, and cost a server that answers nothing:

- **A batch asks a refused target once.** Inside `metric-batch`, a connect that failed is remembered
  for the rest of that batch, by database: the later items answer the same failure - same message,
  `connect` phase - without asking again. The next batch asks afresh. A PostgreSQL database that refused
  stands for itself only (`tests/common/test_a_target_that_does_not_connect_is_asked_once_per_batch.py`).
- **The availability batch goes first.** A server's batch of category `availability` (where
  `INSTANCE_STATUS` is - first in it, by the catalog's `gates_the_batch: true`, since 2.1.0) runs before its
  other batches; those wait for that one batch only - never for
  another server, never for a slow category - and if it met a refused connect (`Connection failed:`,
  `Credential not found`, `Credential could not be resolved` on a whole read, never a statement that
  failed after connecting or one database of a walk), the server's other **SQL** metrics are not run
  this pass: no row, so they stay due and the next pass asks again, and the coverage shows them not
  collected. The OS metrics go onto the host another way and still run.
- **One batch's refusals are one row.** The SQL metrics of one batch that all met the same refusal
  keep one row - the CRITICAL one, `INSTANCE_STATUS`'s - and the rest are left due.

The run's message says it first: `SKIP unreachable server=<id> sql_metrics=<n>: <the failure>`. Measured
on a new install against an address that answers nothing: 36 rows and over 60 s before, 1 row and
1-2 s after (`tests/metrics/test_metric_collection_parallelism.py`, the gate tests).

## Package / Files

- `dbabrain/metrics/` - `batch.py` sends a target's prepared items; `executor.py` prepares a SQL
  metric and reads its answer; `collector.py` decides and grades
- `dbabrain/common/metric_batch.py` - where the items run
- `dbabrain/metrics/definition_active.py` - `definition-active`, a definition's flag in every copy in step
- `data/db_instances.json`
- `data/metric_definitions.json`
- `data/metric_importance_overrides.json`
- `dbabrain/metrics/collectors/`
- the runtime store declared in `data/store_config.json` (PostgreSQL in this tree; `runtime/dbabrain.sqlite` when the backend is `sqlite`)

## Runtime Tables

- Writes `metric_runs`.
- Writes `metric_results`.
- Rebuilds `target_health`.
- Reports and SLA read `metric_results`.

## Config Files

`data/db_instances.json` defines database targets, platform metadata, optional `cmd_access`, active flags, and credential references. `data/metric_definitions.json` defines metric codes, `collector_type`, variants, collection interval, and status rules. `data/metric_importance_overrides.json` can override severity/importance by target or metric.

**Switching a definition on or off: `definition-active` (2.1).** A definition's `active` lived in three
copies - the node's `data/metric_definitions.json`, `data/metric_definitions.example.json`, and the catalogue
the package ships (`dbabrain/metrics/catalogue/`) - and switching INSTANCE_CLOCK back on was the same hand
edit in each. `python -m dbabrain.metrics.cli definition-active '{"metric_codes": ["INSTANCE_CLOCK"],
"active": true}'` writes the node's file always; the example and, in a source checkout only, the shipped
catalogue are written when they held the node's flag before the call. A copy that already differed is named
under `left` and not overwritten; the catalogue inside an installed package is never written. The files keep
their formatting - one changed line per definition (`dbabrain/metrics/definition_active.py`).

Metric files live under `dbabrain/metrics/collectors/`. SQL collectors execute `.sql` files. Command collectors execute script variants selected by `target.platform`; `target.cmd_access.method` decides whether execution is `local`, `ssh`, `winrm` or `wmi`.

Five collector transports are defined (a metric declares exactly one via `collector_type`):

| `collector_type` | What it collects | How it runs | File/variant |
| --- | --- | --- | --- |
| `sql` | Database-engine metrics (SQL Server, Oracle, MySQL, PostgreSQL, …) | Connects to the DB and runs the per-engine `.sql` variant (direct, or the legacy Oracle tool for `sql_access.method="api"`/`"subprocess"`) | per-engine `.sql` under `dbabrain/metrics/collectors/<engine>/` |
| `cmd` | OS metrics, **Windows and Linux** | Runs the per-platform script (`.ps1`, `.sh`, or `.vbs` over WMI) per `cmd_access.method` | per-platform script under `dbabrain/metrics/collectors/os/{windows,linux,windows_wmi}/` |
| `store` | Metrics graded from what dbabrain's own store already holds (17 of them) | A read of the runtime store; no server is contacted | a grader under `dbabrain/metrics/collectors/` |
| `docker` | Per-**container** stats (CPU/memory/net/block IO, status, restarts) for a DB-in-Docker target | Runs the metric's script with the target's `container_name` in `$DOCKER_CONTAINER`; transport mirrors `cmd` — local against the worker's mounted `/var/run/docker.sock` by default, or shipped over **SSH** when the target declares an `ssh` `cmd_access` (a remote docker host, e.g. a cloud VM). `collector_type` stays `docker` (not `cmd`) so it is enable/disabled independently of OS metrics | a `.sh` script named by the metric's `file` - `docker/009_docker_container_stats.sh`, and the engines' own under `oracle/` and `postgresql/` (`ORACLE_BACKUP_HEALTH`, `ORACLE_RESTORE_VALIDATION`, `POSTGRES_BACKUP_LAST_RESULT`, `POSTGRES_SERVER_LOG`) - same JSON contract as `cmd` |
| `k8s` | *(reserved)* Kubernetes pod/workload metrics | *not implemented yet* — the type is recognized and any `k8s` metric is skipped cleanly | a script directory alongside the others, not created yet |

Remote execution mechanisms such as SSH and WinRM are target **execution methods** (`cmd_access.method`), not collector types.

**Containerized DBs (Docker).** A database running in a Docker container on a host is modeled as
three concerns, kept separate so nothing is double-collected:

1. **Host OS once** — add a single OS-only target for the VM (`db_type: null`, `platform: linux`,
   `cmd_access.method: ssh`) so CPU/RAM/disk/network/load are collected once for the whole host.
2. **Per-container stats** — each DB-in-Docker target sets `container_name` and gets the
   `docker` metric (`DOCKER_CONTAINER_STATS`); a target with no `container_name` skips docker metrics
   - except one that declares `"host_fallback": true`, which on a target with no
   container and an **SSH** `cmd_access` runs the same script on that host, without
   `DOCKER_CONTAINER`, and is switched off with the target's `cmd` collectors since it logs into the
   host. `POSTGRES_SERVER_LOG` is the one: a container's `docker logs`, a host install's log files.
   Its `restart_count` row warns while a restart is news: Docker's count only grows, so it warned on
   every pass for months after one restart. Since 0.26.0 it is WARNING while the current run started
   less than `DOCKER_RESTART_WARN_MINUTES` ago (default 60; set it in the target's `collector_env`),
   and OK after - the count still in the message.
   **What 100 % is, and the disk.** `docker stats` counts CPU in CPUs, so the `:cpu`
   row carries `cpus` and `cpus_basis` - the container's `--cpus`, its CPU quota, its cpuset, else
   the daemon's `NCPU` with no limit set (`limit_cpus` / `limit_cpu_quota` / `cpuset_<list>` /
   `host_no_limit`, one token so the message reads back) - and a `:cpu_share` row is that share,
   WARNING >= 80 %, CRITICAL >= 90 %. Each mount's volume is read with `df` inside the container,
   one row per filesystem (`<container>:disk:<mount>`: `total_gb`, `used_gb`, `free_gb`,
   WARNING >= 85 %, CRITICAL >= 95 %); a container with no `df` writes none.
3. **SQL as usual** — the DB target still collects its `sql` metrics over its published port.

So a DB-in-Docker target collects `sql` + `docker`; the shared host OS lives on the VM target;
OS (`cmd`) metrics are turned off on the container targets with `metrics.disabled_collector_types: ["cmd"]`.

## A read that is bounded, and a threshold that is configuration (0.28.0, 1.1.0)

`LOCK_TRANSACTION_HOLDERS` reads `sys.dm_tran_locks`, which costs by the lock: about 11 microseconds each on
a busy server (59,000 locks in 0.65 s), so 10 million is two minutes. Both SQL Server variants (2012 and
later, and `legacy_2008r2/`) open with the same block, word for word, which reads the size first -
`Lock Owner Blocks` from `sys.dm_os_performance_counters`, the locks in use now; not the lock manager's
memory, which stays after the locks are gone (30 GB with 14,000 locks in use).

| | |
| --- | --- |
| At or below the limit | every lock, **grouped as it is read** into a table made before the read (`HASH GROUP`, `MAXDOP 1`): 58,742 locks become 8 rows. Until 1.1.0 it was `SELECT ... INTO`, a row per lock: on one server the six times this metric was the head blocker (13 to 68 sessions, `LATCH_EX`) it was writing more than a million rows to tempdb inside the statement that read them |
| Above the limit | the first `lock_sample_rows` rows, **sampled**, no temp table. The view gives its rows as it walks the lock hash, so `TOP` ends it early and the cost no longer depends on how many locks there are. 10,000 of 62,736 locks gave the two largest holders 59.8 % and 34.9 % (the whole: 62.4 % and 35.7 %); 20,000 of 85,140 gave 46,701 and 35,486 locks (counted whole seconds before: 46,766 and 35,453). The `DATABASE` locks, one per connection, come first and are not counted |
| What it says | item `lock_scan_sampled`: the locks in use in millions, the limit, how many rows were sampled, what share of the locks that is and how long it took, the lock memory, and each holder; and a row per session (up to five with 1 % or more, plus the oldest transaction): its share, its locks (estimated from the share and the counter), login, host, `client_ip`, program, database, its transaction's age and log, and how many sessions wait on it |
| Its severity | never the count's: jobs here build 2 to 20 million locks and end. A session with `lock_holder_min_share_pct` of the sample is **CRITICAL** when its transaction is `lock_holder_critical_seconds` old, or is 15 minutes old and somebody waits on it; **WARNING** at `lock_holder_warning_seconds`, or when somebody waits on it; else LOGGING. The server's row is its worst holder's |
| A past peak | a sample that ends before `lock_sample_rows` is every lock there is, whatever the counter says (it is refreshed periodically and kept 15.7 M for eight minutes after a job ended): LOGGING. So is a count no open transaction is old enough to have built at `lock_count_credible_locks_per_second` (2,000,000) |

Where the counters are not available the block reads 0 and the locks are read whole as they always were - the
guard fails open. One SQL Server 2012 instance of this estate reads 0 for every lock counter.

The numbers are `sql_settings` of the metric's SQL Server variants: `lock_scan_skip_above` (1,000,000 since
1.1.0, about 11 s of reading; 2,000,000 before; its name is from when the read was skipped), `lock_sample_rows` (200,000),
`lock_holder_min_share_pct` (10), `lock_holder_warning_seconds` (1800), `lock_holder_critical_seconds` (14400),
`lock_count_credible_locks_per_second` (2,000,000). A node's `metric_definitions.json` that states one the
installed SQL does not declare fails the metric: the code goes to a node before the file.

### `sql_settings` - a number the SQL takes from configuration

A collector's thresholds are literals in its SQL, which was the one place a threshold could not be
configured: the limit above depends on the estate, and the only way to change it was to edit a
shipped file. A metric may now state

```json
"sql_settings": {
  "lock_scan_skip_above": 1000000,
  "lock_count_credible_locks_per_second": 2000000
}
```

and its SQL declares the same name with its default, on a line of its own:

```sql
DECLARE @lock_scan_skip_above bigint = 1000000;
DECLARE @lock_count_credible_locks_per_second bigint = 2000000;
```

`lib.sql_text.apply_sql_settings` writes the configured number into that `DECLARE` before the file
is prepared. The file stays runnable by hand as it is - the default is in it.

Deliberately narrow, because this writes into SQL text:

- **a number and nothing else** - a string is refused whatever it holds, and so is `true`. There is
  no quoting to get wrong because nothing that needs quoting is accepted;
- **a name the file declares, exactly once, in exactly that shape.** A setting the file does not
  declare fails the metric: an operator who raised a limit that no SQL reads would believe it was
  raised;
- every variant of the metric has to declare it - `tests/metrics/test_a_lock_manager_too_large_to_scan_is_not_scanned.py`
  applies each metric's settings to each of its supported variant files;
- **a number that is one engine's goes on that engine's variants**: a variant may state its own
  `sql_settings`, written over the metric's when that variant runs (`collector._sql_settings_for`).
  `LOCK_TRANSACTION_HOLDERS`'s limits are on its SQL Server variants since 0.30.0: stated for
  the metric, they failed its new PostgreSQL and Oracle files, which have no lock manager to guard;
- **a number that is one target's goes on that target** (2.1.0): db_instances.json
  `metrics.metric_overrides.<CODE>.sql_settings` is written over the metric's and the variant's for that
  target. `POSTGRES_REPLICATION`'s `expected_replica_count` - how many standbys a primary is meant to have,
  which the cluster cannot say - is 0 in the catalog and a primary's own count there; the SQL grades it (fewer
  connected than expected CRITICAL on every primary row, none expected and none connected OK). Until 2.1.0
  it was `metrics.expected_replica_count`, read by the engine (`upgrade-config` `metric-inputs` moves it).
- **Oracle and PostgreSQL** (2.1.0) read no `DECLARE`: their files state a number in a
  `params` CTE (on 8i, an inline view), **one setting a line** - `<number> AS name`, an optional
  `SELECT` before it, an optional comma and `--` comment after it. `SELECT 300 AS warn_seconds,
  3600 AS critical_seconds` on one line is not a setting; the count across both shapes must be one.

### Thresholds stated in the definition (2.1.0)

A metric's numbers are stated in
`metric_definitions.json`, and the file keeps the same number as its default so it still runs by hand:

| Collector | Where the JSON states it | Who writes over it |
| --- | --- | --- |
| SQL (any engine) | `sql_settings`, on the metric or on the variant whose file declares it | a node's own `metric_definitions.json` |
| cmd (bash, PowerShell) | `collector_env` on the metric - `{"OS_PATCH_WARN_DAYS": 45}`: a number or a word, never a secret, never `DBABRAIN_*` | the target's `metrics.collector_env`, then its `metric_overrides.<CODE>.collector_env` (`db_instances.json`) |

`tests/metrics/test_a_metrics_thresholds_are_stated_in_its_definition.py` holds every stated number to
the file's own default (a `DECLARE`, a `params` line, a bash `${NAME:-N}`, a PowerShell
`Get-Setting 'NAME' N`, a VBScript `Setting("NAME", "N")`), so a run by hand and a scheduled one grade alike until the JSON is changed.

**Ship `metric_definitions.json` with the code, never ahead of it.** `load_metric_definitions` refuses
the whole file when one variant's file is missing, so a node given this JSON before its code has every
metric stop, not only the new ones: a full `deploy`, not `deploy --type config` for this file.

### An idle session holding an application lock it owns (0.30.0)

`sp_getapplock @LockOwner = 'Session'` takes a lock with **no transaction open**. A query tool's
session took two such locks, went to sleep, and kept them for hours, and no lock metric went
CRITICAL: `LOCK_SLEEPING_OPEN_TRANSACTION` lists sessions with a transaction open; this metric's
CRITICAL needed an old transaction (the age was 0 however long the lock was held); and
`LOCK_BLOCKING_SESSIONS` needed a long wait, while a waiter on `sp_getapplock` gives up at its own
`@LockTimeout` and retries, so the wait never grows.

`sys.dm_tran_locks` keeps no grant time, so such a lock has no age of its own. What is measured is
how long the **session holding it** has been idle - a working session releases it, an idle one keeps
it until `sp_releaseapplock` or until somebody closes it. Both variants, in the scan that already
runs behind the size guard above (a second metric scanning the lock manager every cycle is the cost
that guard bounds):

| | |
| --- | --- |
| What the scan takes | besides the strong modes, a lock of `resource_type 'APPLICATION'` owned by `SESSION` **in any mode** - a shared one still stops an exclusive request for the same name - with its name (`resource_description`, trimmed) |
| `applock_idle_seconds` | seconds since `last_request_end_time`, **0 unless the session holds such a lock and is `sleeping`**; floored at 0 (that column can read ahead of `GETDATE()`) |
| WARNING | idle **5 minutes** holding one - `@applock_idle_warning_seconds = 300` |
| CRITICAL | idle **30 minutes** holding one - `@applock_idle_critical_seconds = 1800`; or **at once when somebody waits on it** and it has been idle **60 s** - `@applock_idle_abandoned_seconds = 60` |
| `lock_seconds` | the larger of the transaction's age and that idle time |
| The message | gains `session_applocks=`, `applock_idle_seconds=` and `applock_names=` (up to five: database, mode, name) |

On 2012 and later a session idle past the WARNING threshold has a row of its own and leaves the
`holders_summary` line - the two filters stay complements. On 2008 R2, where every holder is a row,
it changes the grade, and a session holding only a shared application lock is now listed too. This
is the one case the metric grades on a timer alone; the comment
above its `CASE` says why a lock taken to keep other workers out of a named piece of work is
different from the bare timer the transaction rule refuses.

The three are `DECLARE`s in the `sql_settings` shape, so a node can state other numbers - **but no
catalogue states them until a released version declares them**: the worker takes the master's data
files at any time, and a node whose SQL lacks a stated name fails the metric.
`tests/lib/test_an_idle_session_holding_an_application_lock_is_graded_by_its_idle_time.py` holds the
contract in both variants.

### A transaction log that cannot grow (0.30.0)

`LOG_FILE_SPACE` emits only `LOGGING` or `OK` for a log that can still grow, whatever its percent used.
That is deliberate: an autogrowing log extends onto the volume, and full disk capacity is
paged by `STORAGE_DISK_FREE_SPACE` rather than here.

A log that **cannot grow** — autogrowth disabled (`growth = 0`), or capped at a `max_size` where the next growth
step no longer fits — is the one case the disk metric cannot see. When it fills, it stops the database (error 9002)
while the underlying drive still has plenty of free room, so no disk alert ever fires.

Both variants (`007_sqlserver_log_space.sql` on 2012+ and `legacy_2008r2/007_sqlserver_log_space.sql` on 2008 R2)
evaluate log growth headroom across every log file of the database (`type = 1`). The 2012+ file runs inside
each database and reads its own `sys.database_files`; the 2008 R2 file reads `sys.master_files`, which shows a row
only to a login holding `VIEW ANY DEFINITION`, `CREATE DATABASE` or `ALTER ANY DATABASE` - so a log whose files it
cannot see is `log_can_grow=unknown` and graded as one that can grow, never paged for a permission it lacks:

| | |
| --- | --- |
| `log_can_grow` | `1` if **any** log file has `growth > 0` and either `max_size = -1` (or 268,435,456 8 KB pages, the 2 TB log limit) or `size + step <= max_size` (where `step = growth` pages for fixed growth, or `size * growth / 100` for percent growth); otherwise `0` |
| When `log_can_grow = 1` | retains today's grading exactly (`LOGGING` / `OK`) — it never alerts at `WARNING` or `CRITICAL` |
| When `log_can_grow = 0` | `CRITICAL` at or above `@log_cannot_grow_critical_pct` (default **95**), `WARNING` at or above `@log_cannot_grow_warning_pct` (default **85**), otherwise today's grading |
| Scope | user databases (`database_id > 4`) plus **`tempdb`** (`database_id = 2`) |
| The message | gains `log_can_grow=0\|1`, `log_max_size_mb=` (or `UNLIMITED`), `log_growth=` (e.g. `10%`, `512MB`, or `NONE`), and `log_reuse_wait=` from `sys.databases.log_reuse_wait_desc` |

The two thresholds are declared at the top of the outer batch in the `sql_settings` shape (`DECLARE @name int = <number>;`),
allowing configuration to override them without editing the shipped files.
`tests/lib/test_a_log_that_cannot_grow_is_graded.py` holds the contract across both variants.

### Oracle collectors and ADR incident grading (0.30.0)

Five authored Oracle collectors are wired for Oracle 11g and newer (`oracle_11g_plus`), with older versions
explicitly routed to `oracle_pre_11g_unsupported`. Oracle SQL lacks the T-SQL `DECLARE` rewrite mechanism
used by `apply_sql_settings`, so each collector encapsulates its numeric thresholds in a single named CTE
at the top (`WITH params AS (SELECT ... FROM dual)`), ensuring each threshold is declared exactly once.
All collectors query views accessible from a Pluggable Database (PDB) session in Oracle 12c through 26ai
without requiring CDB-level administrative privileges or host-level file access.

The grading rules enforce that only genuine DBA-actionable emergencies page:

- **Data Guard health (`011_oracle_dataguard_health.sql`)**: On a physical or active standby, lag is parsed
  from `v$dataguard_stats` interval strings. Apply lag is `CRITICAL` at or above `apply_lag_critical_seconds`
  (3600 s) and `WARNING` at `apply_lag_warning_seconds` (900 s); transport lag is `CRITICAL` at or above
  `transport_lag_critical_seconds` (1800 s) and `WARNING` at `transport_lag_warning_seconds` (300 s).
  On a primary database, remote archive destinations in `ERROR` (`v$archive_dest_status`) are `CRITICAL`.
  A standalone instance without Data Guard configured returns `NOT_CONFIGURED` at status `OK`.
- **RMAN backup job status (`016_oracle_backup_job_status.sql`)**: Reads `v$rman_backup_job_details` and
  `dba_scheduler_job_run_details` over the lookback window (`lookback_days = 1`). A `FAILED` backup job in
  the last 24 hours is `CRITICAL`; jobs ending in `COMPLETED WITH ERRORS` or `COMPLETED WITH WARNINGS` are
  `WARNING`. Instances without backup activity in the window return no rows (`empty_result_is_ok: true`).
  **Read from a PDB it sees no RMAN job at all**: RMAN's job history (`v$rman_backup_job_details`,
  `v$rman_status`) belongs to the CDB root - on the 26ai lab, connected to `FREEPDB1`, both read 0 rows while
  `v$backup_set` showed a backup set 40 minutes old. On a target connected to a PDB a failed RMAN job is
  caught by the backup's age - `BACKUP_LAST_RESULT` reads `v$backup_set`, which a PDB sees - and by the SLA's
  RPO policy, not here.
- **Alert log criticals (`017_oracle_alertlog_recent_critical.sql`)**: Queries the ADR view `v$diag_alert_ext`
  without host file access. Internal database crashes and severe corruption errors (`ORA-00600`, `ORA-07445`,
  `ORA-01578`, `ORA-01110`, `ORA-04031`, `ORA-00257`, `ORA-00353`, `ORA-00470`, `ORA-00471`, `ORA-27102`)
  are graded `CRITICAL`; any other unsuppressed `ORA-` message is `WARNING`. The query retains a bounded row
  cap (`max_rows = 50`) because unbounded XML table scans across a long-lived instance exceed query timeouts.
- **Redo log reuse wait (`018_oracle_redo_reuse_wait.sql`)**: Evaluates `v$log` to detect redo log starvation.
  When every online redo log group requires archiving (`archived = 'NO'`), the archiver is stuck, online redo
  cannot allocate new extents, and the instance halts; this condition is graded `CRITICAL`. If only some groups
  are unarchived, status remains `WARNING`. A remote destination in `ERROR` is `CRITICAL`.
- **Sleeping open transactions (`024_oracle_sleeping_open_transaction.sql`)**: Identifies `INACTIVE` sessions
  holding transactions in `v$transaction`. To prevent false alarms on application think-time between statements,
  `CRITICAL` severity strictly requires a waiter (`blocking_others > 0`) combined with idle duration past
  `idle_abandoned_seconds` (60 s). An idle transaction blocking nobody is graded `WARNING` only after
  `idle_critical_seconds` (1800 s).
- **ADR incidents (`ORACLE_ADR_INCIDENTS`, metric 98, `020_oracle_adr_incidents.sql`)**: ADR captures internal
  errors, corruptions, and process failures as diagnostic incidents. The collector emits one `CRITICAL` row per
  incident created in the last 24 hours (`v$diag_incident` joined to `v$diag_problem`), reporting incident ID
  and problem key. To satisfy the principle that a metric which cannot fail is not a check, it always returns an
  `adr_summary` row from `v$diag_info`; if active unresolved problems exist without recent 24-hour incidents,
  the summary reports `WARNING`, and `OK` otherwise.

Contract and grading are held offline by `tests/metrics/test_oracle_collectors_are_wired_and_graded.py`.
`LOG_REUSE_WAIT` reads unarchived groups only in `ARCHIVELOG` mode: a `NOARCHIVELOG` database never archives,
and its `ACTIVE` group after each log switch would otherwise read as a stuck archiver.
`ORACLE_ADR_INCIDENTS` is in `data/metric_definitions.json` as well as the catalogue, which the two files must
match: a node still running an image without `020_oracle_adr_incidents.sql` that is given this data file reads
an execution error for this one metric on each Oracle target until it runs the version that ships the file.

### Latency percentiles (0.30.0)

Query and wait latency metrics across SQL Server, Oracle, and PostgreSQL follow the same contract as
`PERFORMANCE_TOP_QUERIES`: status is always `LOGGING`, `report_policy` enforces `collect_only: true` and
`chart_summary_only: true`, and collectors record without ever grading. Any arithmetic across collections
(deltas, interval histograms, percentile derivations) lives in `dbabrain/lib` and executes during report
generation rather than inside the collection path.

- **SQL Server Query Store percentiles (`QUERY_LATENCY_PERCENTILES`, metric 99, `078_sqlserver_query_latency_percentiles.sql`)**:
  Reads completed Query Store runtime intervals (`sys.query_store_runtime_stats_interval`) that ended within
  `@lookback_minutes` (default 65 minutes, configurable through `apply_sql_settings`) across readable user
  databases (`d.database_id > 4`, `d.state = 0`, not a non-readable AG secondary). Because Query Store stores
  summary statistics per plan and interval (average, standard deviation, min, max) without preserving individual
  execution durations, percentiles (p50, p95, p99) are computed as the execution-weighted percentile of the plans'
  average durations; `max_ms` reports the true observed maximum. A true per-execution distribution requires an
  Extended Events session on each instance, which is DDL on production and is not made. Each interval is
  keyed as `<database> @ <interval_start as yyyy-MM-ddTHH:mmZ>` so downstream readers deduplicate intervals
  across collection cycles without gaps or double-counting.
- **Oracle wait latency histogram (`ORACLE_WAIT_LATENCY_HISTOGRAM`, metric 100, `072_oracle_wait_latency_histogram.sql`)**:
  Extracts wait latency distributions from `v$event_histogram` for a fixed watch list of five fundamental I/O
  and commit events (`db file sequential read`, `db file scattered read`, `direct path read`, `log file sync`,
  `log file parallel write`). To maintain consistent row structures across collections for differential rate
  calculations, every watched event is emitted even when an instance has accumulated zero waits for that event
  since startup. Messages carry `counters_since` (`v$instance.startup_time`) and bucket tallies rolled up via
  `LISTAGG` as `le_1ms:N|le_2ms:N|...`. Accessible from CDB root and PDB sessions alike.
- **PostgreSQL statement totals (`POSTGRES_STATEMENT_TOTALS`, metric 101, `070_postgresql_statement_totals.sql`)**:
  Collects workload attribution and cumulative execution statistics from `pg_stat_statements` on PostgreSQL 13+.
  Because `pg_stat_statements` requires `shared_preload_libraries` and an active extension, direct SELECT queries
  on an unconfigured cluster fail at parse time. Access is guarded through `pg_extension`, which also says which schema
  the extension was created in, and dynamic execution through `query_to_xml`, unpacked with `xmltable`. If the extension is missing, the collector
  emits a single `pg_stat_statements` row with value `NOT_INSTALLED` and status `LOGGING` explaining configuration
  steps ("not configured is a state, not a failure"). When present, it emits an `all_statements` cluster total
  plus the union of the top 25 statements by `total_exec_time` and top 25 by `calls`. Messages carry `counters_since`
  from `pg_stat_statements_info.stats_reset` (PostgreSQL 14+) falling back to `pg_postmaster_start_time()`, and a
  200-character SQL text snippet with every `=` spaced out (` = `) positioned strictly last.

## Supported Database Engines

**On PostgreSQL a bare name is the server's own.** A metric's connection has `pg_catalog` for its `search_path` and nothing
else, as every connection for SQL of the tool's own has (docs/13, *Whose names a statement is read by*). A function or operator that fits a call more closely is taken before the server's, and it runs as the login of the
metrics; `public` is where anybody may put one on PostgreSQL 14 and before. So a metric that reads something outside the
catalog - a table of an application, a view of an extension - names its schema: `public.orders`.

SQL collectors dispatch by the `db_type` in `db_instances.json`; each engine uses its own driver and per-engine SQL variant under `dbabrain/metrics/collectors/<engine>/`:

| `db_type` | Python driver | SQL variants |
|---|---|---|
| `sqlserver` | `pyodbc` (falls back to `pymssql`) | `dbabrain/metrics/collectors/sqlserver/` (+ `legacy_2008r2/`) |
| `oracle` | `oracledb` thin; `sql_access.method="api"`/`"subprocess"` routes through the legacy 8i tool, which is installed separately (see [`13_common.md`](./13_common.md) → `oracle_bridge`) | `dbabrain/metrics/collectors/oracle/` (+ `legacy_8i/`) |
| `mysql` | `pymysql` (falls back to `mysql-connector-python`) | `dbabrain/metrics/collectors/mysql/` |
| `postgresql` | `pg8000` (pure-Python) | `dbabrain/metrics/collectors/postgresql/` |

**The selection rule itself is shared, not private to this app.** The
db_type/platform/version filter lives in `dbabrain/lib/target_profile.py`
(`candidate_variants` / `select_variant` / `version_matches`) and `metrics/collector.py` calls it, so
`common.cli run-sql` reproduces a collector run on an 8i or 2008 R2 target by hand. Two rules worth keeping in
sight: an `unsupported` variant is skipped
rather than selected, and with no `major_version` stated the metric's own `path` wins, then the
**last** supported variant (the catalog is written oldest-first).

**A scan never guesses a version (2.2).** That "last supported variant" is a guess, and on a
PostgreSQL 18.6 target registered without `major_version` it handed POSTGRES_CHECKPOINT_PRESSURE the pre-17 query
(`column "checkpoints_timed" does not exist`), graded WARNING as if the server had the problem. A target that states
no version now skips each metric whose variants are bounded by version, the reason naming `major_version`
(`_metric_unsupported_reason`); a metric with one SQL for every version still runs. `instance-add` says so in its
`warnings` when the record is written. A test run already refused an unversioned target.

**A variant's version bounds are a promise the SQL has to keep.** `min_major_version` /
`max_major_version` pick the file; nothing validates that the file actually runs on the versions
it claims. A variant with `min_major_version: 10` whose SQL uses `CONCAT()` fails at compile time on 2008 R2
(*"'CONCAT' is not a recognized built-in function name (195)"*), and because a compile error fails
the **whole batch**, the metric returns nothing at all rather than partial data. When adding a
2008 R2 floor, write the `legacy_2008r2/` file and raise the modern variant's floor to 11; a
2012+ feature reachable from a `min_major_version: 10` variant is a metric that never runs.
The opposite drift is quieter: a field added to the modern file and not to its 2008 R2 twin.
`tests/metrics/test_every_sqlserver_session_collector_names_the_client_address.py` holds both folders to
`client_ip=` in every collector whose live SQL writes `host=`.
Verify with `run-sql` and `"autocommit": true` against a real instance of that version — see
[`13_common.md`](./13_common.md).

### Availability and capacity checks added in 0.30.0

Each threshold is a `DECLARE` (SQL Server)
or a `params` / `thresholds` CTE (Oracle, PostgreSQL) on its own, never a literal in a `CASE`.

| Metric | Engine | What is graded |
| --- | --- | --- |
| `DATABASE_STATUS` | SQL Server | **The system databases too** (`master`, `model`, `msdb`, `tempdb` were left out by `database_id > 4`): not `ONLINE` = CRITICAL. One more row, `sql_agent_service`, from `sys.dm_server_services`: not `Running` = CRITICAL (the setting `agent_not_automatic_is_down`, 1 unless a target's `metric_overrides` says 0: with 0 a stopped Agent whose start type is Manual or Disabled is OK); Express (no Agent) and builds before 2008 R2 SP1 (no DMV - read through dynamic SQL) are LOGGING. **On Linux** Agent is off until `mssql-conf` enables it and still reads `Stopped`; what the OS leaves out is not an outage, so a Linux instance (`@@VERSION`) whose Agent is not running is OK, `Not enabled` - unless an enabled job with an enabled schedule waits for it, which never runs and stays CRITICAL. A login that cannot read msdb leaves it OK with `scheduled_jobs=unreadable`. **An AUTO_CLOSE database caught while it opens** (`RECOVERING`, `is_auto_close_on` 1) is read again after 10 seconds and is what it is then: it is shut after its last connection and recovered at the next, and a collection that fell into that second called it down - 37 times in six days on one test database. One that still recovers is CRITICAL like any other database that is not open; `LOG_REUSE_WAIT` calls the moment LOGGING and leaves the state to this metric That row carries the unit `service` (2.11): it is in no count and no list of databases. |
| `SQL_AGENT_JOB_INVENTORY` | all | No job at all is OK (`empty_result_is_ok`), not NO_DATA: no Agent on Linux or Express, and many Oracle schemas schedule nothing |
| `INSTANCE_CONNECTIONS` | SQL Server | A second row, `connection_limit_ratio`: user sessions against `user connections` - >= 90 % CRITICAL, >= 80 % WARNING; `0` (the engine's own 32,767) is no ceiling and LOGGING. Graded on that row alone; the `server` row grades blocking as before |
| `LOG_RECENT_CRITICAL` | SQL Server | Severities **19 and 20** join the critical class (21 - 25, 823 / 824 / 825, corruption, stack dumps, out of memory), declared once in `@critical_types`. **CRITICAL only within `@critical_recent_minutes` (120)** of the error - the metric runs hourly and read 24 h, so one error paged all day; older but inside the 24 h it is WARNING, still in the report. `critical_errors_recent=` and `recent_window_minutes=` follow `critical_errors_24h=` in the message. Two types sit outside the critical class, ahead of the severity tests, and are WARNING within the day (0.36.0). `ERROR_18056_SESSION_RESET` is a pooled session the engine could not reset, severity 20 but no server fault. `RECOVERY_SET_SIMPLE` is message 5084, a database set to SIMPLE recovery: its LOG backups leave the backup policy without a word and point-in-time restore is gone |
| `PERFORMANCE_WAIT_STATS` | SQL Server | **Worker starvation on its own row, `threadpool`, at any rank** - it was CRITICAL only as the top wait. THREADPOOL waiters and the schedulers' work queue are read at both ends of the 5 s sample: a THREADPOOL wait counted between the reads WARNING; a waiter or a queue at one read alone, with nothing counted, is in the message and OK (2.11: 114 of one instance's 118 warnings of a week were that, with 75 of 960 workers in use); waiters or a queue at both reads, or THREADPOOL time >= `@threadpool_sustained_pct` (100) % of the sample, CRITICAL. Always emitted, so it clears. The top-wait row no longer grades THREADPOOL (`graded_on=threadpool`): one condition, one alert |
| `MEMORY_GRANTS_PENDING` (102) | SQL Server | Queries waiting for workspace memory, read twice 5 s apart inside one run (`WAITFOR`), because a collector remembers nothing between runs: > 0 in both samples WARNING, > 5 in both CRITICAL; over 5 in the second alone is OK and says `sample_level=CRITICAL`, which the pages tell as a peak (2.11; it was CRITICAL); `RESOURCE_SEMAPHORE` waiters now in the message |
| `PERFORMANCE_IO_LATENCY_INTERVAL` (104) | SQL Server | **I/O latency now**, not since the engine started: the file stats read twice 10 s apart inside one run (014's pattern), per database and file type, at least 20 operations to be graded. A log is graded on its writes - every commit waits for them - >= 50 ms CRITICAL, >= 20 ms WARNING; a data file on its reads - a buffer-pool miss waits for each - >= 200 / 50 ms. Data-file writes are in the message and not graded: the checkpoint issues them in bursts nobody waits for, and their stall measures the queue. `PERFORMANCE_IO_LATENCY` keeps its cumulative per-file rows, which the reports difference. Ten seconds are a moment: the row is CRITICAL only when the newest `SUSTAIN_SAMPLES` (2) samples of the file were, and a burst is `BURST_AT_MOST` (WARNING), by `graders/sustained_latency.py` (*Graders*) |
| `POSTGRES_XID_WRAPAROUND` | PostgreSQL | Two rows per database, `<db> :: xid` and `<db> :: multixact` (`mxid_age(datminmxid)` against `autovacuum_multixact_freeze_max_age`); re-graded in 2.1.0 - past 110 % of the freeze max age WARNING, 1 billion or the failsafe age CRITICAL (*Against the standard set*, below) |
| `POSTGRES_REPLICATION` | PostgreSQL | The primary's view of each standby (`pg_stat_replication`): replay lag in bytes >= 1 GB CRITICAL, >= 100 MB WARNING; `sent_lsn` in the message. Since 2.1.0 the standby grades its lag by the same numbers, reads its WAL receiver, and both sides grade seconds too (*Against the standard set*, below). A primary with fewer connected standbys than `expected_replica_count` (`sql_settings`; a target's own in `metric_overrides`) is CRITICAL, with none expected and none connected OK |
| `POSTGRES_CHECKPOINT_PRESSURE` (103) | PostgreSQL | **Recorded, not graded.** The requested share of checkpoints, from `pg_stat_checkpointer` (17+) or `pg_stat_bgwriter` (10 - 16), two variants by version. The counters run since `stats_reset` (`counters_since`), and a share since a reset weeks ago says nothing about now; the approved rule (>= 40 % WARNING, >= 70 % CRITICAL) applies to an interval - two collections subtracted - which `POSTGRES_CHECKPOINT_INTERVAL` (350, *Store reads*) grades since 2.1.0. `collect_only` |
| `PROCESS_LIMIT` | Oracle 9i+ | `v$resource_limit` for `processes` and `sessions`: >= 90 % CRITICAL, >= 80 % WARNING, `UNLIMITED` not graded. **Inside a PDB that view answers no rows**: the limits are read from `v$parameter` and `v$process` / `v$session` are counted (no high-water mark), and `source=` says which |
| `REDO_LOG_SWITCHES` (120) | Oracle, 8i to 26ai | **How often the redo logs switch** (2.1.0) - Oracle sizes them to fill in 15 to 20 minutes; smaller, each switch checkpoints and sessions wait on `checkpoint not complete` / `log file switch`, every commit stalling, while `LOG_REUSE_WAIT` reads green. One row a redo thread (`v$thread`, one a RAC instance), `thread_<n>`: switches in the last hour from `v$log_history`, >= 12 CRITICAL (every 5 minutes), >= 6 WARNING (every 10); none in the hour is OK. The busiest clock hour of the last 24 (`peak_hour_24h`), the groups and their size (`v$log`) and the minutes between switches in the message - the busy hour not graded, or one nightly load would hold it WARNING all day. Hourly; the 8i file has the same rows without `WITH` |
| `TRANSACTION_PREPARED_IN_DOUBT` (121) | PostgreSQL, Oracle 8i to 26ai | **A two-phase transaction left between its phases** (2.1.0): it has no session, so `POSTGRES_LONG_TRANSACTIONS` and the blocking metrics never see it, while it holds its locks (Oracle `ORA-01591`) and on PostgreSQL the xmin horizon - vacuum removes nothing newer. One row each, by its age: PostgreSQL `pg_prepared_xacts` since `PREPARE` (`prepared :: <db> :: <gid>`, the xid age in the message), Oracle `dba_2pc_pending` since `fail_time` (`in_doubt :: <local_tran_id>`); >= 1 hour CRITICAL, >= 5 minutes WARNING; Oracle's `forced commit` / `forced rollback` hold nothing - OK, named to purge. One summary row always (`max_prepared_transactions = 0` named: none can exist). Every 15 minutes; one Oracle file for every version (`DECODE`, no `WITH`). SQL Server and MySQL have no variant: not applicable |
| `DATABASE_SAFETY_SETTINGS` (124) | SQL Server, PostgreSQL, Oracle 8i to 26ai | **The settings that trade the detection of a damaged page, or a committed transaction, for speed** (2.1.0) - DATABASE_STATUS printed `page_verify` and `auto_shrink` at OK and compared them with nothing. SQL Server, per database (sp_Blitz's checks): `page_verify` NONE CRITICAL (a damaged page is read back as data, 824 never fires), TORN_PAGE_DETECTION, AUTO_CLOSE, AUTO_SHRINK, TRUSTWORTHY (msdb aside; the owner named, `(sysadmin)` when it is one) WARNING; one summary row `databases` always, snapshots left out; one file from 2005 on. PostgreSQL (`pg_settings`): `fsync` / `full_page_writes` off or `zero_damaged_pages` on CRITICAL, `ignore_checksum_failure` on WARNING, `synchronous_commit` off - the server's, or a database's / role's in `pg_db_role_setting` - WARNING, `data_checksums` reported (DATABASE_SUSPECT_PAGES grades it). Oracle (`v$parameter`, `DECODE` for 8i): `db_block_checksum` FALSE / OFF WARNING (8i's default, graded all the same: changed online), `commit_wait` / `commit_write` NOWAIT WARNING, `db_block_checking` reported. Every 6 hours. First runs: five production databases on TORN_PAGE_DETECTION, one with AUTO_CLOSE on, both 8i databases without block checksums |
| `CONTROL_REDO_MULTIPLEXING` (126) | Oracle, 8i to 26ai | **The control file and each online redo group kept twice, in two places** (2.1.0) - Oracle's Administrator's Guide and MAA since 7: lose the only control file and the instance stops; lose the only member of the current redo group and its transactions are gone. `controlfiles` (`v$controlfile`): fewer than 2, or all in one location, WARNING. `redo_members` (`v$logfile` of the online groups in `v$log`, standby logs left out): groups with a single member not on ASM, or multiplexed in one directory, WARNING - a single member on ASM is mirrored by its disk group (external redundancy is the operator's to know). A location is a file's directory (`/` or `\`) or an ASM name's disk group; two directories on one disk read as two. Every 6 hours; one `DECODE` file. First runs: both production 8i databases keep three control files in one directory and every redo group once |
| `POSTGRES_AUTOVACUUM_DISABLED` (127) | PostgreSQL 9.4+, per database | **Autovacuum turned off** (2.1.0) - for the cluster, for the statistics it reads, or table by table: nothing removes dead rows or refreshes the statistics, and only the forced anti-wraparound vacuum still runs - late, all at once. `POSTGRES_VACUUM_HEALTH` reads the dead rows that result; nothing read the switch. `<db> :: autovacuum` a row a database, always: WARNING when `autovacuum` or `track_counts` is off or a table here has `autovacuum_enabled` off (its own or its TOAST table's, read with `pg_options_to_table` in any spelling), their count and oldest xid age in the message. `<db> :: <table>` a WARNING row each, dead rows the value, xid age and last vacuum in the message, the 50 oldest. Every 6 hours. Checked on the lab inside a transaction rolled back: both kinds named |
| `SQL_MEMORY_CONFIG` (128) | SQL Server, every version | **Max server memory against the RAM** (2.1.0) - the first line of every SQL Server checklist: at its default 2147483647 MB, or close to the RAM, the buffer pool grows until the OS pages and everything else on the host starves; the inventory report printed "uncapped" and nothing graded it. `max_server_memory`: WARNING when the RAM left to the OS (`sys.dm_os_sys_memory` less the setting) is under the larger of 2 GB and 10 % of the RAM (DECLAREs); uncapped reads as none left; the RAM, what is left and the memory state in the message. `memory_model` (locked pages, 2016 SP1+) and `instant_file_init` (2012 SP4 / 2016 SP1+; the engine's service is `MSSQLSERVER` on Linux) reported, not graded, read through dynamic SQL so one file runs everywhere. One instance's view: two instances on one host each read the whole RAM. Every 6 hours. First runs: three production instances uncapped, a dev instance capped past its RAM |
| `UNDO_HEALTH` (129) | Oracle 10g and later | **Undo that failed a query or a write, or is about to** (2.1.0) - `v$undostat`, a row a 10 minutes, over the last 24 hours (params): `snapshot_too_old` ORA-01555s WARNING on any (a query failed), `undo_space_errors` ORA-30036s CRITICAL on any (writes failing), `undo_retention` the intervals whose longest query outran `tuned_undoretention` WARNING (an ORA-01555 waiting to happen); undo settings, the retention range and the longest query in each message. Manual undo (rollback segments) one OK row saying so; 8i has no variant. Hourly. Checked on the 23ai lab with `v$undostat` replaced by made-up intervals (read only) |
| `SQL_AGENT_JOB_OWNER` (130) | SQL Server, one file 2008 R2 onward | **An enabled Agent job whose owner cannot run it** (2.1.0) - Agent runs a job as its owner; a dropped login (the SID matches no principal), a disabled one (sa excepted: disabling sa is the usual hardening and Agent runs its jobs all the same) or one denied CONNECT SQL fails the job at its next run. One `job_owner\<job>` WARNING row each, the last outcome from `sysjobhistory` (a monitoring login is often refused `sysjobservers`); disabled jobs left out. Summary `job_owners` always, with the jobs owned by a person's Windows login counted, not graded. Without VIEW ANY DEFINITION (or sysadmin) other logins are invisible and would read as dropped: the summary says `owners=skipped` instead. Every 6 hours |
| `LOG_FILE_SPACE` | Oracle | Configured archive destinations (`v$archive_dest`): not `VALID` = CRITICAL with the error; `INACTIVE` / `DEFERRED` are not failures. 10g+ inside `007` beside the FRA; 9i in `110` |
| `DATABASE_STATUS` | Oracle 12c+ | A PDB not open `READ WRITE` (but `PDB$SEED`) = CRITICAL on a primary; on a standby `MOUNTED` / `READ ONLY` is normal. `session_container=` names the container the session is in. 9i - 11g have their own variant, with no `v$pdbs` |
| `STORAGE_TEMP_SPACE` | Oracle 9i+ | Temp space **in use now**, from `v$tempseg_usage`, against the temp files' size to `maxbytes`: >= 95 % CRITICAL, >= 85 % WARNING. It read `v$temp_space_header`, whose "used" is extents allocated and never handed back - near 100 % for good |
| `STORAGE_TEMP_SPACE` | PostgreSQL 12+ | **Temp files in use now**: PostgreSQL has no temp area to be full - a spill goes to `pgsql_tmp` on the data filesystem - so the same 95 / 85 % are read against what it does enforce, `temp_file_limit`, **per process**: the backend with the most temp files (`pg_ls_tmpdir` per tablespace, its pid from the file name `pgsql_tmp<pid>.<n>`). With no limit (-1, the default) one OK row with the total, the backend count and the largest backend. A parallel query's shared file sets are directories `pg_ls_tmpdir` does not list - undercounted. The cumulative side (temp files and bytes per hour) is the Workload table's. Before 12, unsupported. Needs `pg_monitor` |
| `STORAGE_DATA_FILE_SPACE` | Oracle 9i+ | **The tablespace is graded, not the file**: Oracle puts an extent in any file of a tablespace with room, so one full file beside two that can grow is no incident. One graded row per tablespace (`scope=tablespace, name=`, 95 / 85 % of the capacity to `maxbytes`), and the per-file rows as before, LOGGING - the server page lists each tablespace's datafiles from them and the fleet page sums their `current_mb` into the database's size, so the tablespace row carries neither `tablespace=` nor `current_mb` |
| `DATABASE_USER_PERMISSIONS` | Oracle 12c+ | Oracle's own accounts are left out by `dba_users.oracle_maintained`, not by a list of names: the list missed every account added since (`GGSHAREDCAP`, `SYSBACKUP` read WARNING on 26ai). 9i - 11g have no such column and keep the list (`061_..._11g.sql`) |
| `DATABASE_SUSPECT_PAGES` | PostgreSQL 12+, Oracle 10g+ | **Corruption on every engine**, not SQL Server's only. PostgreSQL: `pg_stat_database.checksum_failures` per database (the shared catalogs named) - the counter only grows, so graded by `checksum_last_failure`: within 30 days (SQL Server's own window) CRITICAL, older LOGGING; a cluster without data checksums is one LOGGING row. Oracle: `v$database_block_corruption` - what RMAN found and has not seen repaired - per file and type: NOLOGGING WARNING (unrecoverable from an older backup, not damaged), every other type CRITICAL. No row when nothing is corrupt |
| `LOCK_TRANSACTION_HOLDERS` | PostgreSQL 10+, Oracle 10g+ | **The session holding the locks**, SQL Server's contract ported: a row only for a finding - a transaction open 5 min, or blocking anyone, or a session-scope lock (`pg_advisory_lock`; Oracle `DBMS_LOCK`, type `UL`) held by an idle session 5 min; CRITICAL when old (15 min) **and** somebody waits, or that lock idle 60 s while blocking, or 30 min idle; everything else one LOGGING `holders_summary`. No scan guard on PostgreSQL: its lock table is sized at start and row locks never enter `pg_locks`. Oracle reads `v$` (this instance on RAC). The SQL Server lock-scan limits are `sql_settings` of the SQL Server variants only |
| `LOCK_SLEEPING_OPEN_TRANSACTION` | PostgreSQL | **Not ported, on purpose**: `POSTGRES_LONG_TRANSACTIONS` (53) already grades every client transaction open 5 / 30 min, `idle in transaction` named by its state; a variant here would page twice for one session |
| `JOB_FAILED` | Oracle 8i+ | **DBMS_JOB too** (2.1.0): `dba_jobs` with `failures` > 0 WARNING, broken with none LOGGING (switched off by hand), item `dbms_job:<job>` - a leg of the 10g file, and the whole of `legacy_8i/010_oracle_dbms_job_failed.sql` on 8i / 9i, which had no variant. **Failed scheduler jobs**: `dba_scheduler_job_run_details` over 24 h, graded by SQL Server's own rule - a fail rate of 70 % CRITICAL, 50 % WARNING, any failure LOGGING - with the last ORA- error; STOPPED runs counted, not graded; the owners Oracle maintains left out as `SQL_AGENT_JOB_INVENTORY` leaves them out. Before it, the inventory listed a job failing every run at OK. A job the DBA has since disabled is left out, as SQL Server leaves out a disabled Agent job; a one-off `auto_drop` job that failed is not (review) |
| `SQL_AGENT_JOB_RUNTIME` | Oracle 10g+ | **Scheduler jobs running now and the next run**: `dba_scheduler_running_jobs` and `dba_scheduler_jobs`, in SQL Server's words and graded as SQL Server grades it - not at all - except a job past the `max_run_duration` it declares itself (when Oracle raises `JOB_OVER_MAX_DUR`): WARNING. No threshold of ours; a long statement inside a job is `QUERY_LONG_RUNNING`'s. The owners Oracle maintains left out |
| `LOCK_DEADLOCK_RECENT` | Oracle 11g+ | **Deadlocks**: ORA-00060 lines in the alert log over 24 h through `v$diag_alert_ext`, at any message level (ORA-00060 is level 16, which `LOG_RECENT_CRITICAL` never reads), by SQL Server's rule - the day's count the value, the status judged on the deadlocks new in the variant's own hour: any WARNING, CRITICAL when the day holds 5 (2.1.0, see *A deadlock is bad once* below). **The variant runs hourly** (`repeat_interval` 3600 on the variant, the scheduler reads it for the target it runs on): the view scans the whole XML alert log, and the metric's 150 s is SQL Server's read of system_health (its `event_file` target, the `ring_buffer` only where the session has no file - the ring buffer alone had dropped a busy server's deadlocks: 0 at every collection of three days against 39 in the files' last 24 h; the read took 1.75 s there). PostgreSQL's deadlocks are in `POSTGRES_SERVER_LOG` below |
| `AVAILABILITY_DATABASE_HEALTH` | SQL Server, 2008 R2 too | **Database mirroring and log shipping** beside Availability Groups - an AG-only metric was blind to them, and on 2008 R2 the metric did not run at all. Mirroring: SYNCHRONIZED OK, SYNCHRONIZING WARNING - but OK on an asynchronous mirror (safety OFF), which never leaves it - SUSPENDED / DISCONNECTED / PENDING_FAILOVER / UNSYNCHRONIZED CRITICAL. Log shipping from msdb's monitor tables, against **the thresholds log shipping is configured with** (`backup_threshold`, `restore_threshold`): past it, or never run, CRITICAL. msdb unreadable: one LOGGING `log_shipping` row, the AG and mirror rows kept. Nothing configured: one OK `availability` row |
| `SERVER_DIAGNOSTICS` (105) | SQL Server | SQL Server's own incidents, the nearest it has to Oracle's ADR. A memory dump (`sys.dm_server_memory_dumps`) within 120 minutes CRITICAL, within 7 days WARNING, older not listed. `sp_server_diagnostics` with `@repeat_interval = 0` (2012+): one row per component - error CRITICAL, warning WARNING, unknown LOGGING - with the attributes that explain it (access violations, non-yielding tasks, out-of-memory, pending tasks, long I/Os). The 2008 R2 file reads the dumps only, guarded before SP1 |
| `AVAILABILITY_DATABASE_HEALTH` | SQL Server 2012+ | **Availability Group queues**: a HEALTHY replica whose log send queue plus redo queue reaches 100 MB is WARNING - Redgate SQL Monitor's default "replication falling behind" (one reading here; the metric's interval repeats it, where Redgate holds it 120 s). The message carries the queues, the rates, `est_redo_seconds` (redo queue / redo rate: what a failover to it waits for) and `est_data_loss_seconds` (the primary's last commit time against the secondary's - Microsoft's estimate). The item names the replica, `<database> :: <replica>`: on a primary every replica of a database shared one item |
| `PERFORMANCE_WAIT_STATS` | SQL Server | **tempdb allocation contention**: a `tempdb_allocation` row, always emitted - tasks waiting on a tempdb PFS / GAM / SGAM page (page 1 or every 8088th; 2 or every 511232nd; 3 or the next) at both ends of the 5 s sample, or a waiter while `PAGELATCH_UP` / `EX` are at least 5 % of the sample's wait time (Netdata's guide), is WARNING - never CRITICAL: the remedy is more equally sized tempdb files, and the message counts them beside the CPUs |
| `POSTGRES_SERVER_LOG` (106) | PostgreSQL in a container | **The server log**, through the docker collector: a day of `docker logs`, streamed through one `grep` of the patterns that matter. PANIC, corrupt pages, disk full, out of memory, a backend killed by a signal: CRITICAL within 120 minutes (`PG_LOG_CRITICAL_RECENT_MINUTES`), WARNING after. Other FATALs and connection exhaustion WARNING; failed logins and routine FATALs counted. **PostgreSQL's own checkpoint alarm** - "checkpoints are occurring too frequently", logged when they come within `checkpoint_warning` (30 s by default) - is WARNING. **Deadlocks** ("ERROR:  deadlock detected") by `LOCK_DEADLOCK_RECENT`'s rule over the window: any WARNING, `PG_LOG_DEADLOCK_CRITICAL` (5) CRITICAL however old - the day is the rule, as on SQL Server. One graded summary row, LOGGING detail rows per class. **A host install** (`host_fallback`): no container, an SSH `cmd_access` - the same script reads the log files on the host, `PG_LOG_FILE` (a file or a glob) or `PG_LOG_DIRECTORY` from the target's `collector_env`, else the packagings' places (`/var/log/postgresql`, the RPMs' and the source build's `data/log`); files changed inside the window only, each line cut by its own `log_line_prefix` time and zone; through `sudo -n` where only `postgres` may read (WARNING, naming the file, where that is not allowed); **two clusters found on one host are named and not read** until one of the two settings says which. A line whose time cannot be read grades WARNING, never pages. Not read: a container logging to a file (`logging_collector = on`), and a server logging to syslog or journald |
| `SECURITY_LOGIN_HEALTH` | SQL Server | A **SYSADMIN** signal: an enabled login in the sysadmin role other than the login the check runs as (dbabrain's own - the operator's one sysadmin) and SQL Server's own (`sa` by id, `NT SERVICE\*`, `NT AUTHORITY\SYSTEM`, `##...##`) - sp_Blitz's exclusions; on Linux also the Windows principals setup adds, which log nobody in. Runs only when the login is sysadmin (it alone sees the whole role); otherwise the summary says `sysadmin=skipped`. Each member a LOGGING row, the summary WARNING, as the other signals. **Since 2.9 the summary is WARNING for a login being tried alone**: old passwords, long sessions, dormant logins and named sysadmins are true for months, and held every instance at WARNING every night. They are counted and named at `LOGGING`, and a signal whose source was not read says `not read` |
| `SECURITY_LOGIN_HEALTH` | Oracle, 8i to 26ai | **The accounts about to stop logging in** (2.1.0; the variant was "not authored yet"): since 11g the DEFAULT profile expires a password after 180 days, and an application account fails one morning with ORA-28001 after grace days whose ORA-28002 no application reads. From `dba_users`, WARNING-only as on SQL Server: `password_expiring\<user>` (OPEN, expiring within 14 days, the days left), `password_grace\<user>` (EXPIRED(GRACE)), `password_expired\<user>` (EXPIRED, not locked), `locked_by_failed_logins\<user>` (LOCKED(TIMED)); an account locked on purpose (LOCKED, EXPIRED & LOCKED - Oracle's own and the sample schemas) is left out by its status, no name list; no expiry date never expires. One summary row always. One `DECODE` file; failed logins over time need the audit trail and are not read |
| `ORACLE_ADR_INCIDENTS` | Oracle 11g+ | Health Monitor too: an open `CRITICAL` finding in `v$hm_finding` is a WARNING row `hm_finding=<id>`; `hm_open_critical=` in the summary |
| `SHARED_POOL_FREE`, `LIBRARY_CACHE`, `BUFFER_CACHE_HIT` | Oracle 10g+ | From 10g each reads `v$sysmetric`'s 60-second interval - current, where the 8i files divide counters since startup - graded **at most WARNING** (a ratio is a symptom, never a page): hit ratios below 95 % (`warning_below_pct`) WARNING, below 98 % (`logging_below_pct`) LOGGING; shared pool free below 5 % WARNING, 10 % LOGGING. The 8i files the same way: buffer cache below 90 % WARNING, shared pool free below 10 MB WARNING, 25 MB LOGGING. `v$sysmetric` is an in-memory view, not one Oracle's licensing guide puts in the Diagnostics Pack. Inside a PDB it answers nothing: shared pool and library cache are the instance's, one LOGGING row says to read them from the root; from 18c the buffer cache ratio is the PDB's own (`v$con_sysmetric`, group 18). **A minute with under 100 logical reads a second is not graded for the buffer cache** (OK, the message says so, the value kept): a PDB that read nothing answers 0. `ORACLE_TABLESPACE_CAPACITY_24H` reads `STORAGE_DATA_FILE_SPACE` beside 8i's `TABLESPACE_FREE_SPACE` |


### `DATABASE_KEY_EXHAUSTION`: a key close to the end of its range (2.1.0)

Every engine's list of DBA checks has it; dbabrain had it on none. An int `IDENTITY` at 2,147,483,647
(SQL Server error 8115), a `NOCYCLE` sequence at `MAXVALUE` (Oracle ORA-08004), a PostgreSQL sequence
at its end each fail every INSERT into their table at once, with the disk half empty and every
other metric green. Metric 119, category `capacity`, nightly (01:00-06:00, every 20 h), catalog reads
only.

| Engine | What is read | Range |
| --- | --- | --- |
| SQL Server (all) | `sys.identity_columns` in each ONLINE user database the login can open, from `master`; `sys.sequences` from 2012 (its half not even compiled on 2008 R2) | the column type's: tinyint, smallint, int, bigint, decimal / numeric(p, 0) as p nines |
| PostgreSQL 10+ (per database) | `pg_sequences` | the lower of the sequence's `MAXVALUE` and the range of the int2 / int4 column it feeds (serial `OWNED BY`, or identity): a database made before PostgreSQL 10 and carried up has bigint sequences on int4 columns, which fail at 2^31 while the sequence reads 0.00002 % |
| Oracle 9i+ | `DBA_SEQUENCES` (an identity column, 12c, is an `ISEQ$$_` sequence), Oracle-maintained owners left out; `LAST_NUMBER` runs up to the cache ahead | `MAXVALUE` (towards `MINVALUE` descending) |

`used_percent` is the share of the range from the start (seed) used. A cycling key - it wraps - is
left out; a key never used reads 0. **One summary row a database**, `<db> :: keys`, valued at its
highest key: WARNING at 80 %, CRITICAL at 95 % (`@warning_percent` / `@critical_percent`, a `params`
CTE on PostgreSQL and Oracle); its message counts the keys and those at 80 % and names the highest
with its value and limit. One LOGGING row per key from 50 % (`detail_percent`), to watch it climb,
as `DATABASE_CONSTRAINT_HEALTH` splits them. A SQL Server database the login cannot read is one
ERROR row. An 8i is not applicable (no variant before 9i).

Two ends nearer than the type's own, on SQL Server (2.10.0): a bigint sequence whose default feeds an int column is held to the column, which the row names;
an identity reseeded below zero is counted from the type's minimum back to 0, where its first rows are. One reseeded to 0 is an emptied table's, at 0 %.


### A login that sees its own sessions alone (2.10.0)

Without `VIEW SERVER STATE` (SQL Server) or `pg_read_all_stats` (PostgreSQL) every view of sessions answers, without an error, this login's own - and a
busy server read as an idle one in a dozen metrics. `INSTANCE_CONNECTIONS` says it once, for all of them: the row `sees_other_sessions`, WARNING, with the
right to grant, and `collect --test-run` ends with it. There is no such row where the right is there. On MySQL the row `max_connections` says it.

### SQL Server against published practice (2.1.0)

Every number below is a `DECLARE` the metric states as `sql_settings` (all three copies of
`metric_definitions.json`). Everything is read from the instance in one collection - its ring buffers,
DMVs and msdb history - never from dbabrain's stored samples: grading against earlier collections waits
for a mechanism designed for it. Held by
`tests/metrics/test_sql_server_is_graded_as_published_practice_grades_it.py`.

New metrics (ids 200 - 206, no new app or command - each batches into an existing category):

| Metric | File | What is graded |
| --- | --- | --- |
| `PERFORMANCE_WORKER_THREADS` (200, performance, 5 min) | `117`, every version | Workers in use against `max_workers_count`, read twice 5 s apart and graded on the lower: >= 60 % WARNING (Azure's alert), >= 90 % CRITICAL. `runnable_queue` recorded, not graded (no source gives a number) |
| `SQL_SCHEDULERS_OFFLINE` (201, configuration, 6 h) | `118`, every version | `VISIBLE OFFLINE` schedulers, memory nodes offline (DAC node left out): any WARNING - usually an edition's core limit on a VM (sp_Blitz 101 / 110) |
| `MEMORY_PRESSURE_HISTORY` (202, performance, 15 min) | `119`, every version | Low-memory notifications in `RING_BUFFER_RESOURCE_MONITOR` over 4 h, by who raised them: the OS WARNING; the engine alone WARNING only at `engine_at_target_pct` (95) of Target Server Memory, below it LOGGING - caches trimmed with memory still to grow into, not a shortage (2.2); the message says `graded_on` and how far back the ring buffer reaches. A record has a third indicator, a resource pool's (`raised_by_pool`): events of a pool alone read *raised by the engine* with both counts 0. They are named now and graded as they were - no Microsoft source says whether they mean the instance is short. An indicator counts where it has a LOW bit (2, 4); 1 says memory is high. Total below 80 % of Target Server Memory after 24 h up: LOGGING |
| `STORAGE_VERSION_STORE` (203, capacity, 15 min) | `120`, every version | The oldest snapshot transaction, named with its session and client address: 1 h WARNING, 4 h CRITICAL. tempdb's version store and, on 2019+, each ADR database's persistent version store recorded (dynamic SQL where the view exists) |
| `OS_DISK_DAYS_TO_FULL` (394, os, store, 6 h) | `store/os_disk_days_to_full.py`, every host (2.11) | In how many days each volume is full, by its free space of the last 15 days, whatever fills it: the newest read a day of `OS_DISK_USAGE`, or of `STORAGE_DISK_FREE_SPACE` where the host is not read; the median of every pair of days, without the pairs that span a cleanup (`lib/capacity_forecast.py`). WARNING under `warning_days_to_full` of `capacity_policy.json` (30), CRITICAL under `critical_days_to_full` (7), a volume its own; under 7 days of history no forecast, and it says so. The server page draws these rows |
| `STORAGE_DAYS_TO_FULL` (204, capacity, 6 h) | `121`, 2012+ (2008 R2 unsupported: no volume per file) | What the databases alone would take of a disk, and not when it is full (`OS_DISK_DAYS_TO_FULL` is). Per volume holding data files: free MB over the MB a day its databases grew, from their FULL backups' `backup_size` in msdb over 30 days (>= 7 between two; the database there now, by `database_guid`): < 14 days WARNING (Redgate), < 7 CRITICAL. A database without a rate is named. Free space inside the files is not counted, so it errs early. A volume SQL Server cannot name (Linux) is named by the folder of its files; until then the metric answered nothing there |
| `BACKUP_INTEGRITY` (205, backup, 1 h) | `122`, every version | Over 30 days: a backup msdb marks `is_damaged` CRITICAL; the newest FULL without page checksums LOGGING (sp_Blitz names it at priority 200); a certificate protecting a TDE key or a backup whose private key was never backed up WARNING (2012+, columns looked for first). A `summary` row always |
| `SQL_BUILD_SUPPORT` (206, configuration, daily) | `123`, every version | Two rows: `build`, and from SQL Server 2019 `container`, the engine's own word on whether it runs in one (`NONE`, `LINUX CONTAINER`; 2.10). `build`: Past Microsoft's end of extended support (dates as `end_of_support_<major>` yyyymmdd; `0` is not stated) or below the oldest supported service pack (2012 SP4, 2014 SP3, 2016 SP3) WARNING; within 180 days LOGGING From SQL Server 2017 an instance at RTM without any update is LOGGING, *finding=never updated* (2.11). |

Existing metrics changed (old -> new, and the source):

| Metric | Change |
| --- | --- |
| `SYSTEM_CPU_MEMORY` CPU | The newest ring-buffer minute -> the **average of the last 10** (Azure: average over 10 min; Redgate: 600 s); newest, min and max in the message. Both variants, Linux's SQL share too |
| `SYSTEM_CPU_MEMORY` `sql_memory` | >= 75 % of RAM WARNING -> **LOGGING** - Microsoft's own max server memory starting point is about 75 %; pressure pages (the flags, `MEMORY_GRANTS_PENDING`, `MEMORY_PRESSURE_HISTORY`) |
| `BACKUP_AGE` | A snapshot of the VM (`is_snapshot`), which SQL Server records as a FULL of every database, is no backup (2.10.0; `BACKUP_LAST_RESULT` the same). A user database with no backup at all is CRITICAL (2.10.0; WARNING before, milder than one two days old). `master`, `model`, `msdb` aged too (tempdb never): none in 168 h (sp_Blitz's 7 days) or none at all WARNING, never CRITICAL; `include_system_databases: 0` leaves them out. `BACKUP_LAST_RESULT` - what the SLA's `backup_rpo` reads - still leaves them out, so nothing else judged them. The pages' backup policy takes this grade for the databases its `system_databases` names, WARNING at most (docs/06) |
| `STORAGE_DATA_FILE_SPACE` | Growth off or at `max_size` CRITICAL at any fullness -> graded by the **filegroup**: when no file of it can grow (`max_size` 0, `growth` 0, or at `max_size`), its used share >= 95 % CRITICAL, >= 85 % WARNING (as `LOG_FILE_SPACE`; Azure 95 %); a growable filegroup keeps its LOGGING notes. Per-file rows kept; `filegroup=`, `filegroup_used_pct=`, `filegroup_can_grow=` in the message |
| `LOCK_BLOCKING_SESSIONS` | Any blocking WARNING, 10 victims CRITICAL -> the longest wait >= 60 s WARNING (Redgate), >= 300 s, or 10 victims once 60 s, CRITICAL; shorter LOGGING |
| `INSTANCE_CONNECTIONS` `server` row | Blocked sessions WARNING -> LOGGING: one blocking event paged twice |
| `AVAILABILITY_DATABASE_HEALTH` | On a HEALTHY database replica: `est_data_loss_seconds` >= 3600 and `est_redo_seconds` >= 600 WARNING (Microsoft's sample RPO / RTO policies); a synchronous automatic-failover secondary not `is_failover_ready` WARNING. New rows where an AG exists: `<group> :: <replica> :: replica` (DISCONNECTED CRITICAL) and `wsfc_quorum` (not NORMAL_QUORUM, or a member not UP, WARNING) |
| `LOG_RECENT_CRITICAL` | 9002 (log full) and 1105 (filegroup full) join `@critical_types` - severity 17, they were generic WARNINGs |
| `PERFORMANCE_IO_LATENCY` (since start) | 200 / 500 ms reads and writes alike -> sp_Blitz 36 / 37 (reads >= 200 ms, writes >= 100 ms after 100 000 of them) -> **not graded** (every row LOGGING, the `sql_settings` gone): the interval is graded by `SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL` (370, data-file reads 20 / 50 ms) and `PERFORMANCE_LOG_WRITE_INTERVAL` (348, log writes), *Store reads* |
| `DATABASE_VLF_COUNT` | CRITICAL 10 000 -> 100 000 (Microsoft: symptoms at "several hundred thousand"); WARNING 1000 kept (sp_Blitz 69) |
| `MAINTENANCE_INDEX_FRAGMENTATION` | Summary WARNING at 60 % -> LOGGING (Microsoft: no fixed thresholds alone; LIMITED reads no page density) |
| `MAINTENANCE_STATISTICS_AGE` | Modified > 20 % of rows -> past the engine's own auto-update threshold: `MIN(500 + 0.20 n, SQRT(1000 n))` from compatibility 130, `500 + 0.20 n` before |
| `SQL_MEMORY_CONFIG` | Unchanged grading; the message says which rule it applied and that it is an alarm, not Microsoft's tuning start |

Left for the operator or for later, on purpose: `PERFORMANCE_IO_LATENCY_INTERVAL`'s log-write WARNING
stays 20 ms on its 10-second sample (one sample at 15 ms would page on bursts) - the audit's 10 - 15 ms *held
over two collections* is `PERFORMANCE_LOG_WRITE_INTERVAL` since 2.1.0 (*Store reads*); `sys.dm_os_memory_health_history` (2025 only; the ring buffer
answers on every version); sp_Blitz's known-bad builds (a curated list); days-to-full per filegroup
that cannot grow (`STORAGE_DATA_FILE_SPACE` grades its fullness now).

### Oracle against published practice (2.1.0)

Every number below is a `params` line the metric states as `sql_settings` (or, for a script, a
`collector_env` fallback), in all three copies of `metric_definitions.json`. Nothing reads a view of the
Diagnostics or Tuning Pack (`DBA_HIST_*`, `V$ACTIVE_SESSION_HISTORY`, ADDM, SQL Monitor); what Oracle keeps
over time in memory - `v$sysmetric_history`'s 60-second figures, `v$filemetric` - is read in one collection.
Nothing is graded against dbabrain's own earlier samples: that waits for a mechanism designed for it (the
operator). A file 8i runs uses no `WITH`, ANSI join or `REGEXP`. Held by
`tests/metrics/test_oracle_checks_added_from_the_2026_12_11_audit_are_wired.py` and one test file a metric.

New metrics (ids 230 - 237, no new app or command - each batches into an existing category):

| Metric | File | What is graded |
| --- | --- | --- |
| `ORACLE_DATAFILE_STATUS` (230, availability, 15 min) | `122`, 8i to 26ai | `v$datafile` not ONLINE / SYSTEM: RECOVER, SYSOFF, or OFFLINE while its tablespace is online CRITICAL; a whole tablespace taken offline WARNING. `v$recover_file` CRITICAL with its error; `v$backup` ACTIVE (left in BEGIN BACKUP) WARNING. A `datafiles` row always |
| `ORACLE_ALERT_LOG_FILE` (231, errorlog, hourly) | `legacy_8i/123_oracle_alert_log_file.vbs`, WMI hosts, 8i to 10g | The alert log **file**, where no `v$diag_alert_ext` exists: the last `ORACLE_ALERT_TAIL_KB` (4096) read through the file system, lines within `ORACLE_ALERT_LOOKBACK_MINUTES` (1440) grouped by ORA code - `LOG_RECENT_CRITICAL`'s CRITICAL list CRITICAL, others WARNING, its ignored codes left out, at most `ORACLE_ALERT_MAX_ROWS` (50). `ORACLE_ALERT_LOG` (the file, or its `background_dump_dest` folder) has **no default**: unset, one LOGGING row naming `metrics.metric_overrides.ORACLE_ALERT_LOG_FILE.collector_env`. A part read that starts after the window says so |
| `ORACLE_UNRECOVERABLE_DATAFILES` (232, backup, 6 h) | `124`, 10g+; `legacy_8i/124`, 8i / 9i | A file whose `unrecoverable_time` (NOLOGGING) is later than its newest `v$backup_datafile` backup WARNING - RMAN's REPORT UNRECOVERABLE; with no RMAN datafile backup recorded at all LOGGING (an export is not visible). 10g+: `force_logging` NO WARNING when a standby destination is configured, LOGGING without |
| `ORACLE_DATABASE_LOAD` (233, performance, 5 min) | `125`, 10g+ | Average Active Sessions, averaged from `v$sysmetric_history` over `window_minutes` (15), against `cpu_count`: >= 1 x WARNING, >= 2 x CRITICAL; the CPU / wait shares and host CPU in the message. In a PDB one LOGGING row |
| `ORACLE_SERVER_ALERTS` (234, errorlog, 15 min) | `126`, 10g+ | Each open `dba_outstanding_alerts` row WARNING, with Oracle's suggested action; the database-wide tablespace thresholds left NULL (off, as an upgrade leaves them) LOGGING |
| `ORACLE_PGA_USAGE` (235, capacity, 5 min) | `127`, 12c+; `127_..._9i`, 9i - 11g | PGA allocated against `pga_aggregate_limit` (ORA-04036 past it): >= 80 % WARNING, >= 90 % CRITICAL, a limit of 0 OK; before 12c against the target, LOGGING at most. The over-allocation count runs since startup: LOGGING when > 0, its `counters_since` the startup time; its rise between two reads is `ORACLE_PGA_OVER_ALLOCATION` (359, *Store reads*) |
| `ORACLE_RESTORE_POINTS` (236, backup, hourly) | `128`, 11g+ | A guaranteed restore point `guaranteed_warning_days` (7) old WARNING, younger LOGGING - it never ages out and holds its flashback logs; the flashback log size LOGGING |
| `SECURITY_ORACLE_ACCOUNT_POLICY` (237, security, 20 h) | `129`, 11g+; `legacy_8i/129`, before | An OPEN account in `dba_users_with_defpwd` WARNING (CIS 4.1, 11g+). Profiles that open accounts use: UNLIMITED failed logins or no verify function LOGGING, DEFAULT read from the DEFAULT profile |

Existing metrics changed (old -> new, and the source):

| Metric | Change |
| --- | --- |
| `ORACLE_BACKUP_HEALTH` (docker) | Backup age read from `v$backup_datafile` with `file# > 0` - a controlfile autobackup (file 0) no longer counts as a backup. FRA graded on `space_used - space_reclaimable` against the limit (what Oracle cannot free), `ORACLE_FRA_WARN_PCT` 85 / `ORACLE_FRA_CRIT_PCT` 95 as `collector_env` (a docker metric takes it since 2.1.0); the gross figure in the message |
| `LOG_RECENT_CRITICAL` (11g+) | The 50-row cap applied **after** the newest-first sort (it kept the first 50 scanned); space and archiver errors (ORA-257, 1652 - 1654, 1688, 1691, 19809, 16014, 16038, 4031) read at any ADR level; 19809, 16014, 16038 (recovery area full, archiving stopped) join the CRITICAL list |
| `LOCK_BLOCKING_SESSIONS` | Any blocked session graded on `seconds_in_wait` (deprecated) -> `wait_time_micro` from 12c, and the head of the chain named (`final_blocking_session`); below `min_wait_seconds` (60) LOGGING, >= 60 WARNING, >= `critical_wait_seconds` (300) CRITICAL (Redgate, as SQL Server) |
| `INSTANCE_CONNECTIONS` (Oracle) | Blocked sessions no longer make it WARNING: one episode paged twice; the count stays in the message |
| `PERFORMANCE_IO_LATENCY` (Oracle 10g+) | The average since startup -> the last `v$filemetric` interval (`average_read_time`), graded only after `min_reads` (100): >= 20 ms WARNING, >= 50 ms CRITICAL; a `single_block_read_latency` row from `v$sysmetric`. The since-startup keys stay in the message for the report pages. 8i / 9i keep the since-startup file, stored and not graded (9i's 50 ms WARNING gone, every row LOGGING; 8i's never graded) - graded over the interval since 2.1.0 by `ORACLE_FILE_READ_LATENCY_INTERVAL` (358, *Store reads*) |
| `SHARED_POOL_FREE`, `LIBRARY_CACHE`, `BUFFER_CACHE_HIT` | CRITICAL removed: a ratio is a symptom. See the engine table above |
| `REDO_LOG_SWITCHES` | 12 / 30 an hour -> 6 WARNING, 12 CRITICAL (Oracle: a switch every 15 - 20 minutes) |
| `AVAILABILITY_DATABASE_HEALTH` (Data Guard) | A lag row whose `datum_time` is older than `datum_stale_warning_seconds` (900) WARNING - a stale 0 read as no lag; a critical lag stays CRITICAL |
| `JOB_FAILED` | DBMS_JOB read, on 8i / 9i too - see the engine table above |

Left on purpose. **Graded between two reads since 2.1.0** (*Store reads*, below): the over-allocation count's
increase (`ORACLE_PGA_OVER_ALLOCATION`), the read time between two collections on 8i / 9i
(`ORACLE_FILE_READ_LATENCY_INTERVAL`), the share of DB time of each wait class over the interval (gap 17;
`ORACLE_WAIT_CLASS_TOTALS` stores the totals, `ORACLE_WAIT_CLASS_SHARE` grades them - `v$waitclassmetric` gives
only the last minute), and when a DBMS_JOB failed (`ORACLE_DBMS_JOB_FAILURES`; `dba_jobs` keeps no history).
**For the operator**: the alert log path of
each 8i target; whether Oracle's level-1 server alerts page (WARNING here); profile limits only LOGGING;
`force_logging` graded only with a standby; `201` still runs RMAN `CROSSCHECK`, which writes the control
file's record of backup status. Not built (gaps 11 - 18): failed logins from the audit trail, SCN headroom,
audit trail size, patch age, `v$backup_corruption`, ASM, Data Pump jobs, archived GB a day, fixed-object
statistics.

### What `INSTANCE_STATUS` says about a server, engine by engine (0.28.0)

`INSTANCE_STATUS` is one row per instance, and its `message` carries what the server says about
itself as `key=value` pairs - the facts the fleet page prints before anything else about a server
(`reports/inventory_health.py::build_instance_health`). Until 0.28.0 SQL Server's message held
nineteen pairs, Oracle's two, PostgreSQL's three: not because those engines say less, but because
their collectors asked less.

| | SQL Server | Oracle (10g and later) | Oracle 8i | PostgreSQL |
| --- | --- | --- | --- | --- |
| Name and host | `server`, `instance`, `machine`, `physical`, `clustered` | `instance`, `machine`, `rac` | `instance`, `host`, `machine`, `rac` | none - PostgreSQL has no machine name to ask for |
| Build | `version`, `level`, `CU`, `update` | `version`, `banner` (the full release) | `version`, `banner` | `version`, `build` |
| Edition | `edition`, `engine` | `edition` (read from the banner) | `edition` | none |
| Platform | - | `platform` | - | `platform` |
| Listening on | `ip`, `port`, `transport`, `protocol`, `auth` | none - these views do not state the listener | none | `ip`, `port`, `transport`, `ssl` |
| Database and role | - | `database`, `unique_name`, `role`, `open_mode`, `database_status`, `instance_role` | `database`, `open_mode` | `role` (primary / standby), `connected_database` |
| Text | `collation` | `charset` | `charset` | `encoding`, `database_collation` |
| Log / WAL | - | `log_mode`, `archiver` | `log_mode`, `archiver` | `wal_level`, `archive_mode` |
| Others | `pid` | `logins` | `logins` | `timezone`, `max_connections`, `uptime_seconds` |
| Started | `started` | `started` | `started` | `started` |

Four rules the three files keep, and a fifth for whoever adds a key:

- **Each engine in its own words.** A role, a log mode, a character set are shown under the name
  that engine uses. Nothing is mapped across: PostgreSQL gets no `edition=N/A`, Oracle no `CU`.
  An absent key means *this engine has no such thing*; `unknown` means it has one and the query
  could not read it (an Oracle banner that names no edition).
- **No value may hold `;` or `,`.** The report reads each pair up to either separator
  (`parse_kv_any`). An Oracle 23ai banner ends *Develop, Learn, and Run for Free* and PostgreSQL's
  `version()` holds *compiled by gcc ..., 64-bit*: the first has both characters removed, the second
  is cut into `build` and `platform`.
- **Every part that can be NULL is wrapped.** One NULL in a `||` chain makes the whole message NULL
  on PostgreSQL - and a NULL message is an instance with no facts at all. `inet_server_addr()` is
  NULL on a unix socket; `pg_stat_ssl` has no row before 9.5.
- **PostgreSQL's collation is its database's.** A cluster has no single one, so the message says
  `database_collation` beside `connected_database`, and the page prints *Database collation* with
  the database's name - never *Server collation*.
- **A key the report reads is a key a test pins.** `tests/reports/test_inventory_instance_info.py` holds
  each collector's SQL to the keys of a message captured from a real server, so a key renamed in a
  file fails there instead of going blank on the page.

`ip` and `port` are the server's own end of the connection. In a container that is the container's
address and port, not the published ones - on PostgreSQL as on SQL Server.

No new privilege: PostgreSQL reads settings, `pg_stat_ssl` for its own session and `pg_database`;
Oracle reads `v$instance`, `v$database`, `v$version` and `nls_database_parameters`, which
`SELECT_CATALOG_ROLE` covers. The Oracle file uses only columns that exist from 10g on.

### Oracle 8i (`legacy_8i/`) — what it collects and what it deliberately does not

An 8.1.7 instance reaches none of the modern dictionary views, so it has its own variant of most
Oracle metrics under `dbabrain/metrics/collectors/oracle/legacy_8i/`. Two rules make that split work:

- **`major_version` on the instance is not optional.** Without it the collector cannot tell 8.1.7
  from a current release: version-bounded variants stop filtering, and the metric falls back to
  the last supported variant in the list, so an instance quietly runs 9i+/12c+ SQL against views
  it does not have. On 2.236 that meant `BACKUP_AGE`, `BACKUP_LAST_RESULT`,
  `DATABASE_USER_PERMISSIONS`, `DATABASE_CONSTRAINT_HEALTH`, `MAINTENANCE_INDEX_FRAGMENTATION` and
  `MAINTENANCE_STATISTICS_AGE` all running and failing every cycle. Set it; the four version-bounded
  ones then skip cleanly.
- **`BACKUP_LAST_RESULT` has a file of its own before 10g, `BACKUP_AGE` none.** Their one Oracle
  variant used to claim every release, so the SQL failed with ORA-00933 / ORA-00900 every cycle on 8i and
  each 8i record switched the two metrics off for itself; from 0.34.0 the catalogue said both unsupported
  there. So a server dbabrain exports every night had no backup verdict at all: UNKNOWN on its page, NO_DATA
  in the SLA. `legacy_8i/022_oracle_last_backup_result.sql` reads the same views (RMAN's record is in the
  control file since 8.0) in 8i's own spelling - no `WITH`, no `JOIN`, `DECODE` for `CASE` - and the grader
  answers from the catalog. A record that still carries `metric_overrides.BACKUP_LAST_RESULT.enabled: false`
  with the old reason has to lose it, or it stays unread.

Beyond the ported core, these exist only for 8i because the failure they describe only exists
there: `SEGMENT_EXTENT_LIMIT` (a dictionary-managed segment hits `MAX_EXTENTS` and fails with
ORA-01631 while the tablespace still reports gigabytes free — locally managed tablespaces, the
default from 9i, make the ceiling unlimited), `ROLLBACK_SEGMENT_CONTENTION` (manually sized
rollback segments, replaced by automatic undo in 9i), and `LOG_FILE_SPACE`'s 8i variant, which
reads `v$archive_dest` because the Fast Recovery Area the modern variant measures did not exist
before 10g.

**Two thresholds on this instance were wrong in the same way, and the shape is worth recognising.**
Each compared a number against a ceiling that moves with it, so the check was permanently tripped
and told the operator nothing:

- `TABLESPACE_FREE_SPACE` measured free space *inside* the datafiles and called 89 MB CRITICAL on
  a tablespace whose autoextending file had 31.8 GB of headroom left. It now reports **effective**
  free — current free plus the growth remaining on autoextending files — and drives off
  `dba_data_files` with an outer join to `dba_free_space`, because a tablespace with no free extent
  at all has **no row** in `dba_free_space`: the state that most deserves CRITICAL was the state
  that reported nothing.
- `STORAGE_TEMP_SPACE` compared a sort segment's high-water mark against its own current size.
  A sort segment grows to its high-water mark and stays there, so the two are equal on every
  healthy instance. The metric is now a usage reading with status always OK; whether the temporary
  tablespace can still grow is a tablespace question, and `TABLESPACE_FREE_SPACE` answers it.

Before adding a threshold to a legacy variant, run it with `--force` against the instance and read
the row it produces. Both of these passed review and failed on first contact with real data.

**MySQL, by release (2.10.0).** dbabrain calls MySQL and MariaDB both `mysql`; from major version 10 on it is MariaDB.

| Metric | Reads | Not on |
| --- | --- | --- |
| `LOCK_BLOCKING_SESSIONS` | 8.0+: `performance_schema.data_lock_waits`, by the transactions in LOCK WAIT alone - `sys.innodb_lock_waits` lists every row lock and holds the others up. 5.x and MariaDB: `information_schema.innodb_lock_waits`. The wait is held to now in the server's own time zone | a metadata lock is in neither |
| `INSTANCE_CONNECTIONS` | a second row, `max_connections`: 75 % WARNING, 90 % CRITICAL. Without `PROCESS` a login sees its own sessions alone, and the row says so and is not judged | |
| `AVAILABILITY_DATABASE_HEALTH` | 8.0+: each channel's receiver and applier, the lag of the transaction being applied (900 / 3600 s), a group's members, the replicas fed. Stopped on an error CRITICAL, by a person WARNING | 5.x, MariaDB |
| `INSTANCE_RESTART` | 8.0+ and MariaDB 10+: the start, from the server's uptime | 5.x |
| `DATABASE_USER_PERMISSIONS` | the right to give rights on (`IS_GRANTABLE`) and the rights in the schema `mysql`, where to write is to take any other | |

PostgreSQL support (added for the SRE lab DBs) began with a core set: `INSTANCE_STATUS`, `DATABASE_STATUS`, `INSTANCE_CONNECTIONS`, `QUERY_LONG_RUNNING`, `LOCK_BLOCKING_SESSIONS`, `STORAGE_DATA_FILE_SPACE`, plus a dedicated `POSTGRES_REPLICATION` metric (primary: streaming replicas + byte lag; standby: replay lag). The catalogue now gives 40 active metrics a PostgreSQL SQL variant (2.1.0) - the `POSTGRES_*` catalog below, and the shared codes ported to it above - plus the two docker collectors `POSTGRES_BACKUP_LAST_RESULT` and `POSTGRES_SERVER_LOG`. OS (`cmd`) metrics do not apply to containerized lab DBs — turn the whole class off per target with `metrics.disabled_collector_types` (see below). An HA cluster's nodes share one IP but are separate targets: give each a distinct `instance_name` (→ distinct `target_id`) **and its own `server_id`** (suffix it with the port), so their metrics do not collide under one key, and its own `port`, so the collector connects to and stores each node independently.

**Switching metrics off for one target**, in order of bluntness:

| Switch | Where | Use it for |
|---|---|---|
| `metrics.enabled: false` | `db_instances.json` | Collect nothing at all from this target. `metric-toggle` writes why and since when beside it (`metrics.off_notes.all`: `reason`, `at`; 2.1), and clears it when switched on. |
| `metrics.disabled_collector_types: ["cmd"]` | `db_instances.json` | **A whole class of collector.** `cmd` = every OS metric, `sql` = every database metric. Use it when the target has no OS to log into (a database in a container) — listing the OS metric codes one by one means every OS metric added *later* starts producing noise until someone remembers to extend the list. An unknown value (`["command"]`) raises rather than silently collecting everything. |
| `metric_overrides.<CODE>.enabled: false` | `db_instances.json` | One named metric, next to its other overrides. Say why with `disabled_reason` (`metric-toggle` with `reason`, 0.34.0); since when is `disabled_at` (2.1). Switching it on clears both. A collector class switched off keeps its note in `metrics.off_notes.collector:<type>`. |

**`report_policy.disabled_metric_codes` is not on this list (0.34.0).** It keeps one metric's
alerts out of the reports on one target - the per-target twin of `collect_only` - and the metric is
still collected and stored, so the server page, the inventory and the charts keep it.
`reports.metrics_reports._filter_rows_for_reports` applies the list, read by `lib.report_policy`;
`["*"]` names every metric of the target, one added to the catalogue later included, and must be the
only element. The SLA does not read the list: a target kept out of the alerts is
still graded - only a metric not collected takes it out of a policy's scope.

A `cmd` metric is also skipped automatically when the target has no `cmd_access` at all — an OS metric needs a way onto the host, and not having one is "not applicable", not a failure.

### Which database collection connects to

**SQL Server: always `master`. The metric SQL does its own `USE <db>` when it needs another
database.** Collection is an instance-level activity — most metrics read `sys.*` DMVs that live
in every database, and the ones that walk user databases (index fragmentation, statistics age,
CHECKDB, VLF count) cursor over `sys.databases` and switch with dynamic SQL themselves. Pinning
the connection to one database would only limit where they can start.

This is why the target's `db_name` must **not** be used as the connection database on SQL
Server: in `db_instances.json` it is the *service label* (`APPDB-DEV`, `SALESDB-PROD`, `APPDB-PROD`),
not a database that exists. Passing it produced `Cannot open database "APPDB-DEV" requested by
the login. The login failed. (4060)` on every SQL Server target at once, because there is no such database to
open. The rule is
enforced in `metrics/executor.py::_metric_database` and pinned by a test.

The other engines are the opposite case: they have no instance-level catalog to sit in, so they
do connect to a named database — `connection_info.database` from the inventory, else the
engine's neutral default (`postgres`, `information_schema`). Oracle ignores the database name
entirely and connects by **service**.

| Engine | Connects to | Set by |
| --- | --- | --- |
| `sqlserver` | `master`, always | fixed; metric SQL does its own `USE` |
| `postgresql` | `database_name` from the inventory | `db_instances.json` → `database_name` |
| `mysql` | `database_name` from the inventory | `db_instances.json` → `database_name` |
| `oracle` | the **service**, not a database | `service_name` |

**Stated, never defaulted (rules R50, 0.27.0).** A target whose record leaves its `port`, its
`database_name` (PostgreSQL, MySQL) or its `service_name` (Oracle) to a default keeps its place in
the scan, and each of its SQL metrics fails before anything is sent, naming the field
(`connection_info["error"]`, raised in `executor.prepare_sql`); one that reaches its host with no
`platform`, or over SSH with no `cmd_access.auth_type`, fails its host metrics the same way
(`cmd_access["error"]`). The rest of the scan runs (R26). Until 0.27.0 these were the engine's
default port, a label taken for a database, a platform guessed from `os` - reported as `fallback`
notices in 0.26.0.

## Data Flow

Target config + metric definitions + metric files + secrets -> collector dispatch -> one `common.cli metric-batch` request per target (SQL, script or local items), to a process the pass keeps -> the answers graded -> normalized `MetricResult` rows -> `metric_runs`, `metric_results`, and `target_health` in the runtime store -> reports/SLA/manual CLI reads.

## How to Run

```powershell
python -m dbabrain.metrics.cli --config config.json collect --dry-run
python -m dbabrain.metrics.cli --config config.json collect
python -m dbabrain.metrics.cli --config config.json collect --target-ip 192.0.2.115
python -m dbabrain.metrics.cli --config config.json collect --metric-code BACKUP_AGE --force
python -m dbabrain.metrics.cli --config config.json latest --limit 50
python -m dbabrain.metrics.cli --config config.json report --db-type sqlserver
python -m dbabrain.metrics.cli --config config.json summary-latest --db-type sqlserver
python -m dbabrain.metrics.cli --config config.json health-summary-latest --db-type sqlserver
python -m dbabrain.metrics.cli --config config.json alert-summary
python -m dbabrain.metrics.cli --config config.json collect --test-run --include-windowed --target-id "<server_id>/oracle/<service>"
```

### `collect --test-run` - a metric tried on one named target, nothing kept (0.30.0)

How a metric is tested on an engine version the estate does not run yet. The newest versions live
on a lab instance, and the inventory keeps a lab **switched off** (`active: false`,
`metrics.enabled: false`) so the scheduler never collects it. A plain `collect` would write the
lab's rows into the estate's store, where every report reads them as a server of the estate; and
`--dry-run` connects to nothing.

`--target-id` takes the target's own id (`<server_id>/<engine>/<service>`) or the inventory's `server_id` alone,
case aside (2.1, G-22: `--target-id` with a server_id used to match nothing).
`--test-run` reaches the **one** target named by `--target-id` or `--target-ip`, switched off or
not; runs every metric its engine has (the interval does not apply; a window still does unless
`--include-windowed`); and prints each metric's rows as it graded them - `TEST target=...
metric=... status=... rows=N`, then one line per row. Nothing is written: no run row, no results,
no health rebuild, nothing for an alert to read.

**A trial is also the readiness check** (2.1). It ends with `READINESS target=... rights the login lacks: N`,
one line per right with the metrics that need it - `SELECT on msdb.sysjobservers <- SQL_AGENT_JOB_INVENTORY`,
`a user in database X <- LOG_FILE_SPACE, STORAGE_DATA_FILE_SPACE` - read off each row's error by
`lib.rights_gaps` (or `none`). A production server was switched on and seven WARNINGs followed that were all rights its login
lacked, read one by one off the alerts; run the trial on a switched-off target first, grant what it names, then
`metric-toggle` it on.

It **refuses a target that states no `major_version`**. An unknown version matches every variant and
the last one listed answers - for Oracle that is often the `legacy_8i/` file - so the trial would be
of SQL the target is never given. The first lab run of 0.30.0 did exactly that on Oracle 26ai before
the lab records stated their versions.

## Useful Manual Queries

```sql
SELECT *
FROM metric_runs
ORDER BY started_at DESC, run_id DESC
LIMIT 20;

SELECT result_id, collected_at, target_id, metric_code, status, importance, message
FROM metric_results
ORDER BY collected_at DESC, result_id DESC
LIMIT 100;

SELECT target_id, status, score, error_count, warning_count, critical_count, no_data_count, ok_count, collected_at
FROM target_health
ORDER BY collected_at DESC, target_health_id DESC
LIMIT 50;
```

## Maintenance and sizing metrics

These answer "is the storage healthy and is maintenance keeping up", as opposed to "is the
service up". They are scheduled sparsely and in the 01:00–06:00 window because several of them
walk every database on the instance.

| Code | Engines | What it reports | Schedule |
| --- | --- | --- | --- |
| `MAINTENANCE_INDEX_FRAGMENTATION` | sqlserver, oracle, mysql | SQL Server: indexes >1000 pages at ≥30% fragmentation (LIMITED mode). Oracle: UNUSABLE indexes/partitions. MySQL: InnoDB `data_free` as % of the tablespace | nightly |
| `MAINTENANCE_HEAP_FRAGMENTATION` | sqlserver | **Heaps** — tables with no clustered index, which `MAINTENANCE_INDEX_FRAGMENTATION` cannot see (it filters `index_id > 0`). Forwarded records and page fullness, each heap asked for by its own number, the largest first; none is started after `budget_seconds` (900), and one whose sample is over `max_sample_pages` (200000) is not read at all. The rows are the engine's own count; the forwarded records of a sample are multiplied by 100 where the engine did not (2008 R2 does it for pages and rows alone). A heap without a row is listed, whatever its size: it keeps its pages until it is rebuilt | nightly |
| `MAINTENANCE_STATISTICS_AGE` | sqlserver, oracle, mysql | Statistics never gathered, older than 30 days, or invalidated by modifications since the last gather. Oracle 8i reads `dba_tables.last_analyzed` (ANALYZE, not DBMS_STATS) and reports "never analyzed" as its own case, because on 8i that means the optimizer is on the rule-based path for that table | nightly |
| `INDEX_UNUSABLE` | oracle (all releases) | Indexes **and index partitions** the optimizer cannot use. Not a slow index — an absent one: queries silently full-scan and DML raises ORA-01502. Checks `dba_ind_partitions` too, because a partitioned index carries its state per partition and reads `N/A` at the index level, which is exactly what partition maintenance breaks | hourly |
| `INVALID_OBJECTS` | oracle (all releases) | Stored code that will not compile, grouped by owner and object type. `collect_only`: the first real run found 76 already-invalid objects in one schema, and a standing backlog that alerts every cycle is the pattern `collect_only` exists to stop. Turn `collect_only` off once a schema is clean and a newly invalidated object becomes a real alert | hourly |
| `TOP_SEGMENT_SIZE` | oracle (all releases) | The largest tables and indexes by allocated size. `TABLESPACE_FREE_SPACE` answers "is there room left"; this answers "what used the room", which had no metric on any Oracle release. Status always OK — the value is the trend across runs | 6-hourly |
| `SEGMENT_EXTENT_LIMIT` | oracle 8i only | Dictionary-managed segments approaching `MAX_EXTENTS` | 6-hourly |
| `MAINTENANCE_INDEX_USAGE` | sqlserver, postgresql | Indexes with writes and no reads, plus (SQL Server) the optimizer's missing-index suggestions | nightly |
| `DATABASE_VLF_COUNT` | sqlserver 2016+ | Virtual log files per transaction log — the real "database-level fragmentation" on SQL Server | daily |
| `DATABASE_DATA_SIZE` | sqlserver, postgresql, mysql | Allocated size of each database, in GB | daily |
| `DATABASE_LOG_SIZE` | sqlserver | Allocated size of each transaction log, in GB | daily |
| `POSTGRES_TABLE_BLOAT` | postgresql | Dead tuples as a share of the table — the dead-tuple backlog, not wasted space (2.1.0) | 12-hourly |

**A pass names what gave no answer** (2.11): `collect` prints `not_collected_count` and each `<server> <metric>: <cause>` - refused, failed, not reached. `error_count` counts rows graded `ERROR`, and a metric that
fails is graded as its `execution_error_severity` says, `WARNING` as often as not. In the store: `error_type` other than `CHECK_FAILED`.

**What could not be read is a row** (2.11): `not_read:<database>` (or `<database>\<schema>.<table>` for a heap), unit `unreadable`, `LOGGING`, with
`why=`, from `MAINTENANCE_INDEX_FRAGMENTATION`, `_HEAP_FRAGMENTATION`, `_STATISTICS_AGE`, `_INDEX_USAGE`, `DATABASE_VLF_COUNT` and `SECURITY_CERTIFICATE_EXPIRY`
on SQL Server. A database the login may not enter is one too. The summary says `databases_read=<n> of <m>` and is OK only where all were. Until then the `TRY` around
each database had an empty `CATCH`, and a server whose databases could not be read had 0 findings and OK; a guard test refuses an empty `CATCH` in any
collector. Two causes were the statements' own: the heaps of a database were asked for all at once, which no version takes (2561), and a function stood as an argument, a
syntax error in a database at compatibility level 80 - the statements run in `master` now and name the database in three parts. Statistics are read from `STATS_DATE` and
`sysindexes.rowmodctr` where `dm_db_stats_properties` is not there (before 2008 R2 SP2) or cannot be applied (level 80).

Three things about this set are easy to get wrong:

- **Heaps needed their own metric, not a filter change.** `forwarded_record_count` is NULL in
  `LIMITED` mode, which is the cheap mode the nightly index scan depends on. Reading it needs
  `SAMPLED` (1% of pages), so folding heaps into `MAINTENANCE_INDEX_FRAGMENTATION` would have
  made the working scan slow for every instance. Separate metric, separate schedule.
- **`DATABASE_DATA_SIZE` / `DATABASE_LOG_SIZE` have a fixed contract**: `metric_item` is the
  **database name** and `metric_value` is a plain number of GB. The inventory report matches on
  the item and parses the value with `float()` — a thousands separator or a unit suffix in the
  value makes the column read blank. (These two codes were consumed by
  `reports/inventory_health.py` long before any metric produced them, which is why the size
  columns were always empty.) On SQL Server `tempdb` is read from its own `tempdb.sys.database_files` (2.11): `sys.master_files`
  keeps the size it starts with, and one that had grown to 38 GB was told as 0.06.
- **`MAINTENANCE_INDEX_USAGE` has two uptime thresholds, not one.** The usage DMVs reset on
  restart, so a short window makes a busy index look unused. Below **12 hours** of uptime the
  per-index detail is suppressed outright and only the summary is emitted. Between 12 hours and
  **7 days** the detail *is* reported, and every DROP recommendation carries the sample length
  inline (`— BUT the sample covers only N day(s) since <restart>`); the summary row is marked
  `SHORT SAMPLE` and `index_report.py` prints a "do not drop anything" banner above the counts.
  The two thresholds answer different questions — "is there any signal" and "is the signal safe
  to act on" — and collapsing them into one is how an instance that had just failed over showed
  nothing at all for a week. Every row states the uptime it is based on.

Size vs space are different questions and both exist: `DATABASE_DATA_SIZE` is what the files
**occupy**, `STORAGE_DATA_FILE_SPACE` is how **full** those files are. Reading them together is
what shows free space trapped inside a file.

## Metrics described nowhere else on this page

| Metric | Engine | What it reads |
| --- | --- | --- |
| `BACKUP_JOB_STATUS` | SQL Server, Oracle | recent outcomes of the instance's own backup jobs: Agent job history; RMAN runs and scheduler jobs named for a backup An Agent job is one by what its steps do (2.11): `BACKUP DATABASE` / `BACKUP LOG` (not to `NUL`), or a procedure called whose name says backup; a maintenance plan by its name. |
| `DATABASE_CONFIG` | SQL Server | each database's recovery model, compatibility level, page verify and state; recorded, never alerts |
| `QUERY_LONG_WAITING_OR_ROLLBACK_REQUESTS` | SQL Server | per database, the requests that roll back, are blocked, wait long or run long, naming the one that decided the grade |
| `SECURITY_CERTIFICATE_EXPIRY` | SQL Server | certificates in `master` and in each database, by what their expiry stops (2.10.0): one that encrypts the backups, that an Always On / mirroring or Service Broker endpoint or a remote binding uses is CRITICAL once expired, WARNING within 30 days. TDE goes on with an expired one and old backups still restore (Microsoft, *CREATE CERTIFICATE*), so it is LOGGING, as one nothing is seen to use; `used_by=` says which |
| `SECURITY_FAILED_LOGINS` | SQL Server | failed logins of the last 24 hours from the error log, WARNING from 20; and every address that was refused in the last 48 hours, by the hour (`refused:<address>:<kind>`, LOGGING): any line of the process Logon that names a client and is no successful login, a broken packet too; the logs before the current one are read where they reach into the window; needs `securityadmin`, `VIEW ANY ERROR LOG` (2022) or EXECUTE on `xp_readerrorlog`: the first two open `sp_readerrorlog` and not the procedure beneath it, so every reader of the log takes the way its login has (2.11). A row `from:<login>:<address>` says from where, how often, when last and why (2.11), the 50 busiest and one row for the others, out of the one read of the log; a name that no login has is counted and not shown. Two answers are no zero, `LOGGING` with unit `unreadable` (2.9): `unknown`, the log was not read, and `not audited`, the instance writes no failed login down. The summary names the login auditing in force |
| `SECURITY_SERVER_PRINCIPALS` | SQL Server | every login with its server roles, notable permissions and password age; recorded, never alerts |
| `DATABASE_FILE_INVENTORY` | SQL Server, Oracle, PostgreSQL | every physical file of the instance: path, size, used, growth step, largest size, state; recorded, never alerts. See below |
| `PERFORMANCE_MEMORY_PARTS` | SQL Server, Oracle, PostgreSQL | what the instance's memory is spent on, a row a part, and how much each grew in a day; recorded, never alerts. See below |
| `INDEX_INVENTORY` | Oracle | every index on a user table. Not a usage metric: Oracle keeps no per-index usage unless it is switched on for each |
| `PROCESS_DEAD_WEIGHT` | Oracle 8i | how much of `processes` and `sessions` is held by killed sessions and orphaned threads |
| `TOP_BUFFER_GETS_SQL` / `TOP_DISK_READ_SQL` | Oracle | the statements with the most logical reads (CPU) and the most physical reads (storage) |

### `SECURITY_HOST_LISTENERS`, `SECURITY_PRIVILEGED_ACCESS` - which ports are open, who holds the highest rights (2.9)

Two inventories, hourly, `LOGGING`: **they alert nobody** and are read on the [server page](./06_reports_app.md), each a table, whole. Each has a
`_CHANGE` metric over `store/inventory_change.py`, `LOGGING` too, whose rows stand under its table; `SQL_CONFIGURATION_CHANGE` does the same for the
settings `SQL_CONFIGURATION` reads on SQL Server, a value that changed alone (`POSTGRES_SETTINGS_CHANGE` is PostgreSQL's).

**`SECURITY_HOST_LISTENERS`** - `OS_TCP_PORT_STATUS` asks whether the ports somebody named answer; this lists the ones nobody named. Linux
(`ss`, else `/proc/net`), Windows (`netstat -ano`, read by its numbers on a Windows of any language), Windows 2003 over WMI, and what Docker publishes.

| Item | Value |
| --- | --- |
| `listen:<proto>:<port>` | `any` (every address), `address` (some) or `loopback` (this host alone): the widest it is bound to |
| `dynamic:<proto>:<program>:<scope>` | the ports inside the range the system gives out by itself, one row a program and scope (2.11; a program's port on this host alone stood as `any` beside its other one): the number is another one after each start. A second such port of one program and scope is not told apart; the numbers are in the message |
| `published:<proto>:<port>` | a port Docker publishes, and its container |
| `owner:<proto>:<port>` | the program that holds it, on a row of its own: on Linux it is read as root alone, and a login that loses its sudo is no change. Without it, one `owner` row says `unreadable` |

Listening is not reachable. `let_in=` in the message says who the host's own firewall lets in to the port (2.11): `every address`, `from` which, `nobody: no
rule`, `nobody: a rule blocks it`, `this host alone`, or `not sure:` and the rule. Windows: the rules as the registry keeps them, the host's and a policy's, on every version since
2008 - switched on, of a network in use, a block before what lets in; one bound to an app package is that app's alone and is left out. Linux, as root: ufw, firewalld, else
iptables; what Docker publishes passes beside them unless `DOCKER-USER` has rules. A rule with a condition the collector does not know is never told as open. Windows 2003 and a
firewall on the way: not read. It is in the message and not in the value, so a rule that changed is no port opened. A process id is in no row. The summary counts ports and not rows: one that Docker publishes is there twice, as the proxy that listens and as the container's (2.11). UDP sockets inside the range are clients' and are counted only.

**`SECURITY_PRIVILEGED_ACCESS`** - one row a grant, and on Oracle and PostgreSQL one for everyone a role reaches through other roles, `through=` the role it came by (2.10.0; two steps up on 8i - 11g). `SECURITY_SERVER_PRINCIPALS` keeps the roles in its message, which no comparison reads: a login made
sysadmin changed nothing there. SQL Server: the members of every server role, the permissions that lead to the rest, IMPERSONATE on a login, and
`login:sa` by its id. Oracle, 8i too: DBA and its like, the system privileges that lead to it, the password file (`SYSDBA` is in no view of
privileges); from 12c what Oracle gives its own accounts is counted and not listed. PostgreSQL: superuser, createrole, replication, bypassrls, and the
predefined roles that reach the host. Not read: the members of a Windows group; passwords and hashes, ever.

### `SECURITY_HOST_THREATS`, `SECURITY_HOST_CONNECTIONS`, `SECURITY_HOST_AUTOSTART` - what was found on a host, where it calls, what starts on it by itself (2.11)

The lists of a host said what it is like: its ports, its shares, whether its antivirus is on. None said that something was found on it, that it calls an
address, or what starts on it without anybody starting it - the three things a program that should not be there does. A trojan read without running it
(2026-12-29) makes a service that `cmd.exe` starts from an account's own folder, ends the antivirus and calls one address: of that a server showed a service
installed in the last week, and the address was looked for by hand on 84 hosts. Three lists of the server page; these rows are graded:

| Metric | Reads | Graded |
| --- | --- | --- |
| `SECURITY_HOST_THREATS`, hourly | Windows: Microsoft Defender's history (`Get-MpThreatDetection`), `HOST_THREAT_DAYS` (30) back. Linux: the lines `FOUND` of ClamAV's logs (`CLAMAV_LOGS`) | `ERROR`: a finding that still stands - only seen, what was tried failed, active now, or its file still there. `WARNING`: one dealt with less than `HOST_THREAT_RECENT_SECONDS` (86400) ago. Older ones, and what a person allowed, `LOGGING` |
| `SECURITY_HOST_CONNECTIONS`, hourly | Windows: `netstat -ano`. Linux: `ss -tanp`, on the host and in the network of each container (`lsns`, `nsenter`; `docker` and `podman` for the names). The connections whose local port the host does not listen on, every state | `WARNING`: one to an address or IPv4 network of `HOST_WATCHED_ADDRESSES` (`none` as shipped) |
| `SECURITY_HOST_AUTOSTART`, every 6 h | Windows: services that start with Windows (the DLL where `svchost` carries one), enabled tasks, the Run and RunOnce keys of the machine and of each signed-in account, the Startup folders, Winlogon's Shell and Userinit. Linux: enabled systemd services and timers, `/etc/crontab`, `/etc/cron.d`, the accounts' crontabs, the cron folders, `rc.local`, `ld.so.preload` A service behind `nssm` or `srvany` is told with the program and the files that starts, and who may replace each of them (2.11) | `WARNING`: an entry that starts for the whole machine (as root on Linux) whose program an account that is no administrator can replace - write the file, or take it out of its folder - or that lies in an account's profile |

- **A finding is told by what became of it, and a state the antivirus does not name is asked of the file.** Defender's own class names the states 0 to 6,
  102 to 105 and 107; 7 and 8 were seen on Windows 11 (2026-12-29), on files it had stopped at the door or quarantined. Such a finding stands while its file is there or
  Defender says what it did failed, and never counts as dealt with by its number alone. On Linux ClamAV names a file and leaves it, so every finding is
  asked of the file. **What another product found is not read**: a row `scanner:<service>` says so (`unreadable`), and a host with none says `scanner:none`.
- **A connection is the host's own when its local port is none it listens on.** One address that is no private one is a row a program; private
  addresses are one row a program and port, the first eight named; those the host took, and those to itself, are counted. It is the moment of the read:
  a call that began and ended between two reads is in none. A container has a network of its own, and `ss` on the host shows none of what is in it: each is
  entered as root and read by itself, its program named with it (`python in container web`), and where that is not possible a row `containers` says so.
  `HOST_WATCHED_ADDRESSES` is the estate's: `"203.0.113.57, 198.51.100.0/24"` in the metric's
  `collector_env`, or a server's own.
- **A path belongs to the account whose entry it is** (2.11): `%APPDATA%` of a Run key, a task or a shortcut is filled in from that account's
  profile, and of a shortcut the program is read from its own file - Windows, asked, answers the folder of whoever asks. Where the profile is not known the
  variable stays, and `is_there` says `not asked`.
- **What starts by itself is a row where it lies outside the system's own folders**, its value the program, so `SECURITY_HOST_AUTOSTART_CHANGE`
  (`store/inventory_change.py`, `LOGGING` as shipped: `CHANGE_ADDED_STATUS` raises a new entry) tells one that came, went or starts another program.
  The entries inside the Windows folder - on Linux where only root's packages write: `/usr` but `/usr/local`, `/bin`, `/sbin`, `/lib`, the cron folders -
  are one row a section with their names, whose value is another when one of them is. Where a program only carries another (`cmd`, `powershell`,
  `rundll32`, a shell, an interpreter, `env`, `sudo`) the files its command names are judged too.
- **In the Windows folder is not of Windows.** A program there whose own words name another maker, or none, is a row with that maker (a management agent installs itself under
  `C:\Windows`); Microsoft's stay in the one row. What a program says of itself is no proof: one that lies is still another value of that row.
- **What Windows does to its own services is no change.** At each sign-in it makes a copy of some services for the account, named by the session
  (`cbdhsvc_168016`): the pattern they are made from is one entry, whoever is signed in. And it switches some between automatic and on demand by
  itself - `BITS` while a transfer waits, `TrustedInstaller` with an update: those `HOST_SWITCHED_SERVICES` names (these two where the metric's
  `collector_env` states none) are entries either way. In the first half day `BITS` alone was a change on 26 of 67 hosts.
- **Replacing is not adding.** In a folder made under `C:\`, Windows lets Users add a file and a folder and change nothing that is there: such an entry is
  `LOGGING`, its `may_add_beside` says who, and only a command that names no folder would find the added file first. On Linux a folder with the sticky bit
  (the crontabs', `/tmp`) lets a group or everybody add a file and nobody replace another's. The first live read (2026-12-29, 70 hosts) warned of both, three
  rows of twenty; the other seventeen were programs anybody could write, on one server.
- **No command line leaves a host.** Of a command its program is kept, and the files a carrier is given; of a finding its file, and of a command line
  Defender names only the program. An account that may write is judged by what it may do (`Get-Power`, as the sessions), not by its name.
- Not covered: Windows 2003 over WMI; the findings of ESET, Symantec and the like; a threat that leaves no file (asked of Defender's own word alone);
  the Run keys of an account that is not signed in; on Linux the accounts' crontabs without root (`cron` says so).

### `SECURITY_HOST_SESSIONS`, `SECURITY_HOST_CREDENTIALS` - who is signed in on a host, and where a password lies on it (2.11)

An administrator of one host can go on from it as every account that is signed in there or whose password lies there. Both are lists of the server page; these rows
alone are `WARNING`:

| Metric | Reads | `WARNING` |
| --- | --- | --- |
| `SECURITY_HOST_SESSIONS`, hourly | Windows: every desktop session (`wtsapi32`), since when, from where, for how long nobody has touched it, the programs in it. Linux: every terminal (`who -u`), a forwarded agent (2.11: from `loginctl` where the host has no `/run/utmp`, which `who` reads; a session without a terminal is counted alone) | a domain administrator's, untouched for `HOST_SESSION_LEFT_SECONDS` (86400), on a host that is no domain controller |
| `SECURITY_HOST_CREDENTIALS`, every 6 h | Windows: services, tasks saved with a password, IIS pools and directories, the automatic sign-in, programs of a domain account; Credential Guard, LSA protection, WDigest, cached sign-ins, local accounts over the network, Restricted Admin, LAPS. Linux: private keys and whether they ask for a passphrase, password files, passwords in `/etc/fstab`, Kerberos tickets Linux: also a container given a password in its environment and a `*.env` file beside its compose file - the names of the variables alone are asked for | a domain administrator's, on a host that is no domain controller; a password in clear in the registry or kept in clear in memory; on Linux a file every account may read |

- **An account is judged by what it may do, not by its name** (`power`): by the groups Windows wrote down when it last signed in on that host (Group Policy's
  `GroupMembership`), so no domain controller is asked. No groups written down: `not known`, never `ordinary`. A nested or newly given right shows after the next sign-in.
- **No password, hash, ticket or command line is read.** That a session is open is the finding; reading the hash would be the attack itself.
- Not covered: Windows 2003 over WMI. On Linux a login that is not root sees its own home alone, and `homes_not_read` counts the others.

### `SECURITY_HOST_LOGONS`, `SECURITY_HOST_SHARES`, `SECURITY_HOST_DEFENCES`, `SECURITY_INSTANCE_DEFENCES` - the state of a host and of its instance (2.9)

Four more lists of the server page, `LOGGING`, alerting nobody; all but the logons have a `_CHANGE` metric beside them.

| Metric | Reads | One row per |
| --- | --- | --- |
| `SECURITY_HOST_LOGONS`, hourly | Windows: Security 4625, 4740, 1102 and System 104, 7045. Linux: sshd's lines in the journal, else `auth.log` / `secure` A host that takes keys alone writes no *Failed* line: a connection sshd refused otherwise counts once, with why, unless it was let in after all (2.11). On Windows the name the asking machine gives itself is told too | address the failed logons of the last day came from, with how often, why, by which way and which accounts; on Windows also each account locked out, log emptied and service installed in the last week |
| `SECURITY_ANALYSIS_SERVICES`, every 6 h (2.11) | Windows: `msmdsrv.ini` of each Analysis Services installed, and the service itself, asked with the management library or the OLE DB provider the host has, as dbabrain's own account, which has to be one of its administrators | member of its server administrators' role; whether the host's Administrators and the service's account are that by themselves; whether it lets in who does not sign in; its port |
| `SECURITY_HOST_SHARES`, every 6 h | Windows (2003 too): each share's list and its folder's, by SID. Linux: `/var/lib/nfs/etab` or the exports files, `testparm` | shared folder: `anyone writes`, `anyone reads`, `named accounts only` - what the share **and** the folder both let a group everybody is in, at the folder's root |
| `SECURITY_HOST_DEFENCES`, hourly | Windows: the firewall in force (`HNetCfg.FwPolicy2`), Defender, its Tamper Protection (2.11) and the services `HOST_AV_SERVICES` names, Remote Desktop, whom the firewall lets in to it (2.11) and its sign-in, SMB 1, signing. Linux: ufw, firewalld, nftables, the rules loaded, SELinux, AppArmor, auditd, fail2ban. `in_force=none` on one of the firewall's rows says that nothing at all is in force (2.11): no tool is on and no rule is loaded, read as root - iptables alone does not list what firewalld and nftables load. After how many wrong passwords an account of the host is locked and how short a password may be: `net accounts` on Windows, `pam_faillock` / `pam_pwquality` on Linux (2.11) | thing that guards the host, and whether it is on |
| `SECURITY_INSTANCE_DEFENCES`, hourly | SQL Server: authentication, login auditing, audits, forced encryption, endpoints, linked servers and credentials, proxies, TRUSTWORTHY and chaining, service accounts. Oracle, 8i too: the parameters that let somebody in or write down who came, database links, directories, packages everybody may run; from 12c audit policies and accounts on a shipped password. PostgreSQL: ssl, `password_encryption`, what is logged, each rule of `pg_hba.conf`, extensions that reach the host | way in, door out or thing written down, and its state |

- **Not read is not nought.** Windows tells a login without the right that *no events were found*, word for word as for a quiet log: the right is asked first. A host
  whose audit policy writes no failed logon down says that, and no zero. `pg_hba_file_rules` is a superuser's by default: without the right, one `rule` row
  says who grants it.
- **A name typed at a failed logon is stored only when an account has it.** People type their password into that field: the others are counted.
- **No password and no whole connection string**: a database link's or a linked server's user name, never what it logs on with; not the `options` of a `pg_hba` rule; a
  service's program without its arguments.
- On Linux most of it takes root or a passwordless sudo; what does not say so in a row.

### `PERFORMANCE_MEMORY_PARTS` - who holds the memory (2.11)

`PERFORMANCE_MEMORY_GAUGES` says how large the pool is. One object of a SQL Server 2008 R2 held 38 GB of 64 and took 680 MB more a day until the
next restart, and by the gauges nothing moved: the pool was at its target from the first day. This metric reads every three hours what
the engine says its memory is spent on, a row a part in MB, status always `LOGGING`; the table *Instance: where the memory is* of
[`server-metrics.html`](./06_reports_app.md) is made of it.

| Engine | Rows |
| --- | --- |
| SQL Server 2012+ | `data pages`, `free`, each type of `sys.dm_os_memory_clerks` with its pages and committed virtual memory, and `outside the memory clerks`: what the process holds in RAM beyond them (Windows alone) |
| SQL Server to 2008 R2 | the same; a clerk is its single and multi pages, the data pages and the free ones are Buffer Manager's counters |
| Oracle 10g R2+ | each component of the SGA (`v$sgastat`) and the processes' PGA by category (`v$process_memory`) |
| Oracle 8i - 9i | the same components, and the sessions' PGA in one row (`v$sesstat`) |
| PostgreSQL 10+ | `shared: <area>` (`pg_shmem_allocations`, 13+; `shared_buffers` from its setting before) and `processes: <type>`, the private memory of each kind of process |
| MySQL | none: not authored |

- **The parts add up**: on SQL Server to Total Server Memory, and what is under `min_part_mb` (1) is one row, `the rest`. `detail` names the largest kind of memory
  object inside a clerk (`MEMOBJ_INDEXSTATSMGR 1088 MB`), which is the word to search for.
- **`graders/memory_parts.py`** adds what one read cannot say, from this metric's own nine last reads: `rank`, `share_pct`, `holds` (what the part is, where the file knows it),
  `a_day_mb` - its size over the days since the restart - and `last_day_mb`, against the read nearest to a day ago of the same start; `new` where that one did not list it. The data
  pages, what is free and what an engine takes at its start have no `a_day_mb`. Its numbers are `collector_env` `RECENT_SECONDS`, `RECENT_TOLERANCE_SECONDS`, `MIN_UP_SECONDS`.
- **How it is read**: a cache fills in its first hours, then stands. A part whose last day is about its average day, week after week, gives nothing back.
- **PostgreSQL's processes** are read from `RssAnon` of `/proc/<pid>/status` with `pg_read_file()`: a superuser, or a login with `EXECUTE` on it and `pg_read_server_files`, on Linux.
  Any other login gets the shared memory, and a row that says why the processes are not there.

### `DATABASE_FILE_INVENTORY` - every physical file of an instance

A list, every six hours (`repeat_interval` 21600), status always `LOGGING`: whether a filegroup, a tablespace or a log is
filling is `STORAGE_DATA_FILE_SPACE`'s, `TABLESPACE_FREE_SPACE`'s and `LOG_FILE_SPACE`'s. The *Files* section of
[`server-metrics.html`](./06_reports_app.md) is made of it. `max_rows` is 5000, not 500: a list cut short says that a file is not there.

| Engine | Rows |
| --- | --- |
| SQL Server (all releases) | data, log, filestream and full-text files of every database, the system ones and tempdb among them |
| Oracle 12c+ / 10g - 11g / 8i - 9i | data, undo and temp files, redo and standby redo members, control files. 12c+ reads every container; 8i states no size of a control file |
| PostgreSQL 10+ | tablespaces, databases, `pg_wal` and the server's own log, as folders: a table lies in files of its own, which nobody sizes. A folder the login may not list keeps its row, without a size |
| MySQL 8.0+ | the system, undo, temporary and general tablespaces, a row a schema for the tables' own files, the redo log. Not the binary logs: no table lists them. Before 8.0 and on MariaDB none, and the catalogue says why |

The message is `kind=... | database=... | file=... | group=... | size_mb=... | used_mb=... | growth=... | max_mb=... | state=... |
read_only=... | path=...`: **` | ` between the facts and the path last**, because a file's name may hold a comma. `group` is the
filegroup, the tablespace or the redo group; `max_mb` a number, `none` (it may not grow) or `unlimited`. A fact the engine does not
state is left out, never 0.

**A database the login may not enter costs its own figures and no other's.** SQL Server's files are read from `sys.master_files`
first, and each database is then entered by itself for what is used (`used_unread=` says why one was not). `STORAGE_DATA_FILE_SPACE`
and `LOG_FILE_SPACE` enter only the databases the login may (`HAS_DBACCESS`) and name each other one in a row with no value,
`not_read=the login may not enter this database`: one `USE` of such a database is error 916, which ends the batch for all of them.

## OS Metrics

The OS metrics (`category: "os"`), the ones a reader meets most:

| Code | Rows it returns |
| --- | --- |
| `OS_INFO` | `os_name` (family/edition/version/build/architecture in the message), `hostname`, `timezone`, `last_boot_time` (+ `uptime_seconds`), `machine` (2.10): `virtual` or `physical` by what the firmware calls itself, with `hypervisor`, `manufacturer`, `model`, and under Hyper-V `vm_name` and `vm_host` - what the physical host calls this machine and what that host is called - where Hyper-V's data exchange service runs in it: on Windows always, on Linux with `hv_kvp_daemon`. No other hypervisor tells a guest either, and `names` says so. A running hypervisor is not asked for: a physical host with the Hyper-V role has one |
| `OS_CPU_USAGE` | `cpu_usage` % (+ model, sockets, cores, `cores_per_socket` and `logical_per_socket` counted socket by socket - a VM's sockets need not be alike - and logical_cpus), and `load_average` on Linux / `processor_queue_length` on Windows |
| `OS_MEMORY_USAGE` | `memory_usage` % of **physical** memory (+ total/used/available GB), and `swap_usage` / `pagefile_usage` (WARNING from 90 %; until 2.11 a Windows host with one page file was said to have none). On a host that runs SQL Server (`DBABRAIN_DB_TYPE` = sqlserver through `target_env`, or a `sqlservr` process) a `memory_usage` over its line is **LOGGING** (`sql_server_host=yes`, 2.1.0): SQL Server takes the memory it is given by design, and `OS_MEMORY_PRESSURE` grades a shortage |
| `OS_DISK_USAGE` | one row per mount/drive: used % (+ total/used/free GB, free %, filesystem, label), plus **host-wide** IO rows — `disk_read_kbps` / `disk_write_kbps` on both, `disk_iops` on Linux, `disk_queue_length` on Windows (see below, reported and not graded since 2.1.0). Linux reads local filesystems with one `df -l` and each network mount (nfs, cifs, sshfs ...) with its own `df` under `OS_DF_TIMEOUT_SECONDS` (5): a stale mount is its own UNKNOWN row (2.1.0) |
| `OS_NETWORK` | one row per interface: IP address (+ link, speed, bytes sent/received, errors, dropped). Since 2.1.0 errors are graded as a **share of the packets in the 1-second sample** - WARNING at `OS_NET_ERROR_WARN_PERCENT` (1) from `OS_NET_MIN_PACKETS` (100) - never the count since boot (`errors_since_boot`, `rx_packets_total` / `packets_total` in the message, ungraded); an interface with a device (Windows: a physical adapter) whose **link is down** is a row: WARNING when it is up and holds an address, LOGGING when it is a spare or switched off |
| `OS_PROCESS_TOP_CPU` | the share of the whole host's CPU, 0 to 100, taken between two reads: Windows one row per process, 1 s apart; Linux one row per process **name**, its processes together, `OS_SAMPLE_SECONDS` (2) apart, with the busiest one's pid. Linux read `ps`'s `%cpu` until 2.10.0: the average of a process's whole life, and of one CPU. A process not there at the first read is left out, so what the collectors themselves start is not ranked On Linux what no process of both reads took is a row of its own, `(came and went)` (2.11): a server that starts a process a connection stood at 0.6 % and took 40 %. |
| `OS_PROCESS_TOP_MEMORY` | one row per process name, ranked by resident memory; processes with the same name are summed (`process_count` in the message). On Linux what they share is counted once a name since 2.10.0 (`own_mb`, `shared_mb`; from `/proc/<pid>/status`, no root): 19 PostgreSQL processes over 8 GB of shared buffers read as 65 GB before. A kernel before 4.5 does not tell the two apart: the sum is given without a percentage, LOGGING. WARNING at `OS_PROCESS_MEMORY_WARN_PERCENT` (60) of RAM, except a database engine's process (`OS_DB_PROCESS_NAMES`: sqlservr, oracle, postgres, mysqld ...) - LOGGING, it holds memory by design (2.1.0) |
| `OS_CPU_COUNTERS` | cumulative, ungraded (`collect_only`): `host_busy_ms` / `host_idle_ms` since boot (Windows `GetSystemTimes`, Linux `/proc/stat` with iowait as idle), and `db_cpu_ms` for the database process - see below |
| `OS_SERVICE_STATUS` | one row per configured service (see `collector_env` below). Since 2.1.0 also **Linux `failed_units`** (every systemd unit in the failed state, WARNING from one, `system_state` from `systemctl is-system-running`, `OS_FAILED_UNITS_IGNORE` patterns left out) and **Windows `auto_services`** (automatic services not running, WARNING once the host has been up `OS_SERVICE_BOOT_GRACE_SECONDS` (600), LOGGING before; delayed-start and trigger-start services and `OS_AUTO_SERVICES_IGNORE` - Zabbix's list by default - left out; the 2003 `.vbs` has neither kind) |
| `OS_SERVICE_INVENTORY` | every **running** service, LOGGING only - for watching, never an alert (2.1.0). Windows: one row per `Win32_Service`, value = working set (MB) of its **process tree** - the service's process and every process it started, a child taken only when created after its parent - with the tree's CPU % (1-second delta over logical CPUs) and the process's own figures beside (`process_memory_mb`, `process_cpu_percent`, `largest_child`); a Dynamics 365 on-premises AOS runs its load as Service Fabric children (`AXService.exe`, 29 GB under `FabricHostSvc`'s 30 MB), which the process alone would miss. Linux: one row per running systemd unit from its cgroup (`MemoryCurrent`, `CPUUsageNSec` over one second), the main process where accounting is off (`read_from=main process`). One `services` row counts the rest and names the auto-start services not running (Windows) or the failed units (Linux). Hourly, about 150 rows a Windows host |
| `OS_CONTAINER_INVENTORY` | Linux only (2.10.0): every container under Docker or Podman, running or not - LOGGING, never an alert. One row `container:<name>`, its value the state, its message the image, health, start, how often the engine started it again, what the engine does when it stops, the memory limit and the published ports; the `containers` row says how many run, of how many. An engine that does not answer the login is `unreadable`, not none. `DOCKER_CONTAINER_STATS` reads the containers of registered databases; this names the ones nobody registered `network=host` where it shares the host's own network. Since 2.11 also the account it runs as, what it shares with the host, the capabilities it was given, and `on_the_host=root` with `through=`: it is privileged, the engine's own socket or a system folder of the host to write is mounted, or a capability comes to the same; not under an engine that is rootless or remaps its users. Its environment is never asked for A writable folder inside the host's system counts too (`/root/.ssh`, `/etc/cron.d`, `/usr/local/bin`), and a disk of the host as a device; `guards_off` names the kernel's guards it runs without; `runs_as` says who its first process is where the image names root and gives it up (2.11). |
| `OS_CPU_SATURATION` | Linux only (2.1.0) - the USE method's **saturation** for CPU, which `OS_CPU_USAGE` does not show. `run_queue`: runnable tasks (`/proc/stat` `procs_running`, less the reader) averaged over a 2-second sample, WARNING above `OS_RUN_QUEUE_WARN_PER_CPU` (2) a logical CPU; load average is not used, as it counts tasks blocked on disk. `cpu_steal`: % of CPU time the hypervisor gave another guest, WARNING at `OS_STEAL_WARN_PERCENT` (10). `cpu_iowait` and PSI `cpu_pressure` (some avg60, kernel 4.20+) are reported, not graded |
| `OS_MEMORY_PRESSURE` | Linux and Windows - memory **saturation and errors**. `swapping`: pages in + out a second (`/proc/vmstat`) over 2 s, WARNING at `OS_SWAP_WARN_PAGES_PER_SEC` (100). `oom_kills`: the OOM killer's kills in the last `OS_OOM_WINDOW_SECONDS` (3600, the interval) from `journalctl -k`, WARNING on any, the victims named; a login outside `systemd-journal` / `adm` gets an empty answer and exit 0 from journalctl, so an empty kernel log reads *cannot be read* (`n/a`), never *no kill*; the since-boot `oom_kill` counter in the message. `major_faults` and PSI `memory_pressure` not graded. **Windows** (raw `Win32_PerfRawData_PerfOS_Memory`, differenced over the counters' own clock): `swapping` is `Memory\Pages/sec` - hard faults, which count memory-mapped file reads too, so its limit is `OS_PAGES_WARN_PER_SEC` (1000), and since 2.2 it is a WARNING only while the page file holds memory (`Paging File(_Total)\% Usage` at `OS_PAGEFILE_WARN_PERCENT`, 5, or more): fast file reads with an empty page file are not swapping, and say so; `commit_charge` committed over the commit limit (RAM + page files), WARNING at `OS_COMMIT_WARN_PERCENT` (90) - at 100 every allocation fails; `low_memory_events`: Resource-Exhaustion-Detector event 2004 in the System log over `OS_OOM_WINDOW_SECONDS`, WARNING from one (Windows' OOM, the event names the biggest users); `available_mb` WARNING below `OS_AVAILABLE_MB_WARN` (256, 2.1.0); `low_memory`: the low-memory resource notification SQL Server itself obeys (`QueryMemoryResourceNotification`), CRITICAL while signalled (2.1.0, not on the 2003 `.vbs`); `free_system_ptes` WARNING below `OS_FREE_PTES_WARN` (5000) with the paged and non-paged pools in the message (2.1.0; a 32-bit host runs out of PTEs first). Linux: an unreadable kernel log with `/proc/vmstat` `oom_kill` = 0 is *no kill since boot* OK; with a non-zero counter the row is `n/a` LOGGING, never OK |
| `OS_DISK_LATENCY` | **Windows 2003 (WMI) only since 2.1.0:** on Linux and Windows over PowerShell the variants are `supported: false`, superseded by `OS_DISK_LATENCY_INTERVAL` (an instant metric an interval metric replaces is marked unused); a WMI host has no counters script. Linux and Windows - **await**, ms an I/O took, over a 2-second sample. Since 2.1.0 **reads and writes are graded apart**, each from `OS_DISK_MIN_IOS` (10) I/Os of its kind in the sample - one slow I/O on an idle disk is not a finding - WARNING at `OS_DISK_AWAIT_WARN_MS` (20), CRITICAL at `OS_DISK_AWAIT_CRITICAL_MS` (50) (Microsoft's SQL Server guidance: under 10-20 ms good, over 50 ms a problem); the value is the worse graded one (`graded_on`). Linux: whole disks (`sd*`, `nvme*n*`, `vd*`, `xvd*`) from `/proc/diskstats`, `r_await_ms`, `w_await_ms`, `iops`, `util_percent`, `avg_queue` and the since-boot `reads_total` / `read_ms_total` / `writes_total` / `write_ms_total` in the message. **Windows**: one row per volume from `Win32_PerfRawData_PerfDisk_LogicalDisk` (`_Total` and unlettered `HarddiskVolume*` left out) - `Avg. Disk sec/Read` and `/Write` are average timers, ms = (Δ timer / `Frequency_PerfTime`) / Δ `_Base` × 1000; the totals carry `timer_bits=32` (the ms totals wrap). A spot reading: grading over the interval waits for the engine (below) |
| `OS_TCP_HEALTH` | Linux and Windows - TCP **errors and saturation**. `tcp_retransmit`: `RetransSegs` as % of `OutSegs` over 2 s (`/proc/net/snmp`), WARNING at `OS_TCP_RETRANS_WARN_PERCENT` (5) from `OS_TCP_MIN_SEGMENTS` (200) sent. `tcp_listen_overflows`: connections dropped on a full accept queue in the sample (`/proc/net/netstat` `ListenOverflows`), WARNING on any, since boot in the message. `tcp_established` and `tcp_sockets` (in use, TIME_WAIT, orphaned) not graded. `conntrack_table`, where netfilter tracks connections (Docker, NAT, a firewall): `nf_conntrack_count` of `nf_conntrack_max` - full, the kernel drops every new connection's first packet with nothing but timeouts to show - WARNING at `OS_CONNTRACK_WARN_PERCENT` (80), CRITICAL at `OS_CONNTRACK_CRITICAL_PERCENT` (95), packets conntrack dropped in the sample (`/proc/net/stat/nf_conntrack`'s `drop`, hex per CPU) WARNING, since boot in the message - where the kernel has that file (Ubuntu's 6.x kernels do not: the message says the drops were not read, the fill is the signal); no row without the module. Read in the login's network namespace: a database in a container has its own. **Windows**: `tcp_retransmit` from the raw `Tcpip_TCPv4` and `TCPv6` counters together, same limits; `tcp_connection_failures` and `tcp_resets` in the sample and `tcp_established` not graded (no accept-queue counter) On a host with containers each row says that it is of the host's own network. |
| `OS_FILE_LIMITS` | Linux only - the limits a full disk is not. `<mount> inodes`: % used (`df -iP`), WARNING 85, CRITICAL 95 as `OS_DISK_USAGE` holds space; a filesystem that allocates inodes as it goes (btrfs, `IUse%` `-`) is left out. `file_handles`: allocated against `fs.file-max` (`/proc/sys/fs/file-nr`), WARNING 80, CRITICAL 90 |
| `OS_FILESYSTEM_HEALTH` | Linux and Windows (2.1.0) - **a filesystem that met errors it could not mend**, which `OS_DISK_USAGE` never shows. Linux: each block filesystem mounted (ext2/3/4, xfs, btrfs, jfs, f2fs, zfs; `/proc/mounts`, a mount point once; tmpfs, squashfs, overlay left out), value `rw` / `ro`: **`ro` CRITICAL** - ext4 and xfs turn read-only on an I/O or metadata error (`errors=remount-ro`) and every write of the database fails from then - unless the target's `collector_env` `OS_RO_MOUNTS_EXPECTED` names the mount point; ext4's `errors_count` since mkfs (`/sys/fs/ext4/<dev>/`, with the first and last error's time) WARNING on a writable one. Windows: each local volume (`Win32_Volume`, DriveType 3, answered on 2008 R2), value `dirty` / `clean`: the **NTFS dirty bit WARNING** - corruption NTFS could not mend online, chkdsk at the next boot. No block filesystem (a container) is one OK row. Linux since 2.1.0: a mount `/etc/fstab` asks for that is **not mounted** is a row `missing` - WARNING, CRITICAL when `OS_REQUIRED_MOUNTS` names it (noauto, swap and the kernel's own filesystems left out). Every 15 minutes |
| `OS_PATCH_AGE` | Linux and Windows (2.1.0) - **days since the host last installed an update**, graded on the age and not on what waits (updates are published daily: a graded count is WARNING on every host for ever). `last_patch`: Linux dpkg's newest `/var/lib/dpkg/info/*.list` or rpm's newest `INSTALLTIME`; Windows its Windows Update history (`QueryHistory`, read locally - the search for what waits fails over WinRM and takes minutes, so it is not made), installs that succeeded only, **Defender's daily definitions and Store apps left out** (counted, every host read 0 days), else `Get-HotFix`. WARNING at `OS_PATCH_WARN_DAYS` (45), CRITICAL at `OS_PATCH_CRITICAL_DAYS` (90), from `collector_env`. Debian / Ubuntu `pending_updates`: security and all updates waiting (update-notifier's `apt-check`, else `apt-get -s upgrade`) and the package lists' age, not graded. Every 6 hours. First runs: an estate Windows Server 2019 at build 17763.3532 (October 2022) read 1507 days |
| `OS_KERNEL_DB_SETTINGS` | Linux (2.1.0) - **the kernel memory settings every database vendor's Linux checklist reads** (Oracle's preinstall, PostgreSQL's *Managing Kernel Resources*, SQL Server on Linux): each wrong costs stalls or a killed postmaster with no error of its own. WARNING: transparent huge pages `enabled` or `defrag` = always (khugepaged and compaction stall the database's threads; never or madvise - Ubuntu's default - are right), `vm.overcommit_memory` = 1 (the OOM killer answers a shortage; PostgreSQL's docs ask 2), `vm.zone_reclaim_mode` not 0 (a NUMA node's cache dropped), huge pages reserved and none taken (`HugePages_Total` all free, none reserved: held for an SGA that started without them). Reported, not graded: `vm.swappiness`, `vm.dirty_ratio`, `vm.dirty_background_ratio` - each vendor advises its own, the defaults would read WARNING everywhere. RHEL 6's `redhat_transparent_hugepage` read too. **On a SQL Server host** (2.1.0: `OS_THP_ADVICE` = sqlserver, else `DBABRAIN_DB_TYPE` through `target_env`, else a `sqlservr` process) THP follows Microsoft's `mssql` TuneD profile - `always` / `madvise` OK, `never` LOGGING (whether to follow the profile is the operator's call) - and `vm.max_map_count` below `OS_MAX_MAP_COUNT_MIN` (262144) and `kernel.numa_balancing` = 1 on more than one NUMA node are WARNING. Every 6 hours |
| `OS_EVENTLOG_CRITICAL` | Graded by **what an event says, not how many there are**: `signal:storage`, `signal:filesystem`, `signal:hardware` and (Windows) `signal:service_crash` over `OS_EVENT_SIGNAL_WINDOW_SECONDS` (3600), value the count, WARNING from one, CRITICAL from `OS_EVENT_SIGNAL_CRITICAL_COUNT` (10). Windows by provider and id at Warning or worse (disk 7/11/51/153/157, storport 129/153, iScsiPrt 9/39/129, Ntfs 50/55/98/140, WHEA-Logger, Service Control Manager 7031/7034): an uncorrected WHEA error (Error / Critical) and a database service's crash (`OS_DB_SERVICE_WORDS`) are CRITICAL at once. **`signal:app_crash` is a program that ended on a fault, whoever started it** - a program a cluster agent runs is no Windows service, and `signal:service_crash` does not see it: Windows Application Error 1000 from the Application log, the `.vbs` the same; Linux the kernel's segfault / trap lines, `systemd-coredump` and systemd units whose main process died on a fault signal, one crash counted once. The row names up to five programs, on Windows with the module and the code: *crashed=app.exe in ucrtbase.dll c0000409 x19*. **What does not heal is held for a day**, not for the hour it was logged in: a bad block or a filesystem that found its own structure corrupt - Windows disk 7, Ntfs 55 / 98; the 2003 `.vbs` the same ids; Linux the kernel's medium errors and filesystem corruption - is read again over `OS_EVENT_LASTING_WINDOW_SECONDS` (86400), asked by id so no other event crowds it out, and **one is CRITICAL in every run while it is in that window**; those older than the hour are added to the value, and the message adds *Lasting: N event(s) in the last 86400s, ..., newest_at=... - CRITICAL while one is in that window* with what to do (Windows names the ids, `ids=disk/7 xN`). Linux reads it from the kernel lines of every boot the journal keeps (`_TRANSPORT=kernel`, not `-k`, which is this boot only): a disk that went bad yesterday is no better for a reboot; a journal kept in memory only has this boot alone. A timeout, a reset or a path failure is still told in its hour only. **A storage row names what the damaged disk holds**: Windows logs the disk (`\Device\Harddisk2\DR2`), so the row reads each `HarddiskN` its events name and asks the host at run time which lettered volumes that disk's partitions are (`Win32_DiskDrive` by `Index`, its `Win32_DiskPartition`, their `Win32_LogicalDisk`) - *disks: Harddisk2 = F:*; several volumes `F: + G:`, a disk with none *no lettered volume*, one the host no longer lists *not on this host now*, a read that failed *not read - <why>*. Linux names the kernel device's mount points the same way (`lsblk`). Linux from the kernel log (`journalctl -k -p 4`): I/O errors and SCSI / NVMe timeouts, EXT4 / XFS / BTRFS errors, machine checks and EDAC, hung tasks. The per-log rows (Windows one per log, Critical/Error; Linux `journal`, priority ≤ 3) are LOGGING context with their top ids. A Linux login that cannot read the journal gets one `journal` row `n/a` LOGGING *not read*, never *0 events OK*. At most `OS_EVENTLOG_MAX_EVENTS` (500) newest events — see below The lasting read is capped at `OS_EVENTLOG_MAX_EVENTS` (500) too: a capped one says so and how far back it goes (*at least: the newest 500 read, back to 2026-12-17T04:10:00Z*, 2.5) - it is not the count of the whole window. `unit=` is the program that wrote the line; until 2.11 it was the first word of what it said. |
| `OS_REBOOT_PENDING`, `OS_UPTIME` | as before Linux counts from the journal's first entry of this boot, less how long the host was up then (2.11; `/proc/uptime` without a journal): the wall clock less the up time moves with a clock that is set. `OS_INFO` too. |
| `OS_TIME_SYNC` | `time_sync`: the source (WARNING when free-running or w32tm fails), the stratum in the message. Windows since 2.1.0: `last_sync_age` hours since the last successful sync, WARNING above `OS_TIME_SYNC_MAX_AGE_HOURS` (24), and `time_service_events` (Time-Service warnings and errors over `OS_TIME_EVENT_WINDOW_SECONDS`, LOGGING). A 2003 host (`.vbs`) reads its source from the W32Time registry and says the last sync is *not read* - its w32tm has no `/query` `clock_steps` (2.11): how far, how often and when the clock was set in the last `OS_CLOCK_STEP_WINDOW_SECONDS` (86400), from the time service's own log (chrony, ntpd, timesyncd; Windows Kernel-General 1), steps under `OS_CLOCK_STEP_LEAST_SECONDS` (1) left out. Not graded: a clock set back once a day is right minutes later, and hourly reads met two of four. |
| `OS_CERTIFICATE_EXPIRY` | Windows only (2.1.0, metric 290, every 6 hours): `cert:<thumbprint>` for each certificate in `Cert:\LocalMachine\My` with a private key and Server Authentication, value days left, WARNING when expired or within `OS_CERT_WARN_DAYS` (30), LOGGING when a newer one of the same subject is valid and SQL Server does not name the old one; `sql:<instance>` for the certificate each SQL Server instance's `SuperSocketNetLib\Certificate` names - expired CRITICAL, soon WARNING, absent from the store WARNING. No WMI variant: a 2003 host has no `Cert:` drive |
| `OS_TCP_PORT_STATUS` | one row per configured port: `OPEN` / `LOOPBACK_ONLY` / `CLOSED` (see below) |

### The OS metrics (2.1.0): what is graded, and over the interval

The OS collectors follow Microsoft's, Zabbix's, Datadog's, node_exporter's and Brendan Gregg's practice: the event log by id, disk latency by read and by write at 20 / 50 ms, the disk
queue reported only, network errors in the sample, SQL Server's memory share LOGGING, THP by SQL Server's
own profile, an unreadable journal *not read*. New: failed units and stopped automatic services, fstab
mounts missing, a stale network mount, the time sync's age, Windows' low-memory signal and PTEs, server
certificates (`OS_CERTIFICATE_EXPIRY`), a container killed for memory or unhealthy
(`DOCKER_CONTAINER_STATS` `:oom_killed`, `:health`), and the 2003 `.vbs` twins.

**The interval is graded by store metrics (2.1.0).** The instant collectors above keep their
sample; a counters metric stores the since-boot totals every 15 minutes, read once with no wait, ungraded
(LOGGING), and a `store` metric grades two of its reads on the node (*Store reads*, below):

| What | Counters (stored by) | Delta | Graded by, at |
| --- | --- | --- | --- |
| CPU busy over the interval | `OS_CPU_COUNTERS` `host_busy_ms`, `host_idle_ms` | busy / (busy + idle) | `OS_CPU_BUSY_INTERVAL` (330), 85 / 95 % |
| Disk latency over the interval, per disk, read and write apart | `OS_DISK_COUNTERS` (340) `reads_total`, `read_ms_total`, `writes_total`, `write_ms_total` | Δms / ΔI/Os | `OS_DISK_LATENCY_INTERVAL` (341), 20 / 50 ms from 100 I/Os |
| Network errors, drops, utilisation, a lower speed | `OS_NETWORK_COUNTERS` (342) packet, error, drop, byte totals, `speed_mbps` | Δerrors / Δpackets; Δbytes / interval / speed | `OS_NETWORK_INTERVAL` (343), 1 % from 1,000 packets; 90 %; lower speed WARNING |
| OOM kills since the last read (Linux) | `OS_MEMORY_COUNTERS` (344) `oom_kill` (`/proc/vmstat`) | Δ | `OS_OOM_KILLS_INTERVAL` (345), WARNING from 1 (also where the journal cannot be read) |

### `SYSTEM_CPU_MEMORY` on SQL Server on Linux: its own share, and its own limit (0.34.0)

SQL Server on Linux sees the machine through SQLPAL, and two of its readings are of SQLPAL rather
than of the host:

| Reading | What it said | What the host said |
| --- | --- | --- |
| scheduler monitor `SystemIdle` | 0 on 4,047 of 4,047 samples on one instance (`CPU 100 pct`); 51 on the other | `/proc/stat`: the first host 16.7 % busy; the second's `OS_CPU_USAGE` 25 % |
| `dm_os_process_memory.physical_memory_in_use_kb` | 4.1 GB on both, the same figure for days | Total Server Memory 21.2 / 14.2 GB; `sqlservr` 22.3 GB in `ps` |
| `dm_os_sys_memory.total_physical_memory_kb` | 24 GB on the first | the engine's limit (`mssql-conf memory.memorylimitmb`); the host has about 64 GB |

The ring buffer's `ProcessUtilization` - SQL Server's own share - agreed with `/proc/stat`. So on
Linux (`@@VERSION LIKE '% on Linux%'`; `dm_os_host_info` does not exist before 2017 and the file
runs from 2012) the collector:

- grades the **SQL share** as the `cpu` row (the same 90 / 95 lines) and writes
  `system_cpu_used_pct=N/A, cpu_basis=sql_process, reason=system_idle_not_reported_on_linux`;
- reads what the engine holds from `dm_os_sys_info.committed_kb` - `sql_committed_mb` on every
  platform, `sql_memory_held_mb` the figure to trust (committed on Linux, the process figure on
  Windows, where the two agree within a few percent on every instance of the estate), with
  `sql_memory_basis`; `sql_physical_memory_in_use_mb` is still written as the DMV says;
- writes `memory_scope=sql_server_limit` and grades `sql_memory` and `system_memory` by their
  low-memory flags only: a percentage of the engine's own limit, which it fills by design, is not
  pressure. On Windows `memory_scope=host` and the grading is unchanged.

Tried with `collect --test-run` on the two Linux instances (both 2025) and three Windows ones (2022,
2019 and 2017); the estate's one 2012 instance did not answer from the master. The
server page and the inventory read the new fields (`docs/06`).

### `OS_CPU_COUNTERS`: the host's CPU, and the database process's, as totals

`OS_CPU_USAGE` is three one-second samples once an hour - right for "is it busy now", no use for
"how busy was the last hour". These are the kernel's own totals, so the report differences two
collections like any counter (`workload._build_cpu`). It is also the only CPU PostgreSQL has: the
engine keeps no CPU total of its own.

Which process is the database is the hard part, and the script never guesses:

- **Windows, SQL Server**: the process listening on the target's port (`Get-NetTCPConnection`,
  else `netstat -ano`) when it is `sqlservr.exe`. By port, not by service name: a failover cluster's
  inventory names the network name, and a passive node runs no sqlservr at all. PostgreSQL on
  Windows is not counted - an exited backend takes its time with it.
- **Linux**: the container's init when the target names `container_name` (`docker inspect`), else
  the one root `sqlservr` / `postgres` process on the host, else the one outside a container when
  the target is not in one, else the one whose command line names the port. Its tree is summed with
  each process's reaped-children time, so a backend that exits moves its CPU into the postmaster's
  total and the sum never falls while the postmaster lives.

When none of that settles it, `db_cpu_ms` is left out and `db_process` says why - *2 sqlservr
processes on this host and all are in containers - set container_name on the target* was the
answer on a host whose inventory named no container. The message carries `counters_since` (boot)
and `process_since` (the process's start) separately, so a service restart costs the process's pair
and not the host's.

The script needs to know which database is on the host, which no other OS collector does, so the
metric declares it: `"target_env": ["DBABRAIN_DB_TYPE", "DBABRAIN_DB_PORT", "DBABRAIN_DB_CONTAINER"]`.
`_collector_env` hands those - and only to a metric that declares them - from the target, and the
loader refuses any other name (`definitions.TARGET_ENV_NAMES`): the credential is on the same object.

### `OS_TCP_PORT_STATUS`: which address the probe knocks on

The check tested `127.0.0.1` and nothing else, which cannot separate two different worlds:
nothing is listening, and something is listening but bound to the address clients actually use.
Both read `CLOSED`, and only the first is an outage. The reverse blind spot was there too — a
service bound to loopback is reachable by the probe and by nobody else, and that read `OPEN`.

So the probe asks the host address first and uses loopback to *explain* a failure rather than to
produce one:

| Host address | Loopback | Value | Status | Means |
| --- | --- | --- | --- | --- |
| open | — | `OPEN` | OK | clients can reach it |
| closed | open | `LOOPBACK_ONLY` | WARNING | serving, but not where clients knock — a bind-address problem |
| closed | closed | `CLOSED` | CRITICAL | nothing is listening |

`LOOPBACK_ONLY` is deliberately not CRITICAL: a service bound to loopback on purpose (a local
agent, a tunnelled port) is configured that way, not broken.

The host address comes from **`DBABRAIN_TARGET_HOST`**, injected into every cmd collector from
`cmd_access.host` (falling back to `ip`) — the address the collector itself already reached the
host on. A script never restates what the inventory records, and never guesses from the host's own
NICs, which picks the wrong one on a multi-homed box. A target that means something else by it —
clients arriving on a VIP — can set it in `collector_env`, which wins.

**Entry syntax: `[host:]port[/scheme]`**, scheme being `tcp` (default), `tls`, or `https`.

TCP says a socket accepted the connection, not that the listener is serving: an AOS that accepts
on 443 and answers 503 to everything is indistinguishable from a healthy one at that layer.
`443/https` adds a TLS handshake (reporting `cert_expires`) and one GET; `443/tls` stops after the
handshake. Any HTTP status proves it is serving — a 302 to a sign-in page or a 401 is a working
front door — so only 5xx counts as a failure.

**`/https` needs an endpoint whose root path answers.** All four ERP AOS nodes return **HTTP 500
on `/`** — that is the D365 F&O AOS's baseline behaviour, not an outage, and configuring `443/https`
against them produced four permanent WARNINGs on the first collection. They run `443/tls` instead:
the handshake proves the listener is serving TLS without assuming anything about routing. Use
`/https` only where a root request is known to answer, or against a real health path.

**A database's port** (2.10): PostgreSQL and MySQL do not speak TLS at once, a client asks for it inside their own protocol first. A `/tls` port that does not answer
TLS is asked that way, and its message says `asked_as=postgres` or `asked_as=mysql`; a PostgreSQL whose TLS is off is *not a TLS port*. SQL Server's own way is not spoken. A web
server that serves by name (SNI) closes on an address: state it as `name:443/tls`. On Windows TLS 1.0 to 1.2 are offered, and 1.3 where the system has it.

**The certificate the listener serves is graded** (2.1.0): a `/tls` or `/https` probe compares its end date with today - expired, or within `OS_CERT_WARN_DAYS` (30, `collector_env`), WARNING with `cert_days_left=` or `cert_expired N days ago` in the message. It is the certificate a client is handed, not what a store holds, and "certificate expired" takes every TLS client of the endpoint down on one day. WARNING like the rest of the deeper probe. The four ERP AOS nodes read 35054 days on the first run.

**A deep-probe failure is WARNING, never CRITICAL**, and the row stays `OPEN`: the socket *is*
open, so the finding is "open but not serving". TLS and HTTP bring their own ways to fail that
have nothing to do with the service being down (client certificates, SNI, a proxy in the path, a
protocol floor the host does not offer), and TCP is the signal this metric has always been right
about. Raise it once a given endpoint has proven the probe is reliable against it.

The cadence is 900s: a front door's outage lasts until the next collection, so the collection interval *is* the detection latency.

### `OS_DISK_USAGE`: drive rows vs host-wide IO rows

The metric mixes two kinds of row, and reading one as the other is the mistake to avoid:

- **Per drive/mount** — `C:`, `D:`, `/`, `/var`. `metric_value` is used %; the message carries
  the GB figures. These are the rows the reports treat as disks.
- **Host-wide IO** — `disk_read_kbps`, `disk_write_kbps`, `disk_iops`, `disk_queue_length`,
  and on Windows `disk_perf_counters`, the note that they could not be read (below).
  These are **not** mount points. Every page builder filters them out by item name, from the
  one list in `server_series` (`OS_DISK_NOT_A_VOLUME_ITEMS`); a reader that does not would list
  a drive called `disk_read_kbps` whose "free space" is a throughput number.

**On Windows the IO rows never cost the drive rows.** The drives come from
`[System.IO.DriveInfo]` in milliseconds; the IO rows from two reads of
`Win32_PerfRawData_PerfDisk_PhysicalDisk` a second apart, and the first read after the WMI
performance provider has gone idle loads it again - 41 s on one host, 72 s on a workstation,
against the metric's 30 s timeout. Unbounded, the whole script was killed and the drive rows went
with it on every run. The reads now run to a budget (`$PerfBudgetSeconds = 22` from the start of
the script, each read getting what is left), and one that runs out leaves a
`disk_perf_counters = TIMEOUT` row at `LOGGING` beside the drives. A class missing from the
host's counter registry is `disk_perf_counters = NOT_REGISTERED` (repaired with `lodctr /R`).
Neither is a disk fault, and neither is shown on a tile: Storage activity reads
`not collected` when only the note is there.

**`disk_queue_length` is a sum over every physical disk, not one disk.** It comes from the
Windows `PhysicalDisk` `_Total` instance (`Win32_PerfRawData_PerfDisk_PhysicalDisk`), so on a
host with four disks it is the four queues added together. Two consequences:

- A fixed threshold cannot be right for every host — 16 outstanding requests is unremarkable on
  an eight-disk array and a stalled host on a single disk. The collector therefore scales the
  threshold by the physical-disk count: **WARN at 2 × disks, CRITICAL at 4 × disks** (the usual
  "~2 outstanding requests per disk" rule of thumb).
- The message states the scope explicitly, so an alert is readable on its own:
  `physical_disks`, `avg_per_disk`, `warn_at`, `critical_at`, and a `Per disk: <instance>=<queue>`
  breakdown naming the busiest disk first.

Note **physical** disks, not volumes: `C:` and `D:` often share one spindle, in which case they
appear as a single instance (`0 C: D:`) and `physical_disks=1`.

The value is one **instantaneous** sample taken once per collection interval (hourly by
default), not an average over the interval — a single high reading is a spike, not a trend. Since
2.1.0 (audit 20261211, Windows (d) 2) the row is therefore **reported, not graded**: LOGGING at or
above `warn_at`, OK below, `graded=no (OS_DISK_LATENCY grades)` in the message. `OS_DISK_LATENCY`'s
read and write await say whether the disk keeps up; the queue is the history chart's.

`OS_TOP_PROCESSES` is **retired** (`active: false`): it returned a single row whose `metric_value` was a JSON blob, which cannot be queried, thresholded, or reported per process. `OS_PROCESS_TOP_CPU` and `OS_PROCESS_TOP_MEMORY` replace it. Its history stays in `metric_results`.

These are `collector_type: "cmd"` metrics. Each has two variants, some a third (below) — `windows_powershell` (`.ps1`) and `linux_bash` (`.sh`) — selected by `target.platform`. Scripts live under `dbabrain/metrics/collectors/os/windows/` and `dbabrain/metrics/collectors/os/linux/`.

**A Windows host reached over WMI** (`cmd_access.method: "wmi"` - Windows Server 2003, the hosts of an Oracle 8i) has no PowerShell. Fifteen metrics carry a third variant, `windows_wmi_vbscript`, with `"method": "wmi"`: `OS_CPU_USAGE`, `OS_MEMORY_USAGE`, `OS_DISK_USAGE`, `OS_SERVICE_STATUS`, `OS_REBOOT_PENDING`, `OS_UPTIME`, `OS_INFO`, `OS_CLOCK`, `OS_TIME_SYNC`, `OS_NETWORK`, `OS_EVENTLOG_CRITICAL` (`Win32_NTLogEvent`, EventType warning / error), `OS_MEMORY_PRESSURE` (no `low_memory`: VBScript cannot ask the notification), `OS_DISK_LATENCY`, `OS_FILESYSTEM_HEALTH` and `HOST_RESTART` (EventLog 6005 / 6006 / 6008, USER32 1074), in `dbabrain/metrics/collectors/os/windows_wmi/*.vbs` - VBScript run by `cscript` on the host, reading WMI locally, printing the same rows, items and thresholds as the `.ps1`. A variant's `method` decides who runs it: a target reached over WMI runs only `method: wmi` variants and **skips** a metric that has none ("no WMI variant" - not applicable, not a failure every cycle); every other target never runs them. A `.vbs` file is refused by the catalog unless its variant says `method: wmi`. Two things the `.vbs` files learned on the hosts: name the WQL columns (`SELECT * FROM Win32_Processor` took 16 s on a 16-CPU 2003 guest, `SELECT Name` milliseconds), and a property 2003 lacks (`NumberOfCores` without KB932370, `OSArchitecture`, `DNSHostName`) fails the whole query, so it is asked apart and left out of the row when absent.

**A metric written for one OS** (`OS_CPU_SATURATION` and `OS_FILE_LIMITS` - Windows' run queue is `OS_CPU_USAGE`'s `processor_queue_length`, and NTFS has no inode table) has variants for that platform only. A host of the other platform **skips** it, `no windows variant: this metric reads linux hosts only` - not applicable, as a WMI host skips a metric with no VBScript, rather than an error on every Windows host every cycle. No `cmd` metric has a top-level `path` to fall back on, so the skip never hides a script that would have run.

**Target requirements:**

- `platform` must be set to `"windows"` or `"linux"` on the target.
- `cmd_access.enabled: true` and a valid `method` must be configured.
- A target with **no database** (`db_type: null`) runs only these cmd collectors: no SQL variant matches an empty db_type, so no database collector is dispatched to it.

**Per-target collector input (`collector_env`)**

Written with `python -m dbabrain.common.cli metric-env '{"server_id": ..., "env": {NAME: value}}'` (a value of `null` removes NAME; `metric_code` writes the metric's own block). The folder a PostgreSQL base backup is read from is one of these, `PG_BACKUP_DIR`, and the metrics app's own: it does not read `restore_config.json` - backup and metrics are separate apps and never read each other's configuration. A target that states none is read at the default folder, and its FULL reads never backed up.

A cmd script reads its inputs from environment variables. They are declared per target in `db_instances.json` and injected into the script before it runs (as `$env:NAME = '...'` for PowerShell, `export NAME='...'` for bash), so the same script serves every host:

```json
"metrics": {
  "enabled": true,
  "collector_env": { "OS_TOP_N": "5", "OS_EVENTLOG_HOURS": "24", "OS_TCP_PORTS": "2712" },
  "metric_overrides": {
    "OS_SERVICE_STATUS": {
      "collector_env": { "OS_SERVICE_NAMES": "*Dynamics AX Object Server*,W32Time" }
    }
  }
}
```

`DBABRAIN_TARGET_HOST` is added to every cmd collector's environment automatically, from
`cmd_access.host` (falling back to `ip`) — see `OS_TCP_PORT_STATUS` above. It is the only injected
value; everything else is declared. Listing it in `collector_env` overrides it.

`metrics.collector_env` applies to every cmd metric on that target; `metric_overrides.<CODE>.collector_env` applies to one metric and wins on conflict. `OS_SERVICE_NAMES` accepts a service name, a display name, or a wildcard pattern (each match becomes its own row). Values come from the target config only — a key that looks like a secret (`password`, `token`, `key`, …) is rejected, so nothing sensitive can reach a script, a metric payload, or a log line.

**Secrets a script genuinely needs (`env_secrets`)**

A few collectors cannot work without a credential. `ORACLE_RESTORE_VALIDATION` is the case that
forced this: the RMAN backups are written with `SET ENCRYPTION ON IDENTIFIED BY ... ONLY`, so
`restore database validate` without the passphrase fails with `ORA-19913 unable to decrypt backup`
about three seconds in — and the metric reported CRITICAL on a database whose backups were
provably restorable.

`env_secrets` maps an env var to a **ref** in the encrypted store; only the ref is ever written to
config. Same field name and same contract as `restore_config.json`, so one concept covers both apps:

```json
"metrics": {
  "enabled": true,
  "env_secrets": { "BACKUP_ENCRYPTION_PASSWORD": "TOKEN_203_0_113_188_BACKUP_ENC" }
}
```

It is accepted target-wide and under `metric_overrides.<CODE>`, the per-metric block winning. A ref
that is not in the store raises rather than running the script with an empty value — a validation
that silently skips decryption is the false CRITICAL this feature exists to end. The collection run
needs the store key (`--key-base64`, or `DBABRAIN_SECRET_KEY`, which the daemon already forwards).

**Execution paths:**

| Method | Platform | What runs |
| --- | --- | --- |
| `local` | windows | `powershell.exe -File <script>.ps1` on the collector machine |
| `local` | linux | `bash <script>.sh` on the collector machine |
| `ssh` | windows | SSH to target (OpenSSH Server); the script is written over SFTP to a private file in the login's home and run with `powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File`, then removed |
| `ssh` | linux | SSH to target; the script is written over SFTP to a private file in the login's home and run as `bash <file> < /dev/null`, then removed |
| `winrm` | windows | **Legacy.** `pypsrp` if installed; otherwise `Invoke-Command` via local `powershell.exe`. Prefer `ssh`. |
| `wmi` | windows | DCOM, for a host with no PowerShell: the `.vbs` runs under `cscript`. |

**SSH transport (primary for Windows and Linux remote targets):** Uses `paramiko` (listed in `requirements.txt`). Supports `auth_type: password` or `auth_type: key`, and the target must state which: an SSH `cmd_access` with no `auth_type` fails its host metrics, naming the field (rules R50, `lib/stated_facts.py`). Since 0.25.0 the script travels as a file, never inline: it is written to `.dbabrain_script_<uuid>.ps1` / `.sh` in the login's home, run with stdin closed, and removed (`common/remote_exec.py`) - a bash script on stdin was read by any command in it that reads stdin, and `-EncodedCommand` ran out of command line past ~8 KB. SSH requires OpenSSH Server on Windows targets; see the setup subsections below.

**WinRM dependency (legacy):** `pypsrp` is retained in `requirements.txt` for existing WinRM targets. If it is not installed, `execute_winrm` falls back to a native `powershell.exe -EncodedCommand` wrapper that calls `Invoke-Command`. This fallback is Windows-only. Migrate Windows targets to `method: ssh` where possible.

**Script output contract:** Each script must output a JSON array of objects with `metric_item`, `metric_value`, `metric_unit`, `status`, and `message` fields. On error, scripts should catch the exception and output a single row with `status: "UNKNOWN"` rather than exiting non-zero. `status` is one of the stored six (below) or `UNKNOWN`; the scripts print `WARNING`, never `WARN`.

### One status vocabulary, held by the store (2.1.0)

A result is stored as `OK`, `LOGGING`, `WARNING`, `CRITICAL`, `ERROR` or `NO_DATA` (`dbabrain.lib.metric_status`) - the six a metric's `connection_error_severity` / `execution_error_severity` and a `severity_map` name.

- `WARN` a collector prints is stored as `WARNING` (the scripts print `WARNING` since; `tests/metrics/test_a_metric_result_is_stored_in_one_status_vocabulary.py` fails a script that prints `WARN`).
- `UNKNOWN` - a script that caught its own failure - is a failed collection, not a reading: stored as the metric's `execution_error_severity` (`OS_SERVICE_INVENTORY`'s `LOGGING`, most metrics' `WARNING`) and filed by its message as the monitoring failing (`error_type`), exactly as when the engine catches the failure itself.
- Any other word is stored as `ERROR`, the message saying which word it was: a row is never dropped and never written as it came.
- **The store holds it:** `metric_results.status` is `NOT NULL` with the CHECK `ck_metric_results_status` (`MetricStore` schema version 5). A new table has it from its `CREATE TABLE`; an existing PostgreSQL table is brought to it by `hold_results_to_the_stored_statuses` - since 2.3 a table still holding an old word stops the start, and the operator rewrites them with `db.cli metric-statuses --apply` (`docs/01_runtime_store.md`).
- **The archive keeps its history** as written (`WARN`, `UNKNOWN`): it has no index on `status` to rewrite it by and nothing updates its rows; every row it gains from now comes from the live table, already held. The readers' aliases (`WARN`, `UNKNOWN` read as a warning) stay for it.

**A NULL `metric_value` means nothing was measured, never zero.** It is on the rows the engine writes itself - `SQL returned no rows.` (an empty answer where that is fine), `Connection failed` / `SQL execution failed` (the collection failed, at the metric's severity), `Collector returned no rows.` (`NO_DATA`) - and readings without a number (no backup found, so no age). The item is NULL on the same engine rows; the pages read it as `__collector__` (`health_model.COLLECTOR_ITEM`). A value may be text where the reading is a state (`ONLINE`, `LOG_BACKUP`, `D:\`).

### Windows — Enable OpenSSH Server

Run these commands in an **elevated PowerShell on the target server**:

```powershell
# Install (Windows 10 / Server 2019 and later)
Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Start-Service sshd
Set-Service -Name sshd -StartupType Automatic

# Firewall — verify or add rule
Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue
New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -DisplayName 'OpenSSH Server (sshd)' `
    -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22

# Set default shell to PowerShell 5 (built-in)
New-ItemProperty -Path 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell `
    -Value 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' -PropertyType String -Force
# Or PowerShell 7 if installed: -Value 'C:\Program Files\PowerShell\7\pwsh.exe'
```

Password auth is enabled by default (`C:\ProgramData\ssh\sshd_config`). For key-based auth:

```powershell
$pubKey = Get-Content "$env:USERPROFILE\.ssh\id_ed25519.pub"
$authorizedKeysPath = "C:\ProgramData\ssh\administrators_authorized_keys"
Add-Content -Path $authorizedKeysPath -Value $pubKey
icacls $authorizedKeysPath /inheritance:r /grant "Administrators:F" /grant "SYSTEM:F"
```

### Linux / Ubuntu — Enable SSH

```bash
sudo apt update && sudo apt install -y openssh-server
sudo systemctl enable ssh && sudo systemctl start ssh
sudo ufw allow 22/tcp   # if UFW is active
```

Key-based auth: `ssh-keygen -t ed25519 && ssh-copy-id user@target-host`

### Target `cmd_access` Config

`cmd_access` fields in `data/db_instances.json`:

| Field | Required | Default | Description |
| --- | --- | --- | --- |
| `enabled` | no | `true` | `false` switches the host's collection off. |
| `method` | yes | — | `ssh` (primary) \| `local` \| `winrm` (legacy) \| `wmi` (a host with no PowerShell) |
| `host` | no | target `ip` | Hostname or IP for SSH. |
| `port` | no | `22` (ssh), `5985` (winrm) | Port number; WMI is always 135. |
| `shell` | no | inferred from `platform` | `powershell` or `bash`. |
| `shell_version` | no | not stated | The version of that shell on the host, dotted numbers (`3.0`, `5.1`); needs `shell`. A script stating a higher minimum (PowerShell's `#Requires -Version`) is refused before it is shipped - `lib.cmd_access.script_refusal`, read by the backup request. Not stated is never refused. |
| `auth_type` | yes (ssh) | — | `password` or `key`. Stated, never defaulted (rules R50): an SSH target without it fails its host metrics. |
| `key_file` | no | — | Private key path (key auth). Omit to use SSH agent / default key. |
| `credential_name` | cond. | — | Entry in `users.json` (`remote_credentials`). Required for `auth_type=password` and WinRM. |
| `run_as` | no | `login` | As whom the host's **metrics** are read (2.10.0): `login`, the account that signs in; `root` (Linux over ssh), through `sudo`; `administrator` (Windows), the login itself. See below. A backup, a restore and `run-cmd` do not read it. |

Example — Windows target with password auth (192.0.2.250):

```json
{
  "platform": "windows",
  "cmd_access": {
    "enabled": true,
    "method": "ssh",
    "host": "192.0.2.250",
    "port": 22,
    "shell": "powershell",
    "auth_type": "password",
    "credential_name": "remote_2.250_svc_backup"
  }
}
```

Example — Linux target with key auth:

```json
{
  "platform": "linux",
  "cmd_access": {
    "enabled": true,
    "method": "ssh",
    "host": "192.0.2.111",
    "port": 22,
    "shell": "bash",
    "auth_type": "key",
    "credential_name": "remote_2.111_dbops"
  }
}
```

### Manual Test Commands

Test SSH connectivity before running metrics:

```bash
# Windows (192.0.2.250)
ssh svc_backup@192.0.2.250 "hostname"
ssh svc_backup@192.0.2.250 "powershell -NoProfile -Command \"Get-Date\""
ssh svc_backup@192.0.2.250 "powershell -NoProfile -Command \"Get-CimInstance Win32_OperatingSystem\""

# Ubuntu / Linux
ssh user@host "hostname"
ssh user@host "uptime"
ssh user@host "df -h"
```

Run a single OS metric via the CLI:

```powershell
# Dry run — confirms target and metric are active without executing
python -m dbabrain.metrics.cli --config config.json collect --dry-run --target-ip 192.0.2.250 --metric-code OS_CPU_USAGE

# Live collection — writes the result to the runtime store
python -m dbabrain.metrics.cli --config config.json collect --target-ip 192.0.2.250 --metric-code OS_CPU_USAGE --force
python -m dbabrain.metrics.cli --config config.json latest --limit 10
```

### Troubleshooting OS SSH Metrics

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `SSH authentication failed` | Wrong username/password or key not authorized | Verify `credential_name`, check `users.json` (`remote_credentials`), test `ssh user@host` manually |
| `SSH connection to host:22 failed` | Port 22 closed or sshd not running | `Get-Service sshd` on target; check firewall rule |
| `SSH command timed out` | Slow network or slow command | Increase `time_window.timeout` in `metric_definitions.json` |
| `Command stdout is not valid JSON` | PowerShell error instead of JSON output | SSH to target and run the PowerShell command manually to see the raw error |
| `cmd_access.credential_name is required` | `auth_type=password` but `credential_name` missing | Add a `credential_name` entry in `users.json` (`remote_credentials`) |
| WinRM failing on other hosts | Host not yet migrated to SSH | Change `method` to `ssh` and enable OpenSSH Server on that host |

## Scheduling — `repeat_interval` vs `retry_interval`

Each metric's `time_window` drives when it is due, the same way `app_commands.json` does:

- **`repeat_interval`** — after a **successful** collection, the metric is due again this many seconds later, counted from `metric_results.collected_at`, which is stamped **before** the collector runs. So it is the previous collection's *start*, the same anchor every other app uses — see [`configuration.md` §5](./configuration.md).
- **`retry_interval`** (default **600s**) — after a **failed** collection (the most recent attempt produced only errors, or the metric never succeeded), the metric may be due again **sooner** than `repeat_interval`: set it lower to retry a failure faster than the normal schedule.
  **It cannot make a failure wait longer.** The shared rule checks "still running", then "`repeat_interval` elapsed", then "failed" ([`lib/time_window.py` `explain_due`](../dbabrain/lib/time_window.py)), so a failed metric is due the moment its repeat interval elapses whatever `retry_interval` says — and the 600s default therefore does nothing at all for the many metrics whose interval is shorter than 600s. `tests/backup_restore/test_repeat_interval_is_measured_from_start.py` pins both directions.

Both are per-metric and optional in `data/metric_definitions.json`'s `time_window`; omit `retry_interval` to use the 600s default. "Failed" is judged from `metric_results`: the last collection is a failure when the newest row is newer than the last non-error row for that `(target, metric_code)`.

### A metric's interval is a floor, not a promise — the pass has to reach it

`repeat_interval` only says when a metric *becomes* due. It is collected when the pass gets to it,
so the real cadence is the interval **plus** however long the pass takes to come round again.

The pass therefore groups work into **batches by `(server_id, category)` running in parallel**, capped
by `collection.max_parallel_servers` in `data/metric_definitions.json` - and by
`collection.batch_workers`, the `metric-batch` processes the pass keeps for them
([above](#a-pass-keeps-a-few-metric-batch-processes)):

```json
"collection": { "max_parallel_servers": 16, "batch_workers": 16, "batch_worker_max_batches": 200,
                "batch_worker_leave_seconds": 5, "collect_process_seconds": 60,
                  "refused_login_sign_ins": 3 }
```

A metric's `category` (`availability`, `performance`, `capacity`, `os`, `maintenance`, ...) forms its
batch group. Due metrics of one category on one server run sequentially in a single batch, while
different categories—on the same server or across different servers—run concurrently and never wait
for each other.

Why it matters: in one queue over every target, a slow call to one server keeps every other server's locks from
being sampled, and a daily metric that reads for a quarter of an hour keeps `INSTANCE_STATUS` from every one of
them. A slow batch holds only its own category of its own server. A server may get one session per category at a
time - the price of that, and the reason the unit is the category and not the metric.

Set `max_parallel_servers` to `1` to run all batches sequentially; a missing or malformed `collection`
block also defaults to 1. `batch_workers`, `batch_worker_max_batches`, `batch_worker_leave_seconds` and
`collect_process_seconds` have no default: a pass with a batch to run fails by the field's name until all are stated.

#### Batch claiming and `run_mode: async`

The metric collection app command `APP-METRICS` runs under `run_mode: async` (with `repeat_interval: 1`
and `max_parallel: 4`). An async command must refuse its own duplicate work. Batches prevent concurrent
overlap using non-waiting file locks:

1. **Batch Claiming:** Before executing a batch, the worker acquires an exclusive non-waiting lock at
   `runtime/metric_claims/<server>__<category>.lock` via `FileLock(..., wait=False)`. If another pass
   already holds the claim, the batch is skipped, logged as `SKIP claimed`, and recorded in
   `skipped_claimed_count`. The lock is released as soon as the batch finishes, or automatically by the
   OS if a worker process terminates.
   **The other node sees the claim too** (2.10): the batch is claimed in the store as well, by a session lock of PostgreSQL
   (`db/batch_claims.py`, `pg_try_advisory_lock`) on one connection the pass keeps while it runs. Nothing is written, and a pass that dies
   lets go of its claims. A store in SQLite is one node's and takes none. A pooler in transaction mode between dbabrain and its store would
   break it, as it breaks the schema's lock. With `beside_another_node: true` on `APP-METRICS` the node that takes the lease collects at once;
   until 2.10 it waited for the old node's last pass to end.
2. **Post-Claim Re-check:** Because a batch may have been planned while a previous pass was still finishing
   those same metrics, acquiring the claim is followed immediately by a re-check of `latest_result_times`
   for that batch's pairs. Any metric collected in the interim is dropped before querying the target.

#### Single due check and lightweight idle passes

The store has no connection pool: opening connections naively per metric check would produce ~1,600
new PostgreSQL connections per pass for ~800 target/metric pairs. The pass therefore plans first:

- **Single CTE Query:** A single `latest_result_times` call checks all candidate pairs in chunks of 200
  over a single store connection using a CTE:
  `WITH p(target_id, metric_code) AS (VALUES (?, ?), ...)`.
  Correlated scalar subqueries use the existing `(target_id, metric_code, collected_at DESC)` index to
  return the latest collection time and latest successful collection time in one round trip.
- **Zero Overhead Idle Pass:** If no metrics are due, the pass exits immediately with `run_id: None`
  without calling `archive_old_results`, `start_run`, `finish_run`, or `rebuild_target_health`. At an
  async repeat interval of 1 second, empty passes cost exactly one store connection and insert no rows.
- **Bounded Health Rebuilding:** When collections do run, `rebuild_target_health(run_id=run_id, since=started_at)`
  applies `collected_at >= ?` so the scan is bounded by the `collected_at` index, preventing a full
  table scan over ~15.2 million rows in `metric_results` (which lacks an index on `run_id`).
- **Deterministic Summaries:** Tallies and summaries are merged in original plan order rather than worker
  completion order, preserving deterministic log output.
- **Quiet scheduled passes:** a scheduled pass counts the metrics it leaves out (unsupported,
  disabled, outside their window, interval not elapsed, batch claimed) and prints no line for each -
  ~800 pairs a pass, a pass a second, into `metrics_runtime.log`. A pass that ran nothing prints
  nothing at all, as an idle `APP-SQL_TASKS` run does. A pass run by hand with `--dry-run`,
  `--test-run`, `--target-id` or `--metric-code` still prints every skip and its reason, and the
  summary. `--test-run` runs its batches one at a time, so one metric's rows stay together.

### Every collection says how long it took (0.30.0)

`metric_results.execution_time` is the collection's wall time in seconds, on SQL metrics too: the
connect, the statement and the close, as `metric-batch` timed the item (a script states its own,
the remote run alone). Until 0.30.0 a SQL row carried none, so INSTANCE_STATUS - every 30 s on
every instance - said whether a server answered and never how fast. Its times are the connection
probe of the server page's latency section (`docs/06_reports_app.md`): a real p50 / p95 / p99 of
connect plus one query, recorded and never graded. A failed collection keeps no time on its row.

### A metric's `timeout` is enforced by wall clock

`time_window.timeout` bounds a single metric's collection on every transport. The WinRM path needed
a guard of its own: none of pypsrp's timeouts bound how long a *command* runs
(`connection_timeout`/`read_timeout` bound one HTTP round trip, `operation_timeout` one WSMan
Receive), so `execute_ps` polls for as long as the remote script keeps going — which is how a
metric declaring `timeout: 60` ran for 490 seconds. The call now runs in a daemon thread that is
abandoned on timeout and reported as `RemoteTimeoutError`; pypsrp offers no cancel, and waiting for
it would reintroduce the stall.

Measured on the same host and metric: 490.1 s before, **exactly 60.0 s** after, reported as
`WinRM command timed out after 60 seconds on 192.0.2.116`. Note what this changed for the
operator — the host's event log genuinely is slow to query (26,152 events of one id), and that is
now a visible WARNING every pass instead of an invisible eight-minute stall for the whole estate.

## A deadlock is bad once; the engine's maintenance is not a stuck query (2.1.0)

`LOCK_DEADLOCK_RECENT` reads a rolling 24-hour count, and graded on it one deadlock would keep every collection of
the next day bad. The value and the message keep the day's count (`deadlocks_24h=`); the **status**
is judged on the deadlocks new in the metric's own interval (`new_in_last_150s=`): any WARNING, CRITICAL when the day
holds `deadlock_critical_24h` (5) or more, none OK. The interval is SQL Server's `sql_settings`
`deadlock_status_window_seconds` (150, the metric's interval), stated in the shipped catalogue; the file's DECLAREs
hold the same numbers for a run by hand. Oracle's variant does the same on its hour (`status_window_seconds` in its
`params`). `apply_sql_settings` refuses a setting the file does not declare. Until 2.10.0 SQL Server on Linux always read 0: the
folder of its files was looked for by a backslash.

Since 2.11 it reads only the `system_health` files that can hold an event of the day (`files_read=`): the current one alone where it was begun before
the day, else those written to since (`sys.dm_os_enumerate_filesystem`, 2017+), else all - before 2017, without the right to list, or where the folder
holds `folder_files_max` (2000) files, for listing one of 59,000 took 25 s. Read whole each 150 seconds, ten files of 100 MB took up to 16 s.

`QUERY_LONG_RUNNING` (SQL Server, both variants) reports `DBCC%`, `BACKUP%` and `RESTORE%` requests on an item of
their own, `maintenance | <database>`, at **LOGGING**: the same server's long-running SLO was at risk on ten samples
that were all one nightly DBCC, and every FULL backup longer than five minutes counted the same way. They stay on the
page with their elapsed time; the `server` OK row says no *user* request is long. The command names are SQL Server's
own, written in the file, not configuration.

## `STORAGE_DISK_FREE_SPACE`: a volume SQL Server cannot name

On Linux `sys.dm_os_volume_stats` returns `volume_mount_point` NULL, always (Microsoft Learn). The row had no item, and the
pages printed `__collector__` - what they call a collector that failed - over a true reading; two volumes would have been one
row. Such a volume is named by what is read, **the folder of the files on it** (`/var/opt/mssql/data`), and its message ends in
`named_by=folder`. Folders whose volumes have the same size, and free space within 1 % of it, are taken for one volume, named
by the first. A volume with a name, so every Windows drive, reads as before; what is stored under the empty item stays. Where
the operating system's own volumes are read too, the pages do not list or add up the folder's beside them.

## `STORAGE_FILE_PLACEMENT`: backups beside the data are graded (0.35.0)

The metric lists where each data, log and backup file lies. Each database with a
backup in the last two days gets one graded row, `PLACEMENT | <db>`:

| Status | When | Why |
| --- | --- | --- |
| **CRITICAL** (`same drive`) | no copy known elsewhere, and every copy of its FULL - or DIFF, or LOG - on a drive with that database's data or log files | the drive failing, or encrypted, takes the data and that backup together |
| **WARNING** (`not read`) | beside the copy on the data's drive, another went to a virtual device (backup software) or a tape | msdb names the device, never where its files are kept: the row says that, and never *off the host* |
| **WARNING** (`same host`) | no copy known elsewhere, and every backup on the database host | another drive survives a failed disk, not ransomware, which encrypts every drive the host has |
| OK (`off host`) | a backup on a UNC share or a URL; or every backup dbabrain took of it in those days verified on the backup repository | *staged on D:, kept on \<repository\>* |

**The SQL grades where msdb says a backup was first written, and an offloaded one is only staged there**, so
`graders/file_placement.py` has the last word: it is handed the server's backups of the same two days from
the catalog (`store_reads`, `max_age_seconds` 172800 - the variant's `sql_settings.recent_days`, 2), and a database's
row is OK when each is verified there or has been on its way for at most `OFFLOAD_PENDING_MAX_MINUTES` (180). A copy
that failed, one that waits longer, an entry that copies nothing off the host and a database dbabrain does not back up
keep the SQL's grade, the reason in the row (`offload=failed` / `pending` / `not_configured`,
`evidence=server_history`); a catalog that could not be read is `catalog_state`, and no copy is assumed. A database
has one `BACKUP | <db>` row per drive, not one per file.

**The best copy decides, never the worst**. One file on the data's drive made a database CRITICAL although another
copy of the same backup lay elsewhere: eight databases of one server, whose backup software takes its own every night. The
copies are compared per kind - a log backup on E: is no copy of a FULL on the data's drive - and the worst kind decides,
named in `judged_on`; `kept` says where, `example` the copy it went by. A kind that went to devices only is not graded, as
before, and a backup to `NUL` is a copy of nothing. Nor is a backup of another server that was restored here (2.10.0): its row in msdb
says where that file lay for the restore.

The message carries `same_drive_as_data`, `off_host`, `judged_on`, `kept` and one example path. A Linux path cannot be
compared by drive letter: on the host only, it is WARNING with `mount_points_compared=0`. The file
and backup rows stay as they were (status OK), so the inventory's disk block reads them unchanged.
Read on the estate when it was written: 7 of 12 instances CRITICAL, every one at least WARNING.

## Who can take a database's files - two inventories and their changes (0.38.0)

Encryption at rest protects a copied
file and a stolen disk, never against an administrator on the running machine - so there are two
readings, both detection only (nothing is installed or changed on a host), both in the `security`
category, hourly:

| Metric | Reads | One row per |
| --- | --- | --- |
| `SECURITY_DATA_ENCRYPTION` (sql) | SQL Server `sys.dm_database_encryption_keys` with the certificate or key protecting the database key; Oracle `v$encryption_wallet` and `dba_tablespaces.encrypted` (11g without the wallet's type); PostgreSQL `pg_tde` or `provider=none`, per database | user database (Oracle: permanent tablespace, and each keystore) - `metric_value` is the engine's own word: `encrypted`, `not encrypted`, `encrypting`, ... |
| `SECURITY_HOST_ADMINS` (cmd) | Linux, from what the host itself says, no group or account named in the file (2.10.0): what `sudo -l -U` answers for each account, and the rules for groups this host knows no member of; the members of each group that may write to a socket of root's (`docker`, `lxd`, the next one), from `/proc/net/unix`; accounts with a login shell and whether their password is set, locked or none; uid 0 accounts; sshd's `PermitRootLogin` and `PasswordAuthentication` (`sshd -T`, else the config files, an include that may not be read named); the keys that open each account, from the files sshd names for it, with what limits them. `HOST_ADMIN_GROUPS` in `collector_env` adds groups; none as shipped. Windows: members of local Administrators and Remote Desktop Users (found by SID, read through ADSI), whether Domain Admins (RID 512) is among the administrators, whether Remote Desktop is on; since 2.11 the members of the groups whose rights end at an administrator's (Backup Operators, Hyper-V Administrators, Power Users, Server, Print and Account Operators, docker-users), the OpenSSH server's `PasswordAuthentication`, and the keys it takes: those of `administrators_authorized_keys`, each of which opens every account of Administrators, and those of each profile; every account of the host's own, enabled or disabled, with its password's age and its last sign-in in the message | `<section>:<name>` - `sudo:alice`, `socket:docker:alice`, `account:alice`, `password:alice`, `uid0:root`, `sshd:PermitRootLogin`, `key:alice:<fingerprint>`; Windows `group:Administrators:<account>`, `leads_to_admin:Backup Operators:<account>`, `key:administrators:<fingerprint>`, `account:<name>` |

Not read: SQL Server before 2008, Oracle before 11g and MySQL (each variant says why); volume encryption under a PostgreSQL data directory, which SQL cannot see.

**Status is always OK.** With TDE off everywhere, or `sudo` holding three people, a graded row
would be a warning on every host, on every read, for ever. The pages name the finding
(docs/06, *Protection*); what alerts is a change.

**A section that cannot be read is one row saying why** - `metric_unit` `unreadable`, the section
as its item (`key`, `group:Administrators`), the reason as its message - never a missing row.
What `sudo` allows, the passwords' state and other accounts' keys take root: read as the login they are `unreadable`, naming
`cmd_access.run_as`. `read_as` (unit `summary`) says which account read, who signed in and whether it had root.

### A login the server refused is left alone (2.10.0)

`INSTANCE_STATUS` signs in every 30 seconds. With a password changed on the server and not here, that was ten refused sign-ins in five
minutes, and Oracle's default profile locks an account at the tenth - for everything else that uses it. After
`collection.refused_login_sign_ins` of them (3 as shipped) the metrics leave that login alone:

- **Refused is told by the engine's own code, never by its words** (`lib/login_refusal.py`): 18456, `28P01`, ORA-01017, 1045. A server that is
  down, starting, being upgraded (18401 says *login failed* too), whose account is locked or expired, or that lets the login in and not
  into the database, is asked at every pass as ever.
- **A wrong name reads as a wrong password**: each engine answers the same for both, on purpose. The message names the login.
- SQL Server counts two sign-ins a try where its driver is not stated: ODBC, then pymssql, which signs in a domain account ODBC cannot.
- The gate metric (`INSTANCE_STATUS`) is still stored at every pass, at its `connection_error_severity`, saying since when and what to do, so SLA and the pages
  read on as for a server that is down. The server's other SQL metrics are left out; its OS metrics run.
- **Offered again** as soon as another password or name is stored for it, by `collect --force --target-id <id>`, and in a trial (`--test-run`).
- Kept in the store (`refused_logins`), so both nodes know. The password is not: a scrypt mark, with a salt of its own, says whether the
  stored one is still the refused one. A pass reads the table once, only when it has something to run; where every login works nothing else is done.
- Metrics alone: a SQL task and a backup sign in by themselves.

A host's OS login is not remembered from pass to pass: one that is turned away is offered once a batch, not once a script.
Leave the field out and a login is offered at every pass, as until 2.10.

### `cmd_access.run_as` - a host read as root, or as an administrator (2.10.0)

A Linux collector that needs root tried `sudo -n` alone, so on a host whose `sudo` wants a password the open ports named no
program, the failed logons were not counted and root's keys not read. `run_as: "root"` runs **every** `cmd` collector of that host
through `sudo`:

- The login's stored password (`remote_credentials`, also where it signs in by key) goes over **stdin**, never into a command line. A login
  that is root, or whose `sudo` asks nothing, is offered none.
- **Asked once a batch, before the first script; no step down.** A host that refuses fails every script of the batch, in the phase
  `connect`, with `sudo`'s own words. Nothing is read as the login instead. The password is tried once, so a wrong one does not lock
  the account.
- A script that outlives its limit is ended on the host by `timeout`: the login cannot end what runs as root.
- `administrator`: Windows has no `sudo`. The login is held to being an administrator with its full rights
  (`WindowsPrincipal.IsInRole`; over WMI `net session`), and refused where it is none.
- A word that cannot be on that host (`root` on Windows, `administrator` on Linux) fails that host's own metrics and no other's.

Set it with `remote-credential-add` (`replace`, `method`, `run_as`). `upgrade-config` (`earlier-defaults`) writes `login` where nothing is stated:
an upgrade makes no host read as root. The first read as root reports no change for what could not be read before.
The code is `common/run_as.py`.

### `SECURITY_HOST_ADMINS_CHANGE`, `SECURITY_DATA_ENCRYPTION_CHANGE` - a change between two reads is the event (store metrics since 2.1.0)

Each inventory has a change metric of its own, a `store` metric (see *Store reads* below) in one file,
`collectors/store/inventory_change.py`. It runs right after its inventory's read in the same pass, is
handed that inventory's two newest good reads (`store_reads`: `reads` 2, `items` null, `fields`
`metric_value` and `metric_unit`), and states its levels in `collector_env`:

```json
"collector_env": {"CHANGE_ADDED_STATUS": "ERROR", "CHANGE_REMOVED_STATUS": "WARNING",
                  "CHANGE_CHANGED_STATUS": "ERROR", "FRESH_READ_SECONDS": 600}
```

Each change is one row: `metric_item` `change:<kind>:<item>`, `metric_unit` `change`, the stated status,
and a message naming what changed, the two reads it lies between and the stored rows it was made from
(`source_metric`, `source_ids`, `source_at`). One `changes` row (unit `summary`, OK) says what was
compared, or why nothing was. A target's `severity_map` reaches a change row's alert under the change metric's
code (`metric_overrides.SECURITY_HOST_ADMINS_CHANGE`), like any row; the row keeps its stated status.

- **The first read is the baseline** - nothing to compare, nothing reported.
- **A read that failed reports nothing and is never a baseline**: the store never hands a failed read
  over, whatever the metric grades its failures (2.11: `error_type` is kept at LOGGING too, and is what is asked), and when the newest good read is older than `FRESH_READ_SECONDS` (this pass's read failed)
  nothing is compared. The next good read is held to the last good one.
- **A section unreadable on either read is skipped whole**: losing access to root's keys is not
  "every key was removed", and regaining it is not "every key is new".
- **A section only one of the two reads is made of is a baseline, not news** (2.10.0). A read says what it is made of in a summary
  row, `sections` (`account|sudo|key`): the first read after an upgrade that looks at more raises nothing for what it finds there. A
  section both name, and whose last item went, is still told. A read without that row is compared as before.
- **So is a section the two reads listed in different ways** (2.11). Its name carries the number of the way, `dynamic@2`, 1 where none
  is said; the summary row names it and the other sections are compared. Whoever changes such a collector answers whether it lists
  otherwise: `tests/metrics/test_an_inventory_that_lists_another_way_says_so.py` keeps each one's print.
- **A kind stated `NONE` is not reported.** `SECURITY_DATA_ENCRYPTION_CHANGE` reports `changed` only - a
  database's encryption turned off is an event, a database created or dropped is not;
  `SECURITY_HOST_ADMINS_CHANGE` reports all three.
- **A change row is never part of the next comparison**: it is the change metric's row, not the
  inventory's.

An inventory metric of a file from before 2.1 may still state `change_alert: {added, removed, changed}`: the loader
warns that it is not read, and `upgrade-config` (`store-reads`) moves its levels into the change metric. A collector whose
items are renamed by an upgrade raises the number of their section. `SECURITY_DATA_ENCRYPTION`'s
`report_policy.edition_rule` is not the collector's: it is the reports' rule (docs/06).

## Store reads: a metric that reads earlier results (2.1.0)

A question about two reads -
how busy a CPU was over the interval between two counter reads, what changed in an inventory - is answered
by the metric's own file, never by the engine (R58):

1. **The metric declares what it reads** - `store_reads`, every key required, no code default:

   ```json
   "store_reads": {"source": "metric_results", "metric_code": "OS_CPU_COUNTERS", "target": "same",
                   "items": ["host_busy_ms", "host_idle_ms"],
                   "fields": ["metric_value", "counters_since", "logical_cpus", "boot_id"],
                   "reads": 3, "max_age_seconds": 5400, "statuses": ["OK", "LOGGING"]}
   ```

   `target` `same` (this `target_id`) or `same_server` (any target of the `server_id` - one machine, several
   entries); `items` null for every item; `fields` a column (`metric_value`, `metric_unit`, `status`) or a key
   of the message's `key=value` pairs. Refused at load: a key missing or unknown, a source metric the catalog
   does not hold, `reads` above `collection.store_reads_max_reads` (12 shipped; stated, or a catalog with a
   declaration is refused), a `sql` metric (a statement has no environment - cmd, docker and store only).
   `source` (2.2.0) says what is read: `metric_results`, or `backup_catalog` - see *A catalog read* below.
   `"source": "metric_results_by_day"` (2.11) hands over the newest read of each day (UTC) of the last `reads` days, 31 at most, with the
   node's `capacity_policy`; `or_metric_code`, stated only there, is read where the target has none of `metric_code`; the metric runs on its own interval.
2. **The engine reads it, one generic read** - `MetricStore.fetch_reads` (docs/01): the newest `reads` reads
   (a read is one `collected_at`), newest first, of `statuses` and newer than `max_age_seconds`, from the live
   table, through `ix_metric_results_target_metric_time` / `..._server_metric_time`. A failed read - its one
   row has no item and is not OK - is never a read.
3. **It hands it over** in `DBABRAIN_STORE_READS`, one JSON value set beside the target's env:
   `{"state": "ok" | "none" | "store_error", "metric_code", "target", "as_of", "reads": [{"collected_at",
   "items": {item: {"result_id", "metric_code", <field>...}}}]}`. Only the declared fields travel; a message
   field is parsed by `lib.interval_rates.message_fields`, the parser the pages use. `none` is no read in the
   window (a first read); `store_error` is a store that could not answer, or a pass with none - never an empty
   list that reads as "nothing happened". `collect --test-run` opens the store to read only.
4. **The file compares and grades**, and returns the five columns like every collector. A row made from stored
   results names them in its own message - `source_metric=<CODE>, source_ids=<id>|<id>, source_at=<t>|<t>`
   (commas between pairs, `|` between values). The engine reads them back before the insert: an id it never
   handed over is cut, with its pairs, and the run line says `[METRIC][SOURCES]` - the collector's mistake, to
   fix in its file.

**A catalog read** (`source: backup_catalog`, 2.2.0). A backup collector reads the server's own disk
or msdb, where a FULL an offload moved to the repository and released at its source is no longer to be seen. So the
metric reads the catalog itself - never a page or `lib.backup_policy` adding evidence the metric did not write. A
catalog read states `metric_code` null and `target` `same_server`
(the catalog is kept by `server_id`); `items` are backup levels (`full`, `diff`, `log`) or null; `fields` from
`database_name`, `level`, `file_types`, `backup_id`, `started_at`, `ended_at`, and where the copies are:
`offload_state` (the worst of the run's files - `verified` only when every one is; null when the entry copies nothing
off the host), `unverified_files`, `offload_server_id`, `newest_verified_at` (the newest run of that database and level
that is whole on the repository); `statuses` a run's (`DONE` ...);
`reads` the newest per database and level. `MetricStore.fetch_catalog_reads` (`db.backup_catalog.held_backup_reads`)
answers the runs that ended in a listed status and still hold a file - on the server, or a copy verified on the
repository - through `ix_backup_runs_server`, and hands `{"state", "source": "backup_catalog", "server_id",
"as_of", "backups": [{"backup_run_id", <field>...}]}`; a row may name a `backup_run_id` it was handed in
`source_ids`. A level groups what the policy judges, not what was written: an Oracle `full` is an RMAN level 0
or an `exp` dump, so `file_types` travels and the collector says which count.

**The `store` collector type** is a Python file under `collectors/store/`, run on the node by
`metric-batch` like a local command, with the node's own interpreter - so it imports `lib.store_reads` (the
hand-over, its settings, the shared units): it reaches no host and no database. A store metric reading its own
target (`target: same`) **follows its source**: it comes after the source in the same category (checked at
load), runs in the pass its source ran - right after that read is stored - and never on its own interval
(`SKIP source <code>`: its source was not read in this pass); it applies to a target only where its source
does.

**`OS_CPU_BUSY_INTERVAL`** (330, os) is the first: busy / (busy + idle) of `OS_CPU_COUNTERS` between two
reads, the interval from the counters' own clock (Δ(busy + idle) / logical CPUs; the stored moments only when
the counters carry none, said as `interval_clock`). `CPU_BUSY_WARN_PCT` 85, `CPU_BUSY_CRIT_PCT` 95,
`SUSTAIN_INTERVALS` 2 (graded at the lowest level of the newest two intervals, so one busy interval alone
stays OK), `MAX_PAIR_SECONDS` 2700 (a previous read older than that is not graded). Every outcome is a row:
first read (nothing to pair), counters reset (`counters_since` moved, or a counter went down), previous read
too old, store not answering (UNKNOWN).

**The OS interval metrics** (2.1.0, ids 340-345) follow it, each on a counters metric of its own - stored
every 15 minutes, read once with no wait, every row LOGGING (`collect_only`), and `counters_since` (the boot)
with `counter_clock_s` (the host's up time when read) beside the totals, so the interval is timed by the host
and never by the node. Every one of them also states `FRESH_READ_SECONDS` (600): when this pass's read of the
counters failed, the newest handed read is the last pass's and the interval is not graded again.

**A clock set back is not a boot** (2.1.0). `counters_since` is the host's wall clock less its up time
(Linux `btime`, Windows `LastBootUpTime`), so a clock set back moves it, and the
intervals would say *the host booted*. So the Linux counter scripts
(015, 029, 030, 031) also send `boot_id` (`/proc/sys/kernel/random/boot_id`, one per boot, untouched by the
clock), and each of the four store metrics compares it where it compared `counters_since`: the same `boot_id`
is one boot, two different ones two. A read without one - Windows has none, and the reads stored before the fix
- is told by `counters_since` as before, so a Windows host whose clock is set back still loses that interval
(none seen; the up-time rule that would cover it is shared by four files, so it would belong in `lib`, and this
fix was to the metric files only).

- **`OS_DISK_LATENCY_INTERVAL`** (341) on **`OS_DISK_COUNTERS`** (340; Linux `/proc/diskstats` per whole disk,
  Windows `Win32_PerfRawData_PerfDisk_LogicalDisk` per volume): rows `<disk> read` and `<disk> write`, value ms
  per I/O over the newest interval, WARNING at `DISK_AWAIT_WARN_MS` 20, CRITICAL at `DISK_AWAIT_CRIT_MS` 50,
  once the interval held `DISK_MIN_IOS` 100 I/Os of that kind, at the lowest level of `SUSTAIN_INTERVALS` 2;
  `MAX_PAIR_SECONDS` 2700. Windows' time totals are the 64-bit `AvgDiskRead/WriteQueueLength` sums (100 ns of
  I/O time), not the 32-bit `Avg. Disk sec` timer, which wraps in minutes; its I/O counts are 32-bit
  (`count_bits=32`): a lower count with the same boot is one turn, any other lower total a reset.
- **`OS_NETWORK_INTERVAL`** (343) on **`OS_NETWORK_COUNTERS`** (342; Linux `/sys/class/net/<if>/statistics`
  and `speed`, Windows `Get-NetAdapterStatistics`, 64-bit): per interface `<if> errors` and `<if> drops` as % of
  the packets (`NET_ERROR_WARN_PCT` / `NET_DROP_WARN_PCT` 1 from `NET_MIN_PACKETS` 1,000), `<if> utilisation`
  the busier direction against the link speed (`NET_UTIL_WARN_PCT` 90; a virtual NIC with no speed is said, not
  graded), each sustained 2 intervals; `<if> speed` lower than the previous read's is `NET_SPEED_LOWER_STATUS`
  (WARNING) at once - a link renegotiated down counts no error anywhere.
- **`OS_OOM_KILLS_INTERVAL`** (345) on **`OS_MEMORY_COUNTERS`** (344, Linux: `/proc/vmstat` `oom_kill`,
  `pswpin`, `pswpout`, `pgmajfault`; a counter the kernel lacks is `n/a`, never 0): `oom_kills`, the kills
  between the two newest reads, WARNING from `OOM_KILLS_WARN_COUNT` 1 - readable by any login, so also where
  `OS_MEMORY_PRESSURE` cannot read the kernel log. A kill is an event: a pair is never refused for its age, and
  across a boot the new total is the kills since that boot.

**SQL Server and PostgreSQL (2.1.0, ids 348-352, 370-371)** - on totals their sources already stored every 15 minutes,
ungraded; each refuses a pair across a restart or a reset (`counters_since`) or a total gone down, a pair more
than `MAX_PAIR_SECONDS` (2700) apart by the stored moments (the sources keep no clock of their own), and a newest
read older than `FRESH_READ_SECONDS` (600); a rate is graded at the lowest level of `SUSTAIN_INTERVALS` (2):

- **`PERFORMANCE_LOG_WRITE_INTERVAL`** (348, sqlserver, performance) on `PERFORMANCE_LOG_BY_DATABASE`: per
  database, Δ`log_write_stall_ms` / Δ`log_writes` of its log files, WARNING at `LOG_WRITE_WARN_MS` 10, CRITICAL
  at `LOG_WRITE_CRIT_MS` 50, from `LOG_MIN_WRITES` 100 writes; a database whose own totals went down (restored, offline) is refused alone. 080 stays the
  10-second reading of now.
- **`SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL`** (370, sqlserver, performance) on `PERFORMANCE_IO_LATENCY`
  (019, LOGGING since 2.1.0): per data file (`file_type=ROWS`), Δ`io_stall_read_ms` / Δ`reads`, WARNING at
  `IO_READ_WARN_MS` 20, CRITICAL at `IO_READ_CRIT_MS` 50 (Microsoft's 10 - 15 ms held, Randal's 20 - 100 ms
  *bad*, Redgate's 50 ms disk read alert - the lines of 341 and 358), from `IO_MIN_READS` 100 reads. Writes
  reported, not graded (080's checkpoint-burst reasoning); log files left to 348, never told twice; a file whose
  totals went down refused alone.
- **`POSTGRES_IO_READ_LATENCY_INTERVAL`** (371, postgresql 16+, performance) on `PERFORMANCE_IO_LATENCY` (087,
  LOGGING since 2.1.0): per `pg_stat_io` backend type / object / context, Δ`read_time` / Δ`reads`, the same lines
  (`IO_READ_WARN_MS` 20, `IO_READ_CRIT_MS` 50, `IO_MIN_READS` 100) - a
  read `pg_stat_io` counts may come from the page cache, so the figure reads below the disk's. Writes reported
  (`write()` into the kernel cache); `track_io_timing` off said, never 0 ms; a `pg_stat_reset_shared('io')`
  moves `counters_since` and is refused like a restart.
- **`POSTGRES_WORKLOAD_INTERVAL`** (349, postgresql, performance) on `PERFORMANCE_WORKLOAD_COUNTERS` (075):
  `cache_hit` (shared buffers only) WARNING below `CACHE_HIT_WARN_PCT` 98 from `CACHE_MIN_LOOKUPS` 10,000,
  `rollback_share` WARNING at `ROLLBACK_WARN_PCT` 10 from `ROLLBACK_MIN_TRANSACTIONS` 100, both sustained;
  `deadlocks` and `sessions_fatal` (14+) in the newest interval WARNING from 1 (`DEADLOCKS_WARN_COUNT`,
  `SESSIONS_FATAL_WARN_COUNT`); `temp_files` (with the bytes), `sessions_killed`, `sessions_abandoned`
  LOGGING - no published line. A total the version lacks gives no row.
- **`POSTGRES_CHECKPOINT_INTERVAL`** (350, postgresql, performance) on `POSTGRES_CHECKPOINT_PRESSURE`: the
  requested share Δ`checkpoints_req` / Δ(timed + requested) - `CHECKPOINT_REQ_WARN_PCT`
  40, `CHECKPOINT_REQ_CRIT_PCT` 70, from `CHECKPOINT_MIN_COUNT` 3 checkpoints, sustained. 073 / 074 now write
  `counters_since` as a field of its own (it ran into a note the parser read as the moment).
- **`POSTGRES_IDENTITY_CHANGE`** (351, availability) and **`POSTGRES_SETTINGS_CHANGE`** (352, configuration) -
  `store/inventory_change.py`, the `_CHANGE` rules above: `POSTGRES_IDENTITY_ROLE` (051) now reads `timeline`
  (`pg_control_checkpoint`) and `system_identifier` (`pg_control_system`) beside `role`, each `unreadable`
  where the login may not run the function; a change of any is CRITICAL (`CHANGE_CHANGED_STATUS`), a row that
  only appears or goes is not told. `SQL_CONFIGURATION` (088) on PostgreSQL: a setting set, changed or back to
  its default is a WARNING row each; its summary row is unit `summary` now, so it is not compared.

**Oracle (2.1.0)** - four store metrics on totals since startup, each refusing a pair across a restart
(`counters_since` = the instance's startup time) or a total gone down, and a newest read older than
`FRESH_READ_SECONDS` (600: this pass's source read failed - not graded again):

- **`ORACLE_FILE_READ_LATENCY_INTERVAL`** (358, performance) - each datafile's ms per read between two reads of
  `PERFORMANCE_IO_LATENCY` on 8i / 9i (Δ`io_stall_read_ms` / Δ`reads`, from `v$filestat`), the 10g+ file's
  lines: `IO_READ_WARN_MS` 20, `IO_READ_CRIT_MS` 50, from `IO_MIN_READS` 100 reads, `SUSTAIN_INTERVALS` 2,
  `MAX_PAIR_SECONDS` 2700; writes reported. A variant for 8i / 9i only - from 10g the instance grades its own
  interval (`v$filemetric`), and a read carrying `interval_reads` is not graded again. No time kept
  (`timed_statistics` off: Δreadtim 0) is refused, never 0 ms.
- **`ORACLE_PGA_OVER_ALLOCATION`** (359, capacity, every 5 min with its source) - the rise of `ORACLE_PGA_USAGE`'s
  `over_allocation_count` (9i+), WARNING from `PGA_OVER_ALLOCATION_WARN_COUNT` 1.
- **`ORACLE_WAIT_CLASS_SHARE`** (361, performance) - each non-idle class's share of DB time between two reads of
  **`ORACLE_WAIT_CLASS_TOTALS`** (360, 10g+, LOGGING raw totals: `v$system_wait_class` time waited, `v$sys_time_model`
  DB time), Enterprise Manager's *Database Time Spent Waiting (%)*. Graded only for `WAIT_CLASSES_GRADED`
  (Application, Commit, Concurrency, Configuration): `WAIT_CLASS_WARN_PCT` 30, `WAIT_CLASS_CRIT_PCT` 50, from
  `WAIT_MIN_DB_TIME_SECONDS` 60 of DB time, `SUSTAIN_INTERVALS` 2; User I/O and the rest reported; a class
  above the interval's DB time (the views counting other sessions) not graded. Not before 10g.
- **`ORACLE_DBMS_JOB_FAILURES`** (362, jobs) - which `dbms_job:<job>` of `JOB_FAILED` failed since the last read:
  `failures` rose, or fell and is above 0 again (a success, then new failures) - WARNING from
  `JOB_FAILURES_WARN_COUNT` 1; broken by Oracle after failing since the last read - `JOB_BROKEN_STATUS`
  (CRITICAL). `dba_jobs` is a table: no reset. An overrun and a job failure are events, so their pairs are
  not refused for their age (the reads handed over are bounded by `max_age_seconds`); the span is in the
  message.

**What moved out of the engine in 2.1.0** (plan section 6a), guarded by
`tests/metrics/test_the_metrics_engine_names_no_metric_and_grades_no_row.py`:

| Was in `collector.py` | Now |
| --- | --- |
| `change_alert` and `_change_results` | the `_CHANGE` store metrics, above |
| `_new_events_only` (a restart told once) | every read is stored; the level report tells an event once (docs/06, `metrics_reports._events_not_told`) |
| `SYSTEM_CPU_MEMORY` memory over 100 % -> WARNING `METRIC_DATA_INVALID` | the SQL file (`012_sqlserver_cpu_memory.sql`, both variants) |
| `INSTANCE_STATUS` first in its batch | the catalog flag `gates_the_batch: true` |
| `_clock_command` / `_clock_prepared` / `_clock_rows`, `lib/clock_check.py`, `_os_zone_minutes` (the clocks) | the grader `collectors/graders/clock.py` (*Graders*, below); an 8i reading's zone through INSTANCE_CLOCK's `store_reads` (`OS_CLOCK`, `same_server`); `report_policy.clock` -> `collector_env` and `grader` |
| `_apply_postgresql_collection_policy` (`POSTGRES_REPLICATION` against `metrics.expected_replica_count`) | `050_postgresql_replication.sql`, the count a `sql_settings` - a target's own in `metric_overrides.POSTGRES_REPLICATION.sql_settings` (*`sql_settings`*, above) |

The guard's two exception lists are empty; `upgrade-config` (`metric-inputs`) moves a node's
`report_policy.clock` and `metrics.expected_replica_count`.

## Graders: a metric graded on the node after its collector (2.1.0)

A clock cannot be graded where it is read: the window `metric-batch` measured around the statement or the
script, and this node's offset from the reference, exist only once the item has answered. Such a metric names
a **grader** in the catalog - every key stated, refused at load otherwise (`definitions._parse_grader`):

```json
"grader": {"file": "graders/clock.py", "node_reads": ["window", "reference", "display_zone"],
           "reference_timeout_seconds": 2}
```

`node_reads` (a fixed list, like `target_env`): `window` - when the item was sent and answered, and around
what (`metric-batch` says `around: statement` for a SQL statement alone, `call` for a script's remote session
or the 8i bridge's login and statement); `reference` - this node's offset from `config.json` `clock.reference`,
asked right after, waiting `reference_timeout_seconds` (`null` when not read); `display_zone` - the zone
dbabrain shows. The engine asks `metric-batch` to time the item, then runs the file as a **follow-up item** on
this node (`batch.run_prepared`: the follow-ups of one batch go out together in one more process, handed no
connection and no secret; one that cannot be built is its metric's failure) with the collector's rows and the
declared reads in `DBABRAIN_READING`, the metric's `collector_env` (a target's own over it) and, when declared,
its `store_reads` in `DBABRAIN_STORE_READS` - so a SQL metric with a grader may state both. The file prints the
five columns; a collector that failed or read no row is not graded. Runs by hand:
`DBABRAIN_READING='{"rows": [...], "window": {...}}' python graders/clock.py`.

A grader follows a `sql`, `cmd` or **`docker`** collector (2.2.0): a docker script reads the container and
cannot see what this node knows. `upgrade-config`'s `store-reads` step states `source: metric_results` on a
declaration made before 2.2.0 and gives a node's POSTGRES_BACKUP_LAST_RESULT the shipped grader.

**BACKUP_LAST_RESULT** and **POSTGRES_BACKUP_LAST_RESULT** name `graders/backup_last_result.py`
(`node_reads` empty) with a catalog read of `full`, `diff` and `log` over 35 days, and **the catalog decides**, on every
engine: each type dbabrain backs up of a database (`cluster` answers every row of a PostgreSQL target) is answered by
the catalog's newest run that wrote a file type of `collector_env` `CATALOG_FILE_TYPES` - its age in minutes
(`age_minutes`), where its copy stands (`offload`, `kept_on`, `copy_age_minutes`) and the oldest backup still owed a
copy (`waiting_state`, `waiting_minutes`), with `evidence=backup_catalog` and its source pairs; a newer backup dbabrain
did not take is `server_age_minutes`. A database or a type the catalog does not hold is the server's own history, and
says `evidence=server_history`. An export (`CATALOG_EXPORT_TYPES`: `EXP_DUMP,EXPDP_DUMP`) counts for a database dbabrain
takes no other backup of, and the row says `taken_as=export`; beside an RMAN backup it answers nothing, because no log
rolls onto a dump. A catalog that could not be read, or a declaration that does not name `offload_state`, is said in
every row (`catalog_state`), never a silent fallback. Both are collected every 30 minutes: the policy holds a log backup
to 90. Which age is late, and what a failed copy is, are `backup_policy.json`'s (docs/06) - the metric's status stays OK.

**PERFORMANCE_IO_LATENCY_INTERVAL** names `graders/sustained_latency.py` and reads its own earlier samples.
In the week before, seven servers were CRITICAL in sixteen samples, one of them on 29 log writes, and never twice
running. A row keeps the grade of its own ten seconds in its message (`sample_level`), which the next run reads; its
status is the level the newest `SUSTAIN_SAMPLES` samples all reached, or `BURST_AT_MOST` where that is all a burst may be.
`store_reads.reads` must be at least `SUSTAIN_SAMPLES` - 1. Both numbers are the metric's, and one not stated fails it
by name.

**No collector file opens the store**: it imports
`dbabrain.lib` and nothing else of dbabrain, and is handed what it needs - held by
`tests/metrics/test_a_collector_never_reads_the_store_itself.py`. `upgrade-config`'s `backup-evidence` step gives a
node's metrics these declarations and `backup_policy.json` its judgement fields.

## `LOCK_SLEEPING_OPEN_TRANSACTION`: sleeping is an instant, not a duration

`sys.dm_exec_sessions.status = 'sleeping'` means only that the session has no request running *at
the moment of sampling*. SQL Server sets it as soon as a statement finishes and the connection waits
for the client's next command. D365 F&O opens a TTS block and then issues many small statements with
application think-time between them, so most sessions inside a transaction sample as sleeping with
`idle_seconds = 0`. They are working, not abandoned.

Letting blocking alone decide severity therefore misfires. It raised a CRITICAL for a session whose
`last_request_end` was *later* than the report header it appeared in, mid-`INSERT`, and it was a
duplicate besides — `LOCK_BLOCKING_SESSIONS` already reports live blocking chains, which is its job.

So idle time is a **required** condition here: below `@idle_abandoned_seconds` (60 s) the session is
between two of its own statements and blocking belongs to `LOCK_BLOCKING_SESSIONS`; above it, this
metric owns the finding. Separately, the SQL now carries `transaction_begin_time`, because the one
case neither metric could see is a session busy enough that `idle_seconds` never rises while holding
a single transaction open for half an hour — every idle rule reads healthy and the locks are held
throughout. That is graded at `@tran_age_critical_seconds` (1800 s) and reported as
`tran_age_seconds` / `tran_begin` in every row.

**The shared `severity_policy` in `data/metric_definitions.json` does not apply to this variant.**
Its rules grade `idle_minutes` / `is_blocking` / `has_x_lock`, which the Oracle and legacy-2008R2
variants emit deliberately; the modern SQL Server variant emits `idle_seconds` / `blocked_sessions`
and grades itself in SQL. Editing those thresholds will not change SQL Server behaviour — change
`dbabrain/metrics/collectors/sqlserver/024_sqlserver_sleeping_open_transaction.sql`. The split is pinned by
`tests/lib/test_sleeping_open_transaction_grading.py` so it cannot rot into a silent no-op.

## Instance clocks: `INSTANCE_CLOCK`, against one reference time (2.1.0)

Every instance's clock, once an hour, against the NTP servers `config.json` `clock.reference` names (nearest
first: the domain controllers, then a public pool) - **never against this node's clock**, which is the one that
may be wrong itself (a hypervisor can set a virtual machine's back). The SQL reads the
server's UTC time, its offset from UTC and its zone name (`collectors/*/..._clock*.sql`); `metric-batch` times the
statement alone - the connection already open - and asks the reference this node's offset right after
(`common.ntp_client`, SNTP over UDP 123). The grader `collectors/graders/clock.py` (*Graders*, above) then
writes two rows:

| Item | Value | Graded |
| --- | --- | --- |
| `clock_offset` | seconds the server is ahead (+) or behind (-) the reference: `(server_utc - midpoint) - node_offset` | `collector_env` `CLOCK_WARNING_SECONDS` 5, `CLOCK_CRITICAL_SECONDS` 60 (a target's own over them), either way. The message shows both times in dbabrain's zone, the uncertainty (half the statement plus half the NTP round trip; a difference inside it is *within*, never drift) and this node's own offset |
| `time_zone` | the server's offset from UTC, minutes | information only: OK when it is dbabrain's, LOGGING (stored, shown, never alerting) when it is not - a server kept on UTC is normal |

No reference configured is a state, not a failure: `clock_offset` is stored against this node's clock and graded
LOGGING, saying so; a reference that did not answer is said the same way, with each server's error. SQL Server
before 2008 is an unsupported variant (no UTC function). An hourly reading shows a clock that stays wrong; it can
miss a two-minute step.

**Read both ways - by SQL and by the OS**. `OS_CLOCK` reads the same host's
clock with its own operating system, hourly, against the same reference, and writes the same two rows:
`os/windows/018_os_clock.ps1` (`[DateTime]::UtcNow`, written for PowerShell 3.0), `os/linux/018_os_clock.sh`
(`date -u`), `os/windows_wmi/018_os_clock.vbs` (`Win32_OperatingSystem.LocalDateTime` under cscript, a host with no
PowerShell). `metric-batch` can only time a script around its whole remote run - the session, the upload and the
script - so the reading is that wide (typically +/- 0.2 to 0.4 s over WinRM), and it is graded on what is left
**beyond** that window (`around: call`): a host called 5 s off is 5 s off even at the
window's far edge. **Oracle 8i** reads `SYSDATE` through the bridge (`oracle/legacy_8i/114_oracle_clock.sql`, a
`server_local` with no zone), timed around the bridge's login and statement and graded beyond that window, in the
zone the host's newest `OS_CLOCK` `time_zone` row of the same server reported - handed to the grader by
INSTANCE_CLOCK's `store_reads` (`OS_CLOCK`, `same_server`, `time_zone`, one read, 7 days), the rows naming it
(`source_metric`, `source_ids`, `source_at`); with none yet, or a store that did not answer, the row says the
zone is not known and why rather than guessing it. Test `test_a_host_s_clock_is_read_both_by_sql_and_by_its_os.py`.

## Restarts: `HOST_RESTART` and `INSTANCE_RESTART` - one event per start, told once (2.1.0)

**One start, two readings (2.10).** A boot of Linux begins, for its journal, at the first line the account reading it may see: another account (`cmd_access.run_as`)
gives the same start another moment, and so another item. Two rows of a server are one start by their item, or by the same `down` - between two starts there is a
stop (`lib/restart_events.same_start`). Such a start is told once and counted once, by its last reading.

A host that installs its updates and restarts twice in working hours reads as *Connection failed* on metric after
metric; this one says that it restarted, from when to when, by whom. **Every restart is CRITICAL** - whether it was
planned cannot be read - and a run of 3 or 4 restarts is each one, never only the last.

Both write, every 2 minutes, a `summary` row (OK: the last start, the uptime, how many in the window) and **one row
per start inside the look-back window**: `metric_unit` `event`, `metric_item` `restart:<up, UTC>`, `metric_value` the
seconds it was down (empty when not readable), status CRITICAL, the facts as `key=value` pairs (`kind`, `down`, `up`,
`down_seconds`, `shutdown`, `by`, `user`, `reason`, `with_host_start`, ...). What is read, never guessed:

| Metric | Reads | Window |
| --- | --- | --- |
| `HOST_RESTART` Windows | System log: up = Kernel-General 12 (else EventLog 6005, else `LastBootUpTime`); down = Kernel-General 13 (else 6006) before it; unexpected = 6008 / Kernel-Power 41 after it; who = the newest User32 1074 before it (process, user, reason, type, comment) | `OS_RESTART_LOOKBACK_HOURS` 24 (collector_env) |
| `HOST_RESTART` Linux | `journalctl --list-boots` (each boot's first entry is its up, the boot before's last its down), the last 400 lines of the boot before (clean: `Journal stopped` / a shutdown target; who: sudo's `COMMAND=`, unattended-upgrades, systemd-logind); `/proc/stat` btime for the current boot when the journal holds no earlier boot or this login cannot read it (root, adm or systemd-journal) | the same This boot is known by `/proc/sys/kernel/random/boot_id` (2.11): told by the journal's time, and named by its id where no journal can be read. A start the clock puts before the stop says no length. |
| `INSTANCE_RESTART` SQL Server | `sqlserver_start_time`; host start from `ms_ticks` (`with_host_start`); in the first `errorlog_read_minutes` (30) after the newest start, the error logs (`xp_enumerrorlogs` / `xp_readerrorlog`, or `sp_enumerrorlogs` / `sp_readerrorlog` for a login with securityadmin alone): each log opened by *starting at normal priority* is a start, the log before it ends with *terminating* / *shutdown has been initiated* (clean) or with nothing (unexpected: the down time is then not known - a quiet instance writes nothing for days, so the log's last write is told as `last_log`, never as the down time, found on the lab) | `lookback_hours` 24 (sql_settings) |
| `INSTANCE_RESTART` PostgreSQL / Oracle 9i+ | `pg_postmaster_start_time()` / `v$instance.startup_time` (turned to UTC by the database host's own offset): the current start only, down unknown. PostgreSQL 15+ also a **reset**: one process ended abnormally, so the server ended every session and recovered while its start time stayed. A checkpointer more than 10 s younger than the server shows it, an event of its own; `last_reset` in the summary says when it was not read (2.10.0) | the same |

**Told once, by the report.** A start stays in the window for a day and is read - and stored - on every pass. The
level report tells it once (2.1.0):
`metrics_reports._events_not_told` leaves out an `event` row whose item an earlier report marked told
(`MetricStore.reported_event_items`) and marks the repeat too; `lib.restart_events.in_window` counts a restart
stored several times as one. A store that cannot answer keeps the row: told twice beats never.
Starts closer together than the 2-minute interval show as the later alone where the engine keeps only its current
start (PostgreSQL, Oracle, a SQL Server login without the error-log right); the host's own log still lists each boot.

Telegram and the pages: docs/06, *A restart leads every page*.

## Common Issues

- **`target_count: 0`: the run says why, in its last line.** A collection that
  found nothing to collect from names which of the five situations it is in — no inventory at all,
  every instance `enabled: false`, every instance `metrics.enabled: false`, a `--db-type` /
  `--target-id` that matched nothing (it names what the estate *does* have, because the cause is
  usually a typo), or an inventory that should have produced targets and did not, which says
  **defect** rather than advice. The sentence is `CollectSummary.message`, printed after the
  counts and stored on the run.
- No rows collected: run `collect --dry-run` and confirm targets and metrics are active and due.
- Connection failures: check target credential names and secret references.
- Missing metric file: confirm the variant `file` in `data/metric_definitions.json` exists under `dbabrain/metrics/collectors/`.
- Command failures: check `target.platform`, `cmd_access.method`, `cmd_access.credential_name`, and `data/users.json`.
- Reports show old data: check `metric_results.collected_at` and whether the metric was skipped by interval rules.

## Config Priority

The metrics app resolves its config file using this chain:

1. `--config <path>` CLI argument.
2. `DBABRAIN_METRICS_CONFIG` environment variable.
3. `config.metrics.json` next to `config.json`, or in the current working directory.
4. `config.json` shared fallback.

The selected source is printed to stderr on startup.

App-specific config file: `config.metrics.json`

## Standalone Mode vs Full-Suite Mode

**Full-suite mode** (default): the app reads `config.json` and `data/db_instances.json` alongside all other apps. `metric_results` are read by the reports and SLA apps from the shared runtime store.

**Standalone mode**: copy `config.metrics.json`, `data/db_instances.json`, `data/metric_definitions.json`, and relevant `dbabrain/metrics/collectors/` files into the folder the app is started from. Point the store at a local path - a standalone layout is the one where `sqlite_path` is still the natural setting, because it has no shared server. The reports and SLA apps will not have access to metric data unless they read the same store.

Required config keys: `log_dir`, plus a resolvable runtime store (`store_config_file`, an inline `store` block, or `sqlite_path`).

## PostgreSQL: catalog, privileges, and the backup metric

The SLA half of this is in [`09_sla_slo_compliance_app.md`](./09_sla_slo_compliance_app.md).

### Least-privilege setup

Use a dedicated login with `CONNECT` on the monitoring database and grant `pg_monitor` where
session, replication, WAL receiver, or settings visibility is required. Catalog-only metrics may
work with fewer rights. Superuser is not required, and no optional extension is. SQL text,
`archive_command`, passwords, and connection strings are never emitted.

```sql
CREATE ROLE dbops_monitor LOGIN PASSWORD '<set-outside-source-control>';
GRANT CONNECT ON DATABASE postgres TO dbops_monitor;
GRANT pg_monitor TO dbops_monitor;
```

Store the password only through the encrypted secret reference `db_instances.json` names — never
in the inventory file itself.

Without `pg_monitor`, the three metrics that list server directories - `LOG_FILE_SPACE`
(`pg_ls_waldir`), `STORAGE_TEMP_SPACE` (`pg_ls_tmpdir`) and `POSTGRES_WAL_ARCHIVE`'s backlog
(`pg_ls_archive_statusdir`) - answer an OK row saying what was unread and to grant `pg_monitor`
(2.2.0). Each call is made inside `query_to_xml`, from its text: PostgreSQL checks `EXECUTE` on
every function of a plan when the plan starts, so a `CASE` around a plain call still failed the
whole statement with 42501.

### Catalog

PostgreSQL SQL supports versions 10 and later; a column a version lacks is read through `to_jsonb`, a
view it lacks is a variant by version. Logical-replication error columns and exact bloat scans are
not collected.

| Metric code | Description | Unit | Source | Role | Min version | Privilege | Cost | Default | SLA domain |
| --- | --- | --- | --- | --- | ---: | --- | --- | --- | --- |
| `POSTGRES_IDENTITY_ROLE` | Version, role, read-only state, uptime | status | settings/functions | both | 10 | CONNECT | LIGHT | enabled | availability |
| `POSTGRES_REPLICATION` | Primary streams or standby replay health | bytes/status | `pg_stat_replication`, recovery functions | both | 10 | pg_monitor | LIGHT | enabled | replication |
| `POSTGRES_REPLICATION_SLOTS` | Activity and retained WAL | bytes | `pg_replication_slots` | primary | 10 | pg_monitor | LIGHT | enabled | replication/capacity |
| `POSTGRES_WAL_ARCHIVE` | Archive successes and failures | count | `pg_stat_archiver` | both | 10 | pg_monitor | LIGHT | enabled | data protection |
| `POSTGRES_BACKUP_LAST_RESULT` | Newest FULL / DIFF / LOG backup, one row per type | hours | `$PG_BACKUP_DIR/base/*_FULL\|_INCR` + `pg_stat_archiver` | primary | 10 | docker + pg_monitor | NORMAL | enabled/30m | backup |
| `INSTANCE_CONNECTIONS` | Connection saturation | sessions | `pg_stat_activity` | both | 10 | pg_monitor | LIGHT | enabled | capacity |
| `LOCK_BLOCKING_SESSIONS` | Who waits for a lock, how long (`pg_locks.waitstart`, 14+; the query's age before, and `wait_measured_by` says so) and behind whom, `head_of_queue` the one who waits for nobody | seconds | `pg_locks`, `pg_stat_activity` | both | 10 | pg_monitor | LIGHT | enabled | performance |
| `POSTGRES_LONG_TRANSACTIONS` | Bounded old transaction detail | seconds | `pg_stat_activity` | both | 10 | pg_monitor | LIGHT | enabled | operational health |
| `POSTGRES_VACUUM_HEALTH` | Tables past their own autovacuum / autoanalyze trigger and not done for a day | count | `pg_stat_user_tables` | both | 10 | CONNECT | NORMAL | enabled/30m | operational health |
| `POSTGRES_XID_WRAPAROUND` | Frozen-XID age: 110 % of the freeze max age WARNING, 1 billion CRITICAL | transactions | `pg_database` | both | 10 | CONNECT | LIGHT | enabled | integrity |
| `POSTGRES_DATABASE_HEALTH` | Size and database counters | bytes | `pg_stat_database` | both | 10 | CONNECT | LIGHT | enabled/15m | capacity |
| `POSTGRES_VACUUM_HORIZON` | The oldest xid held, and by what | transactions | `pg_stat_activity`, `pg_replication_slots`, `pg_prepared_xacts` | both | 10 | pg_monitor | LIGHT | enabled/5m | operational health |
| `POSTGRES_AUTOVACUUM_ACTIVITY` | Autovacuum workers running, all busy for an hour | workers | `pg_stat_activity`, `pg_stat_progress_vacuum` | primary | 10 | pg_monitor | LIGHT | enabled/5m | operational health |
| `POSTGRES_XID_OLDEST_TABLES` | The five oldest tables by frozen-XID age, per database | transactions | `pg_class` | both | 10 | CONNECT | LIGHT | enabled/60m | integrity |
| `POSTGRES_INVALID_INDEXES` | Invalid/not-ready indexes, limited to 50 | boolean | `pg_index` | both | 10 | CONNECT | HEAVY | enabled/nightly | integrity |

High-cardinality queries are bounded and normal collection does not expose query text. Disable any
metric per target with `metrics.metric_overrides.<CODE>.enabled=false`;
`report_policy.disabled_metric_codes` keeps a metric's alerts out of the reports (`["*"]`: every
metric) and no longer stops its collection (0.34.0). Numeric
defaults can be replaced per target with `warning_threshold`, `critical_threshold`, and
`higher_is_worse` under the same override. They grade the number of a row the metric left at OK, LOGGING or
WARNING, and **never overrule a CRITICAL, ERROR or NO_DATA the metric decided itself** (0.26.0): a
database offline that reports `0`, or a failed check, became OK once any threshold existed for the
metric. To lower the alert of such a verdict, say so with `severity_map`, read where alerts
are decided. The PostgreSQL statement timeout is set from the metric
definition's timeout before the SQL runs.

### Against the standard set (2.1.0)

These metrics follow the PostgreSQL docs, Crunchy pgMonitor, awesome-prometheus-alerts, check_postgres and pgwatch -
every number a `params` line stated in the variant's `sql_settings`, every column newer than 12 read through
`to_jsonb` or `current_setting(name, true)` so 10 - 19 parse alike
(`tests/metrics/test_postgresql_metrics_follow_the_standard_set.py`):

| Metric | What it reads and grades |
| --- | --- |
| `POSTGRES_XID_WRAPAROUND` (55) | WARNING past `warning_pct_of_freeze_max_age` (110 %) of it - the forced vacuum is behind; CRITICAL at `critical_age` (1 billion) or past `vacuum_(multixact_)failsafe_age` (14+). `percent_to_wraparound` and `ids_left_before_refusal` in the message. The examples' overrides 150 M / 180 M are 500 M / 1 B |
| `POSTGRES_REPLICATION_SLOTS` (51) | CRITICAL: `wal_status` lost, an `invalidation_reason` (17+), `conflicting` (16+), inactive `inactive_critical_seconds` (a day, `inactive_since` 17+), or inactive holding 10 GB. WARNING: unreserved, `safe_wal_size` under 1 GB, inactive, 1 GB held. No `restart_lsn`: retained WAL unknown, never 0 |
| `POSTGRES_REPLICATION` (49) | the WAL receiver (`pg_stat_wal_receiver`): none running while `primary_conninfo` is set (read for presence only, through `pg_settings`), not streaming, or silent 300 s WARNING; the time behind (`pg_last_xact_replay_timestamp`) graded only while received WAL waits; the primary grades `replay_lag` seconds beside the bytes. One set: 100 MB / 1 GB, 300 / 1800 s |
| `POSTGRES_WAL_ARCHIVE` (52) | from 12 an `archive_backlog` row: the `.ready` files (`pg_ls_archive_statusdir`, pg_monitor) counted, graded on the oldest - 900 s WARNING, 3600 s CRITICAL: a hung `archive_command` neither fails nor succeeds. 10 - 11 run `083`, unchanged |
| `INSTANCE_CONNECTIONS` (3) | client backends against `max_connections - superuser_reserved_connections - reserved_connections` (16+); background processes and hidden rows counted in the message |
| `POSTGRES_LONG_TRANSACTIONS` (53) | client backends only |
| `POSTGRES_VACUUM_HEALTH` (54) | a table past its own autovacuum trigger (threshold + scale factor x reltuples, its reloptions first, capped from 18) and not vacuumed for `stale_warning_hours` (24) WARNING; the same for analyze; one `<db> :: autovacuum_backlog` count. Label *Autovacuum keeping up*; `MAINTENANCE_STATISTICS_AGE`'s PostgreSQL meaning |
| `POSTGRES_TABLE_BLOAT` (78) | the same reading, said to be the dead-tuple backlog (not wasted space); its summary row named for its database (`<db> :: dead_tuple_backlog`) |
| `POSTGRES_INVALID_INDEXES` (57) | WARNING, as `MAINTENANCE_INDEX_USAGE`; from 12 an index with a `pg_stat_progress_create_index` row is left out (`089` for 10 - 11) |
| `PERFORMANCE_WAIT_STATS` (14) | `BufferPin` or `Buffer` - PostgreSQL 19's name for it |
| `PERFORMANCE_WORKLOAD_COUNTERS` (92) | `transactions_rolled_back`, `sessions_abandoned` / `_fatal` / `_killed` (14+) recorded beside them |

New, in the PostgreSQL block of ids (260 - 289):

| Metric | What it reads |
| --- | --- |
| `POSTGRES_VACUUM_HORIZON` (260) | the oldest xid anything holds - a session, a standby's feedback, a slot, a prepared transaction - graded by its age against `autovacuum_freeze_max_age`: 25 % WARNING, 75 % CRITICAL; one `vacuum_horizon` row always, the ten oldest holders LOGGING. Every 5 minutes. A VACUUM at work is no holder, by hand or by autovacuum, nor is a slot that is lost; an autovacuum worker in ANALYZE is one. `holds=` says whose dead rows it keeps: a slot's `catalog_xmin` the system catalogs alone, a session its own database's (2.10.0) |
| `POSTGRES_AUTOVACUUM_ACTIVITY` (261) | the autovacuum workers running: WARNING when all `autovacuum_max_workers` are busy and even the newest has run an hour; each worker LOGGING with its phase and heap share scanned, anti-wraparound or not. Every 5 minutes |
| `POSTGRES_XID_OLDEST_TABLES` (262) | per database, the five tables (or their TOAST tables) holding its frozen-XID age, LOGGING - detail for 55, never a page. Hourly |
| `PERFORMANCE_IO_LATENCY` (19), 16+ | `pg_stat_io` per backend type / object / context in SQL Server's row shape (`reads=`, `io_stall_read_ms=` ...), stored and **not graded** (every row LOGGING) - `POSTGRES_IO_READ_LATENCY_INTERVAL` (371, *Store reads*) grades the reads over the interval; with `track_io_timing` off one LOGGING row saying no time was measured. Before 16 unsupported |
| `SQL_CONFIGURATION` (36) | settings changed from their defaults, one row each (anything that can hold a password or a command reads `hidden`); `pending_restart` WARNING; a digest of the values in the summary |

**Graded between two reads since 2.1.0** (*Store reads*: `POSTGRES_WORKLOAD_INTERVAL`, `POSTGRES_CHECKPOINT_INTERVAL`,
`POSTGRES_IDENTITY_CHANGE`, `POSTGRES_SETTINGS_CHANGE`): a role, timeline or system-identifier change; the
requested-checkpoint share (40 / 70 %), cache hit, rollback share, temp files, deadlocks and session outcomes as rates;
a settings change as an event. Not built: logical replication subscriptions, recovery conflicts graded, the lock table's use, a wasted-space bloat
estimate, pgBackRest / WAL-G backup age.

### `POSTGRES_BACKUP_LAST_RESULT` — a **docker** collector, not SQL

A base backup is a directory on disk, and `pg_stat_archiver` is the only backup fact reachable
over a connection — so this metric reads the filesystem, not the database. WAL archive health
alone does not prove recoverability.

- It emits the same message contract as the SQL Server `BACKUP_LAST_RESULT` (`database=`,
  `recovery_model=`, `backup_type=`, `backup_finish_date=`); both codes are listed in
  `dbabrain.lib.backup_policy.BACKUP_LAST_RESULT_CODES`, so the policy engine and the fleet
  report read them as one metric.
- `PG_BACKUP_DIR` (the target's `collector_env`) must match the `backup_dir` that cluster's backup
  job writes to in `restore_config.json`. A mismatch makes the metric report "never backed up" for
  a cluster that is backed up nightly.
- A cluster dbabrain backs up is answered by the backup catalog, base backups and WAL alike (*Graders*
  above); the directory and the archiver's last moment are the evidence where it takes none.
- It is turned **off** on streaming replicas
  (`metric_overrides.POSTGRES_BACKUP_LAST_RESULT.enabled: false`). A replica holds no base backup
  of its own, so it would truthfully report "never backed up" and paint the fleet card critical
  for a cluster whose backups run on the primary. Backup coverage is a property of the primary.
- `archive_mode` is mapped to the SQL Server recovery model whose meaning matches (`on`/`always` →
  `FULL`, `off` → `SIMPLE`) so one `backup_policy.json` covers every engine — that mapping is what
  makes a stalled archiver an RPO violation rather than silently "not required".

### Not collected yet

Logical replication, restore-test ingestion and exact bloat analysis on PostgreSQL.

## Optional Integrations

The metrics app has no optional integrations. It writes to the runtime store and exits. Other apps (reports, SLA) consume its output independently.

## Running Outside the Repository

- `DEFAULT_DATA_DIR` and `DEFAULT_DEFINITIONS_PATH` come from the tool root in `dbabrain/lib/paths.py`: `DBABRAIN_HOME` when set, else a working directory holding `data/` or `config.json`, else the package's own location (`DBABRAIN_DATA_DIR` moves the data folder alone; the definitions path stays `<tool root>/data/metric_definitions.json`). The metrics CLI has no data-directory flag; set one of those variables when running outside the repo.
- Secrets (`data/encrypted_secret_text.json`, decrypted at runtime with the `--key_base64`/`--key` passphrase or `DBABRAIN_SECRET_KEY`) and inventory (`data/db_instances.json`) are resolved from the `data/` directory via `dbabrain/lib/data_sources/`. Both degrade gracefully to empty if absent — targets relying on them will fail to connect.
