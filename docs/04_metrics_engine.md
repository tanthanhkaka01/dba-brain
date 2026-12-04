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
row while the detail rows stay `LOGGING`. `MAINTENANCE_INDEX_FRAGMENTATION` has always worked this
way; `MAINTENANCE_STATISTICS_AGE` did not until 2026-08-25, and emitted every stale statistics
object at WARNING. On 192.0.2.115 that was **4,232 WARNINGs in one pass** — 1,093 of them over 90
days old, the oldest 953 days, 2,893 stale *and* modified since. `collect_only` kept them out of
the scheduled reports, so nothing alerted; it also meant the finding was never stated anywhere a
person would read, and the one object that mattered was somewhere in the middle of four thousand.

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
`timezone`), not on the host clock. That matters most for the 20 metrics declared `from_hour: 1,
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

`QUERY_STORE_QUERY_ISSUES` scans six hours and runs every fifteen minutes, so until 2026-08-07 it
re-reported everything the scan could still see. One SALESDB query that ran once at 14:28 produced an
identical CRITICAL at 14:32, 14:47, 15:02 … and would have gone on until 20:28 — twenty-four alerts
for one finished statement, with nothing about it changing in between.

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

### A small query on a worse plan, run often (2026-10-02)

Every finding above is about **one execution being huge** — the lowest thresholds are 300 M reads,
1,800 s of CPU, 1,800 s elapsed. On 2026-10-02 four statements of a production calculation engine
were recompiled into a worse plan: ~25 ms became ~1,300 ms, and each ran ~1,300 times in half an
hour. Every caller took ten times longer and the metric reported nothing, because 17,000 reads per
execution is nowhere near any threshold even at a read ratio in the thousands.

`QUERY_PLAN_REGRESSED_FREQUENT` is the finding for that. It needs all three:

| Leg | WARNING | CRITICAL |
| --- | --- | --- |
| executions of this plan in the recent rows | ≥ 20 | ≥ 20 |
| CPU the query's **bad plans together** burned in the recent rows (`query_bad_cpu_sec`) | ≥ 300 s | ≥ 1,200 s |
| its recent average CPU ÷ the cheapest **other** plan of the same query (`cpu_ratio`) | ≥ 5 | ≥ 10 |

A *bad plan* is one with ≥ 20 recent executions at the warning ratio or worse; the CPU leg sums them, so a statement that flips between several bad plans is judged on what it burned in all of them (2026-10-03). Replayed on the 2026-10-02 production data at 13:05, one query burned 307 s on two bad plans (210 + 97) and was missed plan by plan. The finding is reported once per query, on its heaviest bad plan; the message carries `query_bad_plan_count` and `query_bad_cpu_sec` beside that plan's own `recent_total_cpu_sec`, and the server page's Query Store findings show the query's total when there is more than one plan. Replayed at 07:05, 08:05, 09:05 and 11:05 the sum changed no verdict.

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
iterating those would store identical rows once per database. The six that read a per-database
catalog carry the flag (the four above, `MAINTENANCE_INDEX_USAGE` and `SECURITY_DATA_ENCRYPTION`);
the rest deliberately do not.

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

**`tempdb` is excluded from the cursor (2026-08-13).** It is recreated from `model` at every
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

Since 2026-08-05 there is a `legacy_2008r2` variant. The single `sqlserver_all` variant used
`TRY_CONVERT`, which is 2012+ and fails the whole batch at compile time, so the metric had been
switched off on the two 2008 R2 instances — an instance whose integrity is least likely to be
checked was the one not being asked. The rewrite converts one value at a time inside the cursor
rather than in a set-based `CASE`: a guard and a conversion in the same `CASE` are not ordered, so
one unparseable value would raise 241 and take every row with it. `CONVERT` is pinned to style
`121` because `dbi_dbccLastKnownGood` comes back as `'yyyy-mm-dd hh:mm:ss.mmm'`, a shape that
`datetime` reads through the session `DATEFORMAT` — under `dmy` the age would be silently wrong by
up to eleven months.

## Truncation must never be silent

The shared result cap is 100 rows (`sql_execution.MAX_RESULT_ROWS`), sized for a Telegram-shaped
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
derives three facts — a count, the newest timestamp, the top 3 event ids — and used to read the
whole 24h window to get them. On 2026-08-09 the four AX servers `192.0.2.116-119` logged ~26,000
`Dynamics Server Azure` event 117 records in 24 hours; `@(Get-WinEvent ...)` materialised all of
them and the metric blew its 60s timeout **22 consecutive times per host**, so the event-log check
was blind exactly while the event log was screaming — the same shape of failure as the ungraded
I/O metric above. Both variants now read at most `OS_EVENTLOG_MAX_EVENTS` (default 500) of the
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
Dividing them gives an average over that whole period, and the reports showed it as the current
value: on 192.0.2.250 the engine started 2025-10-27, so a 95.97 ms write latency was nine
months of history. One bad afternoon last winter keeps the tile red forever, and a problem starting
this morning is diluted to invisibility by the good months behind it.

Read `PERFORMANCE_IO_LATENCY` with that in mind. `019_sqlserver_io_latency.sql` (both variants)
grades itself on that average, at **200 ms warning / 500 ms critical** — so it catches a file that
has been slow for as long as the instance has been up, and it does not catch a spike. The raw
counters (`io_stall_read_ms`, `io_stall_write_ms`, `reads`, `writes`, `counters_since`) are still
carried through to the message - and from 2026-10-26 the report pages difference them into the last
hour, which is what they grade (`docs/06`, *Disk latency and page life expectancy*); the collector
itself is unchanged. Oracle's two variants (`v$filestat`, 9i+ and 8i) write the same five fields
from that day, the stall in milliseconds (`readtim` / `writetim` are centiseconds, and stay 0 where
`timed_statistics` is off - as on the estate's 8i servers).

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

**PostgreSQL, sampled (1.162, 2026-10-16).** PostgreSQL keeps no cumulative wait counters - only
`wait_event` at the instant it is read - so `014_postgresql_wait_stats.sql` reads the active client
sessions ten times, half a second apart, inside one statement, and counts: a session seen in
`DataFileRead` at 7 of 10 samples spent about 70% of the sample reading pages (`metric_value` is that
share of the span, in seconds). The samples are independent only because each one calls
`pg_stat_get_activity()` with an argument that depends on the sample row, after its own `pg_sleep`
and `pg_stat_clear_snapshot()`: a function in `FROM` with a constant argument - the
`pg_stat_activity` view - is materialised once and rewound, which is why the first attempt (14 reads,
2026-10-15) returned the first sample 14 times. The grading is SQL Server's: fewer than 2 sessions
waiting on average is idle and OK (the floor's minimum - PostgreSQL cannot read its CPU count from
SQL); WARNING when the top wait is I/O, `LWLock`, `BufferPin` or `SyncRep` and holds 50% of the
sampled waits; `Lock` ranked as evidence, never graded; `Client`, `Timeout`, `Extension` not the
server waiting; an active session with no wait event is on CPU, reported and not graded - there is no
run queue to read. Run on the `.251` lab against a staged advisory-lock wait and on copies fed
synthetic samples.

`PERFORMANCE_IO_LATENCY` has the same defect and still grades on the since-boot average. It was
not given the same treatment, because the answer turned out to be the section below instead: an
in-query sample gives one file's latency over five seconds, and the question actually being asked
of I/O — *how much did this instance read and write in the last hour* — is a sum over every file
that no single execution can produce cheaply. `PERFORMANCE_WORKLOAD_COUNTERS` carries that sum.

### Why the store-backed interval version was withdrawn

Between 2026-08-10 and 2026-08-11 the collector graded `PERFORMANCE_IO_LATENCY` on the **interval**
between two *stored* samples instead, which does catch spikes: on 192.0.2.115 the cumulative average read
12.84 ms while single 15-minute intervals reached 269 ms and 1736 ms, every one stored green.

It was removed on 2026-08-11 anyway, and the reason is worth keeping: making it work took a policy
module, a config file, a store lookup and a `if metric.metric_code == ...` branch in the collector
— per-metric machinery, for one metric, in the layer every metric passes through. A metric is
collected and it grades itself, in its SQL or its command. That is the contract, and one metric is
not a reason to bend it.

If interval **grading** returns, it returns as a capability **any** cumulative metric can declare
in `metric_definitions.json` — with severity coming from the existing per-target
`warning_threshold` / `critical_threshold` overrides, not a policy document of its own. That has
not happened and is not what the section below is.

### Interval *reporting*, which is a different thing

Added 2026-09-03, and deliberately on the other side of the line the withdrawal drew. Three
collectors record cumulative counters and grade **nothing**; the arithmetic lives in
`dbabrain/lib/interval_rates.py` and runs in the **report**, not in the collector. No policy module,
no store lookup in the collect path, no per-metric branch, and no metric's severity depends on it.
A collector that records a number and never judges it is the same shape as `PAGE_LIFE_EXPECTANCY`.

| Metric | Source | Cadence | What it carries |
| --- | --- | --- | --- |
| `PERFORMANCE_WORKLOAD_COUNTERS` | SQL Server: `sys.dm_os_performance_counters`, `sys.dm_resource_governor_resource_pools`, `sys.dm_io_virtual_file_stats`, `sys.dm_os_ring_buffers`. Oracle 10g+: `v$sys_time_model`, `v$osstat`; 8i/9i: `v$sysstat` | 900 s | SQL Server: 27 totals - CPU ms (only where the pools count it, below), batch requests, transactions, compilations, page lookups, physical page reads/writes, read-ahead, checkpoint and lazy-write pages, full scans, page splits, work files/tables, lock waits and lock wait ms, deadlocks, log flushes and log bytes, and the instance-wide sum of file reads/writes, bytes and stalls - plus three scheduler-monitor **gauges** (`sql_cpu_pct_sampled`, `host_cpu_pct_sampled`, `cpu_sample_minutes`). Oracle: `cpu_usage_ms` (DB CPU + background cpu time), `host_busy_ms` / `host_idle_ms`. Every message carries `cpu_count`, `schedulers_online` (the CPUs the engine may use) and `edition` |
| `PERFORMANCE_QUERY_STATS_TOTALS` | `sys.dm_exec_query_stats` | 1800 s | CPU, elapsed, logical reads/writes, physical reads, executions — plus `cached_plans` and `cache_baseline_minutes`, which are gauges and are marked as such |
| `PERFORMANCE_WAIT_TOTALS` | `sys.dm_os_wait_stats` | 900 s | cumulative wait ms for a **fixed** watch list, plus `lock_waits` (every `LCK_M_*` together) and `all_waits` (every non-benign wait, the denominator for a share) |
| `PERFORMANCE_MEMORY_GAUGES` | `sys.dm_os_performance_counters`, `sys.dm_os_sys_memory`, `sys.dm_os_process_memory`, `sys.dm_os_memory_brokers` | 900 s | 16 **gauges**, not totals: total/target server memory, the data/stolen/free split, memory grants pending and outstanding, page life expectancy plus the per-NUMA-node minimum and node count, host physical and available memory, the two low-memory flags, and how many memory brokers are being told to shrink |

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
- **…and only where the pools count it (2026-10-16).** Resource Governor is an Enterprise feature:
  on Standard, Web and Express the DMV lists the internal pool alone and its total never moves (0, 0,
  0, 1 and 3 ms since startup on the five such instances measured), which put *CPU used 0.0%* on a
  busy ERP instance for weeks. `cpu_usage_ms` is written only when the `default` pool is listed
  (`pools_account_cpu=1` in the message). Every edition also writes the scheduler monitor's
  per-minute readings from `RING_BUFFER_SCHEDULER_MONITOR`, averaged over the 15 minutes since the
  previous collection - the SQL Server process's share of the host, and the host's busy share
  except on Linux, where SystemIdle reads 0. Those are gauges, listed in `workload.GAUGE_ITEMS` and
  never differenced. `schedulers_online` is the `VISIBLE ONLINE` count: Standard stops at 24 cores,
  so a 60-CPU host gives SQL Server 48, and a percentage of 60 reads 80 at full load.
- **Oracle: CPU, then throughput (1.171, then 1.149's port, 2026-10-16).** From 10g
  `v$sys_time_model` holds DB CPU and background cpu time in microseconds and `v$osstat` the host's
  BUSY_TIME and IDLE_TIME in hundredths of a second - in-memory V$ views, not AWR, so no Diagnostics
  Pack. 8i and 9i have only `v$sysstat` *CPU used by this session*, which counts a call when it ends.
  `schedulers_online` is the instance's `cpu_count`, held to 16 on Standard Edition 2 and 2 on Free
  and Express. The rest of `v$sysstat` goes under the table's keys where it means the same thing -
  `transactions` (user commits + rollbacks), `page_lookups` (session logical reads), `page_reads` /
  `page_writes`, `log_bytes_flushed` (redo size), `log_flushes` (redo synch writes), `logins`,
  `deadlocks` (enqueue deadlocks), `sql_compilations` (hard parses), `workfiles_created` (disk sorts),
  `io_*` (physical read / write total requests and bytes, 10g+) - and under its own where SQL Server
  has none: `user_calls`, `executions`. Run on the `.251` 26ai Free lab (2 of 4 CPUs, 19 rows); the
  8i file run there too for its syntax, not on 8i - the bridge was down that day.
- **PostgreSQL: `075_postgresql_workload_counters.sql` (1.149's port).** `pg_stat_database` summed
  over the cluster: `transactions`, `page_lookups` (blks_hit + blks_read), `page_reads`, `rows_read`,
  `rows_written`, `temp_files` / `temp_bytes`, `deadlocks`, `logins` (`sessions`, 14+, read through
  `to_jsonb` so 10 - 13 parse); `io_reads` / `io_stall_read_ms` only with `track_io_timing` on - off,
  `blk_read_time` is a flat 0 the page would print as a measured latency; `log_bytes_flushed` from
  `pg_current_wal_lsn()` on a primary only. `counters_since` is the later of the postmaster's start
  and the newest `stats_reset`. No CPU - PostgreSQL keeps none; it comes from `OS_CPU_COUNTERS`.

`PERFORMANCE_QUERY_STATS_TOTALS` is the expensive one and runs at half the others' cadence for a
measured reason. Aggregating the plan cache scans it: on one measured instance — 86,400 cached plans, 70,109
with statistics — it exceeded the 60-second timeout on three consecutive runs on 2026-09-03, while
the same query returned in 0.4 s once warm. Raising the timeout is the wrong fix; holding a
plan-cache scan open on a production instance for minutes is worse than a missing reading. An
instance where it keeps timing out is telling you about its own plan cache (`optimize for ad hoc
workloads`); disable it for that target through `metric_overrides` until that is fixed.

All four are `report_policy.collect_only` (a counter that ticks is not an alert) **and**
`chart_summary_only` (a since-boot total plots as a straight ramp, on every item). What renders
them is the Workload section of `server-metrics.html` and the workload chips on
`database-inventory.html` — see `docs/06_reports_app.md`.

#### Attribution: `PERFORMANCE_LOG_BY_DATABASE` and `PERFORMANCE_TOP_QUERIES`

Added 2026-09-11, when one instance's Workload section showed WRITELOG at 36% of its waits and the
plan cache at 2.8M executions in 15 minutes — and could say neither which database wrote the log
nor which statements did the work. Same contract as the three counters above (raw, cumulative,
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
  everything after `text=`. 200 characters, decided with the operator: the page is served and ad
  hoc statements carry literal values.
- **Two things the engine does not have, stated rather than approximated.** No DMV attributes log
  bytes to a procedure — logical writes per query is the proxy, and the page calls it that. And no
  DMV keeps a latency distribution, so there are no P50/P95/P99: min and max per execution since the
  plan was cached is a spread and is labelled as one. Real percentiles need an Extended Events
  session on each instance; that was declined on 2026-09-11 as DDL on production.

#### `PERFORMANCE_MEMORY_GAUGES` is the same shape and the opposite arithmetic

Added 2026-09-11, when the per-server page was asked why it had CPU, I/O, waits and workload and
nothing about memory — so every memory question about this estate was being answered by running a
DMV by hand.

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

`sql_execution.MAX_RESULT_ROWS` (100) is the shared default and is right for a signal metric: a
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
that held used to print the same line up to six times (2026-12-03).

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

**Per-target tuning still wins.** `metrics.severity_map` (target-level, metric-level or item-level
in `db_instances.json`) is applied *after* this grading, so an instance that is *expected* to
refuse every connect — a mounted Data Guard physical standby answering ORA-01033 — can be remapped
to `LOGGING` without weakening the metric for the rest of the estate. The target-level map is
written by `common.cli metric-severity` with `"metric_code": "*"` (2026-10-22, for two lab VMs the
operator switched off), with its reason in `metrics.severity_map_note`; a metric's or an item's own
map still wins over it key by key.

Today only `INSTANCE_STATUS` is `CRITICAL`/`CRITICAL`; every other metric in the catalog is
`WARNING`/`WARNING`. `INSTANCE_STATUS` is one multi-engine metric with SQL Server, Oracle, MySQL
and PostgreSQL variants, so that setting covers every engine at once.

## Where a metric runs: `common.cli metric-batch` (0.24.0)

`metrics` decides; `common` runs. Deciding is this app's: which metrics are due, the file that fits
the target, a script's environment and `env_secrets`, the password, the argv of a local script -
and what an answer means: the JSON-rows contract, the phase that grades a failure, the severity map,
the stored row. Running is an operation, and operations are `common`'s (rules R03, R10): the
driver connect, the per-database walk, the 8i bridge, a script over SSH/WinRM or on this machine.

A target's due metrics go to `common.cli metric-batch` **as one process** - still one after
another, in catalog order, inside it - because a process per metric was measured at 43-138 s of
interpreter start-up a pass (`tests/test_app_common_imports.py`). **A windowed metric runs in a
batch of its own**, so the minutes a CHECKDB takes never hold the quick metrics' rows back from the
store. Each row is stamped with when *its* metric started, not the batch. A batch that does not
answer at all - a driver hung below its own timeout - fails its items with the reason after a
bound well past what its items may take, where in-process it held that server's worker for the rest
of the pass.

`tests/test_metric_outcomes_survive_the_batch.py` was written against the in-process code before
the move, its 23 scenarios held to the rows that code stored; it holds 24 now. The request, the answer and the item
kinds: [`13_common.md`](./13_common.md) → `metric-batch`.

### A server that does not connect is one row, not one per metric (1.5.0, 1.457)

A SQL Server at an address that answered nothing gave `INSTANCE_STATUS` CRITICAL and a WARNING
`CONNECT_FAILED` row for every other SQL metric due - ~36 on a new install - each after its own
connect attempt (ODBC, then pymssql, each to its timeout): over a minute a pass, and an alert per row,
for one fact. Three things now hold it to one row, and cost a server that answers nothing:

- **A batch asks a refused target once.** Inside `metric-batch`, a connect that failed is remembered
  for the rest of that batch, by database: the later items answer the same failure - same message,
  `connect` phase - without asking again. The next batch asks afresh. A PostgreSQL database that refused
  stands for itself only (`tests/test_a_target_that_does_not_connect_is_asked_once_per_batch.py`).
- **The availability batch goes first.** A server's batch of category `availability` (where
  `INSTANCE_STATUS` is) runs before its other batches; those wait for that one batch only - never for
  another server, never for a slow category - and if it met a refused connect (`Connection failed:`,
  `Credential not found`, `Credential could not be resolved` on a whole read, never a statement that
  failed after connecting or one database of a walk), the server's other **SQL** metrics are not run
  this pass: no row, so they stay due and the next pass asks again, and the coverage shows them not
  collected. The OS metrics go onto the host another way and still run.
- **One batch's refusals are one row.** The SQL metrics of one batch that all met the same refusal
  keep one row - the CRITICAL one, `INSTANCE_STATUS`'s - and the rest are left due.

The run's message says it first: `SKIP unreachable server=<id> sql_metrics=<n>: <the failure>`. Measured
on a new install against an address that answers nothing: 36 rows and over 60 s before, 1 row and
1-2 s after (`tests/test_metric_collection_parallelism.py`, the gate tests).

## Package / Files

- `dbabrain/metrics/` - `batch.py` sends a target's prepared items; `executor.py` prepares a SQL
  metric and reads its answer; `collector.py` decides and grades
- `dbabrain/common/metric_batch.py` - where the items run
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

Metric files live under `dbabrain/metrics/collectors/`. SQL collectors execute `.sql` files. Command collectors execute script variants selected by `target.platform`; `target.cmd_access.method` decides whether execution is `local`, `ssh`, or `winrm`.

Four collector transports are defined (a metric declares exactly one via `collector_type`):

| `collector_type` | What it collects | How it runs | File/variant |
| --- | --- | --- | --- |
| `sql` | Database-engine metrics (SQL Server, Oracle, MySQL, PostgreSQL, …) | Connects to the DB and runs the per-engine `.sql` variant (direct, or the legacy Oracle tool for `sql_access.method="api"`/`"subprocess"`) | per-engine `.sql` under `dbabrain/metrics/collectors/<engine>/` |
| `cmd` | OS metrics, **Windows and Linux** | Runs the per-platform script (`.ps1`/`.sh`) `local`, `ssh`, or `winrm` per `cmd_access.method` | per-platform script under `dbabrain/metrics/collectors/os/{windows,linux}/` |
| `docker` | Per-**container** stats (CPU/memory/net/block IO, status, restarts) for a DB-in-Docker target | Runs the metric's script with the target's `container_name` in `$DOCKER_CONTAINER`; transport mirrors `cmd` — local against the worker's mounted `/var/run/docker.sock` by default, or shipped over **SSH** when the target declares an `ssh` `cmd_access` (a remote docker host, e.g. a cloud VM). `collector_type` stays `docker` (not `cmd`) so it is enable/disabled independently of OS metrics | a `.sh` script named by the metric's `file` - `docker/009_docker_container_stats.sh`, and the engines' own under `oracle/` and `postgresql/` (`ORACLE_BACKUP_HEALTH`, `ORACLE_RESTORE_VALIDATION`, `POSTGRES_BACKUP_LAST_RESULT`, `POSTGRES_SERVER_LOG`) - same JSON contract as `cmd` |
| `k8s` | *(reserved)* Kubernetes pod/workload metrics | *not implemented yet* — the type is recognized and any `k8s` metric is skipped cleanly | a script directory alongside the others, not created yet |

Remote execution mechanisms such as SSH and WinRM are target **execution methods** (`cmd_access.method`), not collector types.

**Containerized DBs (Docker).** A database running in a Docker container on a host is modeled as
three concerns, kept separate so nothing is double-collected:

1. **Host OS once** — add a single OS-only target for the VM (`db_type: null`, `platform: linux`,
   `cmd_access.method: ssh`) so CPU/RAM/disk/network/load are collected once for the whole host.
2. **Per-container stats** — each DB-in-Docker target sets `container_name` and gets the
   `docker` metric (`DOCKER_CONTAINER_STATS`); a target with no `container_name` skips docker metrics
   - except one that declares `"host_fallback": true` (2026-10-16), which on a target with no
   container and an **SSH** `cmd_access` runs the same script on that host, without
   `DOCKER_CONTAINER`, and is switched off with the target's `cmd` collectors since it logs into the
   host. `POSTGRES_SERVER_LOG` is the one: a container's `docker logs`, a host install's log files.
   Its `restart_count` row warns while a restart is news: Docker's count only grows, so it warned on
   every pass for months after one restart. Since 0.26.0 it is WARNING while the current run started
   less than `DOCKER_RESTART_WARN_MINUTES` ago (default 60; set it in the target's `collector_env`),
   and OK after - the count still in the message (review 0.25.0, F3.4).
   **What 100 % is, and the disk (2026-10-26).** `docker stats` counts CPU in CPUs, so the `:cpu`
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
- every variant of the metric has to declare it - `tests/test_a_lock_manager_too_large_to_scan_is_not_scanned.py`
  applies each metric's settings to each of its supported variant files;
- **a number that is one engine's goes on that engine's variants**: a variant may state its own
  `sql_settings`, written over the metric's when that variant runs (`collector._sql_settings_for`).
  `LOCK_TRANSACTION_HOLDERS`'s limits are on its SQL Server variants since 0.30.0: stated for
  the metric, they failed its new PostgreSQL and Oracle files, which have no lock manager to guard.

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
`tests/test_an_idle_session_holding_an_application_lock_is_graded_by_its_idle_time.py` holds the
contract in both variants.

### A transaction log that cannot grow (0.30.0)

`LOG_FILE_SPACE` emits only `LOGGING` or `OK` for a log that can still grow, whatever its percent used.
That is a deliberate operator decision (2026-10-15: *"the log can still grow, which is why it was lowered to
LOGGING; disk full is the CRITICAL"*): an autogrowing log extends onto the volume, and full disk capacity is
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
`tests/test_a_log_that_cannot_grow_is_graded.py` holds the contract across both variants. Run on the `.251` lab
(17.00, 2026-10-15), both files: a scratch database whose 8 MB log had `FILEGROWTH = 0`, filled to error 9002, read
`CRITICAL`, `log_can_grow=0`, `log_reuse_wait=LOG_BACKUP`; the growable logs beside it read `OK`, `log_can_grow=1`.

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

Contract and grading are held offline by `tests/test_oracle_collectors_are_wired_and_graded.py`. Run on the
`.251` lab (Oracle AI Database 26ai, 23.26, from the PDB `FREEPDB1`, 2026-10-15): all six files compile and
answer, and the five wired metrics run through `collect --test-run` on the `oracle_11g_plus` variants.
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
  Extended Events session on each instance, which was declined on 2026-09-11 as production DDL. Each interval is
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
  on an unconfigured cluster fail at parse time. Access is guarded via `to_regclass('pg_stat_statements')` and
  dynamic execution through `query_to_xml`, unpacked with `xmltable`. If the extension is missing, the collector
  emits a single `pg_stat_statements` row with value `NOT_INSTALLED` and status `LOGGING` explaining configuration
  steps ("not configured is a state, not a failure"). When present, it emits an `all_statements` cluster total
  plus the union of the top 25 statements by `total_exec_time` and top 25 by `calls`. Messages carry `counters_since`
  from `pg_stat_statements_info.stats_reset` (PostgreSQL 14+) falling back to `pg_postmaster_start_time()`, and a
  200-character SQL text snippet with every `=` spaced out (` = `) positioned strictly last.

## Supported Database Engines

SQL collectors dispatch by the `db_type` in `db_instances.json`; each engine uses its own driver and per-engine SQL variant under `dbabrain/metrics/collectors/<engine>/`:

| `db_type` | Python driver | SQL variants |
|---|---|---|
| `sqlserver` | `pyodbc` (falls back to `pymssql`) | `dbabrain/metrics/collectors/sqlserver/` (+ `legacy_2008r2/`) |
| `oracle` | `oracledb` thin; `sql_access.method="api"`/`"subprocess"` routes through the legacy 8i tool, which is installed separately (see [`13_common.md`](./13_common.md) → `oracle_bridge`) | `dbabrain/metrics/collectors/oracle/` (+ `legacy_8i/`) |
| `mysql` | `pymysql` (falls back to `mysql-connector-python`) | `dbabrain/metrics/collectors/mysql/` |
| `postgresql` | `pg8000` (pure-Python) | `dbabrain/metrics/collectors/postgresql/` |

**The selection rule itself is shared, not private to this app.** Since 2026-08-19 the
db_type/platform/version filter lives in `dbabrain/lib/target_profile.py`
(`candidate_variants` / `select_variant` / `version_matches`) and `metrics/collector.py` calls it.
It moved because it was the *only* version-aware tool selection in the tree, and being an app's
private function is what stopped `common.cli run-sql` from reproducing a collector run on an 8i or
2008 R2 target by hand. Behaviour
is unchanged, including the two rules worth keeping in sight: an `unsupported` variant is skipped
rather than selected, and with no `major_version` stated the metric's own `path` wins, then the
**last** supported variant (the catalog is written oldest-first).

**A variant's version bounds are a promise the SQL has to keep.** `min_major_version` /
`max_major_version` pick the file; nothing validates that the file actually runs on the versions
it claims. `LINKED_SERVER_STATUS` shipped one variant named `sqlserver_2008r2_plus` with
`min_major_version: 10`, holding SQL that used `CONCAT()` and `sys.fn_hadr_is_primary_replica()`
— both 2012-and-later. Every hourly run on the two 10.50 instances failed at compile time with
*"'CONCAT' is not a recognized built-in function name (195)"*, and because a compile error fails
the **whole batch**, the metric returned nothing at all rather than partial data. When adding a
2008 R2 floor, write the `legacy_2008r2/` file and raise the modern variant's floor to 11; a
2012+ feature reachable from a `min_major_version: 10` variant is a metric that never runs.
The opposite drift is quieter: a field added to the modern file and not to its 2008 R2 twin. 0.25.0
added `client_ip=` to every collector joining `sys.dm_exec_connections` and left the twins, so 144
of 214 sleeping-transaction rows on 2026-09-30 named no address; 0.26.0 added it to
`legacy_2008r2/024`, and `tests/test_every_sqlserver_session_collector_names_the_client_address.py`
holds both folders to it. (`legacy_2008r2/009` counted per database and named no session until
0.26.0 brought it to the current file's head-blocker shape; on 10.50 it counts `open_tran` from
`sys.dm_tran_session_transactions`, because `sys.dm_exec_sessions.open_transaction_count` is 2012+.)
The first rule keyed on the join and so missed the collectors that had none:
`004` (long-running requests) and `026` (long-waiting or rollback) held the join only in a
commented-out draft, and a `QUERY_LONG_RUNNING` alert of 2026-10-01 named `host=hrms-backend` and
no address. Both join the request's own connection now (`c.connection_id = r.connection_id`), and
the guard holds every collector whose live SQL writes `host=` to write `client_ip=` too.
Verify with `run-sql` and `"autocommit": true` against a real instance of that version — see
[`13_common.md`](./13_common.md).

### Availability and capacity checks added in 0.30.0 (items 1.135 - 1.150, 1.155, 1.159 - 1.161, 1.164 - 1.166)

Thresholds approved by the operator on 2026-10-15 (1.135 - 1.145; the rest built as the plan
proposed them when the operator said to go on, the same day); each is a `DECLARE` (SQL Server)
or a `params` / `thresholds` CTE (Oracle, PostgreSQL) on its own, never a literal in a `CASE`.

| Metric | Engine | What is graded |
| --- | --- | --- |
| `DATABASE_STATUS` | SQL Server | **The system databases too** (`master`, `model`, `msdb`, `tempdb` were left out by `database_id > 4`): not `ONLINE` = CRITICAL. One more row, `sql_agent_service`, from `sys.dm_server_services`: not `Running` = CRITICAL; Express (no Agent) and builds before 2008 R2 SP1 (no DMV - read through dynamic SQL) are LOGGING. **On Linux** Agent is off until `mssql-conf` enables it and still reads `Stopped`; what the OS leaves out is not an outage (the operator, 2026-10-15), so a Linux instance (`@@VERSION`) whose Agent is not running is OK, `Not enabled` - unless an enabled job with an enabled schedule waits for it, which never runs and stays CRITICAL. A login that cannot read msdb leaves it OK with `scheduled_jobs=unreadable` |
| `SQL_AGENT_JOB_INVENTORY` | all | No job at all is OK (`empty_result_is_ok`), not NO_DATA: no Agent on Linux or Express, and many Oracle schemas schedule nothing |
| `INSTANCE_CONNECTIONS` | SQL Server | A second row, `connection_limit_ratio`: user sessions against `user connections` - >= 90 % CRITICAL, >= 80 % WARNING; `0` (the engine's own 32,767) is no ceiling and LOGGING. Graded on that row alone; the `server` row grades blocking as before |
| `LOG_RECENT_CRITICAL` | SQL Server | Severities **19 and 20** join the critical class (21 - 25, 823 / 824 / 825, corruption, stack dumps, out of memory), declared once in `@critical_types`. **CRITICAL only within `@critical_recent_minutes` (120)** of the error - the metric runs hourly and read 24 h, so one error paged all day; older but inside the 24 h it is WARNING, still in the report. `critical_errors_recent=` and `recent_window_minutes=` follow `critical_errors_24h=` in the message. Two types sit outside the critical class, ahead of the severity tests, and are WARNING within the day (0.36.0). `ERROR_18056_SESSION_RESET` is a pooled session the engine could not reset, severity 20 but no server fault. `RECOVERY_SET_SIMPLE` is message 5084, a database set to SIMPLE recovery: its LOG backups leave the backup policy without a word and point-in-time restore is gone (1.219) |
| `PERFORMANCE_WAIT_STATS` | SQL Server | **Worker starvation on its own row, `threadpool`, at any rank** - it was CRITICAL only as the top wait. THREADPOOL waiters and the schedulers' work queue are read at both ends of the 5 s sample: any THREADPOOL wait, or a queued task at either read, WARNING; waiters or a queue at both reads, or THREADPOOL time >= `@threadpool_sustained_pct` (100) % of the sample, CRITICAL. Always emitted, so it clears. The top-wait row no longer grades THREADPOOL (`graded_on=threadpool`): one condition, one alert |
| `MEMORY_GRANTS_PENDING` (102) | SQL Server | Queries waiting for workspace memory, read twice 5 s apart inside one run (`WAITFOR`), because a collector remembers nothing between runs: > 0 in both samples WARNING, > 5 in the second CRITICAL; `RESOURCE_SEMAPHORE` waiters now in the message |
| `PERFORMANCE_IO_LATENCY_INTERVAL` (104) | SQL Server | **I/O latency now**, not since the engine started: the file stats read twice 10 s apart inside one run (014's pattern), per database and file type, at least 20 operations to be graded. A log is graded on its writes - every commit waits for them - >= 50 ms CRITICAL, >= 20 ms WARNING; a data file on its reads - a buffer-pool miss waits for each - >= 200 / 50 ms. Data-file writes are in the message and not graded: the checkpoint issues them in bursts nobody waits for, and their stall measures the queue. `PERFORMANCE_IO_LATENCY` keeps its cumulative per-file rows, which the reports difference |
| `POSTGRES_XID_WRAPAROUND` | PostgreSQL | Two rows per database, `<db> :: xid` and `<db> :: multixact` (`mxid_age(datminmxid)` against `autovacuum_multixact_freeze_max_age`): >= 90 % CRITICAL, >= 75 % WARNING |
| `POSTGRES_REPLICATION` | PostgreSQL | The primary's view of each standby (`pg_stat_replication`): replay lag in bytes >= 1 GB CRITICAL, >= 100 MB WARNING; `sent_lsn` in the message. A standby grades its own lag at 100 MB / 10 MB, as before - the two views use different numbers. A primary with no standby is OK |
| `POSTGRES_CHECKPOINT_PRESSURE` (103) | PostgreSQL | **Recorded, not graded.** The requested share of checkpoints, from `pg_stat_checkpointer` (17+) or `pg_stat_bgwriter` (10 - 16), two variants by version. The counters run since `stats_reset` (`counters_since`), and a share since a reset weeks ago says nothing about now; the approved rule (>= 40 % WARNING, >= 70 % CRITICAL) applies to an interval - two collections subtracted - which nothing computes yet. `collect_only` |
| `PROCESS_LIMIT` | Oracle 9i+ | `v$resource_limit` for `processes` and `sessions`: >= 90 % CRITICAL, >= 80 % WARNING, `UNLIMITED` not graded. **Inside a PDB that view answers no rows**: the limits are read from `v$parameter` and `v$process` / `v$session` are counted (no high-water mark), and `source=` says which |
| `LOG_FILE_SPACE` | Oracle | Configured archive destinations (`v$archive_dest`): not `VALID` = CRITICAL with the error; `INACTIVE` / `DEFERRED` are not failures. 10g+ inside `007` beside the FRA; 9i in `110` |
| `DATABASE_STATUS` | Oracle 12c+ | A PDB not open `READ WRITE` (but `PDB$SEED`) = CRITICAL on a primary; on a standby `MOUNTED` / `READ ONLY` is normal. `session_container=` names the container the session is in. 9i - 11g have their own variant, with no `v$pdbs` |
| `STORAGE_TEMP_SPACE` | Oracle 9i+ | Temp space **in use now**, from `v$tempseg_usage`, against the temp files' size to `maxbytes`: >= 95 % CRITICAL, >= 85 % WARNING. It read `v$temp_space_header`, whose "used" is extents allocated and never handed back - near 100 % for good |
| `STORAGE_TEMP_SPACE` | PostgreSQL 12+ | **Temp files in use now** (1.149's port, 2026-10-16): PostgreSQL has no temp area to be full - a spill goes to `pgsql_tmp` on the data filesystem - so the same 95 / 85 % are read against what it does enforce, `temp_file_limit`, **per process**: the backend with the most temp files (`pg_ls_tmpdir` per tablespace, its pid from the file name `pgsql_tmp<pid>.<n>`). With no limit (-1, the default) one OK row with the total, the backend count and the largest backend. A parallel query's shared file sets are directories `pg_ls_tmpdir` does not list - undercounted. The cumulative side (temp files and bytes per hour) is the Workload table's. Before 12, unsupported. Needs `pg_monitor` |
| `STORAGE_DATA_FILE_SPACE` | Oracle 9i+ | **The tablespace is graded, not the file**: Oracle puts an extent in any file of a tablespace with room, so one full file beside two that can grow is no incident. One graded row per tablespace (`scope=tablespace, name=`, 95 / 85 % of the capacity to `maxbytes`), and the per-file rows as before, LOGGING - the server page lists each tablespace's datafiles from them and the fleet page sums their `current_mb` into the database's size, so the tablespace row carries neither `tablespace=` nor `current_mb` |
| `DATABASE_USER_PERMISSIONS` | Oracle 12c+ | Oracle's own accounts are left out by `dba_users.oracle_maintained`, not by a list of names: the list missed every account added since (`GGSHAREDCAP`, `SYSBACKUP` read WARNING on 26ai). 9i - 11g have no such column and keep the list (`061_..._11g.sql`) |
| `DATABASE_SUSPECT_PAGES` | PostgreSQL 12+, Oracle 10g+ | **Corruption on every engine**, not SQL Server's only. PostgreSQL: `pg_stat_database.checksum_failures` per database (the shared catalogs named) - the counter only grows, so graded by `checksum_last_failure`: within 30 days (SQL Server's own window) CRITICAL, older LOGGING; a cluster without data checksums is one LOGGING row. Oracle: `v$database_block_corruption` - what RMAN found and has not seen repaired - per file and type: NOLOGGING WARNING (unrecoverable from an older backup, not damaged), every other type CRITICAL. No row when nothing is corrupt |
| `LOCK_TRANSACTION_HOLDERS` | PostgreSQL 10+, Oracle 10g+ | **The session holding the locks**, SQL Server's contract ported (1.149): a row only for a finding - a transaction open 5 min, or blocking anyone, or a session-scope lock (`pg_advisory_lock`; Oracle `DBMS_LOCK`, type `UL`) held by an idle session 5 min; CRITICAL when old (15 min) **and** somebody waits, or that lock idle 60 s while blocking, or 30 min idle; everything else one LOGGING `holders_summary`. No scan guard on PostgreSQL: its lock table is sized at start and row locks never enter `pg_locks`. Oracle reads `v$` (this instance on RAC). The SQL Server lock-scan limits are `sql_settings` of the SQL Server variants only |
| `LOCK_SLEEPING_OPEN_TRANSACTION` | PostgreSQL | **Not ported, on purpose**: `POSTGRES_LONG_TRANSACTIONS` (53) already grades every transaction open 5 / 30 min, `idle in transaction` named by its state; a variant here would page twice for one session |
| `JOB_FAILED` | Oracle 10g+ | **Failed scheduler jobs** (1.149): `dba_scheduler_job_run_details` over 24 h, graded by SQL Server's own rule - a fail rate of 70 % CRITICAL, 50 % WARNING, any failure LOGGING - with the last ORA- error; STOPPED runs counted, not graded; the owners Oracle maintains left out as `SQL_AGENT_JOB_INVENTORY` leaves them out. Before it, the inventory listed a job failing every run at OK. A job the DBA has since disabled is left out, as SQL Server leaves out a disabled Agent job; a one-off `auto_drop` job that failed is not (review, 2026-10-16) |
| `SQL_AGENT_JOB_RUNTIME` | Oracle 10g+ | **Scheduler jobs running now and the next run** (1.149's port, 2026-10-16): `dba_scheduler_running_jobs` and `dba_scheduler_jobs`, in SQL Server's words and graded as SQL Server grades it - not at all - except a job past the `max_run_duration` it declares itself (when Oracle raises `JOB_OVER_MAX_DUR`): WARNING. No threshold of ours; a long statement inside a job is `QUERY_LONG_RUNNING`'s. The owners Oracle maintains left out |
| `LOCK_DEADLOCK_RECENT` | Oracle 11g+ | **Deadlocks** (1.149's port, 2026-10-16): ORA-00060 lines in the alert log over 24 h through `v$diag_alert_ext`, at any message level (ORA-00060 is level 16, which `LOG_RECENT_CRITICAL` never reads), by SQL Server's rule - any WARNING, 5 CRITICAL. **The variant runs hourly** (`repeat_interval` 3600 on the variant, the scheduler reads it for the target it runs on): the view scans the whole XML alert log, and the metric's 150 s is SQL Server's read of system_health (its `event_file` target, the `ring_buffer` only where the session has no file - the ring buffer alone had dropped a busy server's deadlocks: 0 at every collection of three days against 39 in the files' last 24 h, 2026-12-03; the read took 1.75 s there). PostgreSQL's deadlocks are in `POSTGRES_SERVER_LOG` below |
| `AVAILABILITY_DATABASE_HEALTH` | SQL Server, 2008 R2 too | **Database mirroring and log shipping** beside Availability Groups (1.148) - an AG-only metric was blind to them, and on 2008 R2 the metric did not run at all. Mirroring: SYNCHRONIZED OK, SYNCHRONIZING WARNING - but OK on an asynchronous mirror (safety OFF), which never leaves it - SUSPENDED / DISCONNECTED / PENDING_FAILOVER / UNSYNCHRONIZED CRITICAL. Log shipping from msdb's monitor tables, against **the thresholds log shipping is configured with** (`backup_threshold`, `restore_threshold`): past it, or never run, CRITICAL. msdb unreadable: one LOGGING `log_shipping` row, the AG and mirror rows kept. Nothing configured: one OK `availability` row |
| `SERVER_DIAGNOSTICS` (105) | SQL Server | SQL Server's own incidents, the nearest it has to Oracle's ADR (1.164). A memory dump (`sys.dm_server_memory_dumps`) within 120 minutes CRITICAL, within 7 days WARNING, older not listed. `sp_server_diagnostics` with `@repeat_interval = 0` (2012+): one row per component - error CRITICAL, warning WARNING, unknown LOGGING - with the attributes that explain it (access violations, non-yielding tasks, out-of-memory, pending tasks, long I/Os). The 2008 R2 file reads the dumps only, guarded before SP1 |
| `AVAILABILITY_DATABASE_HEALTH` | SQL Server 2012+ | **Availability Group queues** (1.161): a HEALTHY replica whose log send queue plus redo queue reaches 100 MB is WARNING - Redgate SQL Monitor's default "replication falling behind" (one reading here; the metric's interval repeats it, where Redgate holds it 120 s). The message carries the queues, the rates, `est_redo_seconds` (redo queue / redo rate: what a failover to it waits for) and `est_data_loss_seconds` (the primary's last commit time against the secondary's - Microsoft's estimate). The item names the replica, `<database> :: <replica>`: on a primary every replica of a database shared one item |
| `PERFORMANCE_WAIT_STATS` | SQL Server | **tempdb allocation contention** (1.161): a `tempdb_allocation` row, always emitted - tasks waiting on a tempdb PFS / GAM / SGAM page (page 1 or every 8088th; 2 or every 511232nd; 3 or the next) at both ends of the 5 s sample, or a waiter while `PAGELATCH_UP` / `EX` are at least 5 % of the sample's wait time (Netdata's guide), is WARNING - never CRITICAL: the remedy is more equally sized tempdb files, and the message counts them beside the CPUs |
| `POSTGRES_SERVER_LOG` (106) | PostgreSQL in a container | **The server log** (1.165), through the docker collector: a day of `docker logs`, streamed through one `grep` of the patterns that matter. PANIC, corrupt pages, disk full, out of memory, a backend killed by a signal: CRITICAL within 120 minutes (`PG_LOG_CRITICAL_RECENT_MINUTES`), WARNING after - 1.140's short window. Other FATALs and connection exhaustion WARNING; failed logins and routine FATALs counted. **PostgreSQL's own checkpoint alarm** - "checkpoints are occurring too frequently", logged when they come within `checkpoint_warning` (30 s by default) - is WARNING (1.145's alert, from the engine). **Deadlocks** ("ERROR:  deadlock detected") by `LOCK_DEADLOCK_RECENT`'s rule over the window: any WARNING, `PG_LOG_DEADLOCK_CRITICAL` (5) CRITICAL however old - the day is the rule, as on SQL Server. One graded summary row, LOGGING detail rows per class. **A host install** (2026-10-16, `host_fallback`): no container, an SSH `cmd_access` - the same script reads the log files on the host, `PG_LOG_FILE` (a file or a glob) or `PG_LOG_DIRECTORY` from the target's `collector_env`, else the packagings' places (`/var/log/postgresql`, the RPMs' and the source build's `data/log`); files changed inside the window only, each line cut by its own `log_line_prefix` time and zone; through `sudo -n` where only `postgres` may read (WARNING, naming the file, where that is not allowed); **two clusters found on one host are named and not read** until one of the two settings says which. A line whose time cannot be read grades WARNING, never pages. Not read: a container logging to a file (`logging_collector = on`), and a server logging to syslog or journald |
| `SECURITY_LOGIN_HEALTH` | SQL Server | A **SYSADMIN** signal (1.148): an enabled login in the sysadmin role other than the login the check runs as (dbabrain's own - the operator's one sysadmin) and SQL Server's own (`sa` by id, `NT SERVICE\*`, `NT AUTHORITY\SYSTEM`, `##...##`) - sp_Blitz's exclusions; on Linux also the Windows principals setup adds, which log nobody in. Runs only when the login is sysadmin (it alone sees the whole role); otherwise the summary says `sysadmin=skipped`. Each member a LOGGING row, the summary WARNING, as the other signals |
| `ORACLE_ADR_INCIDENTS` | Oracle 11g+ | Health Monitor too (1.166): an open `CRITICAL` finding in `v$hm_finding` is a WARNING row `hm_finding=<id>`; `hm_open_critical=` in the summary |
| `SHARED_POOL_FREE`, `LIBRARY_CACHE`, `BUFFER_CACHE_HIT` | Oracle 10g+ | **They existed for 8i only** (1.150), so `ORACLE_PERFORMANCE_24H` measured nothing on a modern Oracle. From 10g each reads `v$sysmetric`'s 60-second interval - current, where the 8i files divide counters since startup - at **check_oracle_health's defaults**: hit ratios below 98 % WARNING, 95 % CRITICAL; shared pool free below 10 % WARNING, 5 % CRITICAL. `v$sysmetric` is an in-memory view, not one Oracle's licensing guide puts in the Diagnostics Pack. Inside a PDB it answers nothing: shared pool and library cache are the instance's, one LOGGING row says to read them from the root; from 18c the buffer cache ratio is the PDB's own (`v$con_sysmetric`, group 18). **A minute with under 100 logical reads a second is not graded for the buffer cache** (OK, the message says so, the value kept): a PDB that read nothing answers 0, and the idle `.251` 23ai lab read CRITICAL for it the minute it was switched on (1.179). `ORACLE_TABLESPACE_CAPACITY_24H` reads `STORAGE_DATA_FILE_SPACE` beside 8i's `TABLESPACE_FREE_SPACE` |

Run on the `.251` labs (SQL Server 2025, PostgreSQL 18.6, Oracle 26ai PDB `FREEPDB1`) with
`collect --test-run`; the 2008 R2 SQL Server variants were run there directly.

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
- **A key the report reads is a key a test pins.** `tests/test_inventory_instance_info.py` holds
  each collector's SQL to the keys of a message captured from a real server, so a key renamed in a
  file fails there instead of going blank on the page.

`ip` and `port` are the server's own end of the connection. In a container that is the container's
address and port, not the published ones - on PostgreSQL as on SQL Server.

No new privilege: PostgreSQL reads settings, `pg_stat_ssl` for its own session and `pg_database`;
Oracle reads `v$instance`, `v$database`, `v$version` and `nls_database_parameters`, which
`SELECT_CATALOG_ROLE` covers. Run on 2026-10-09 against Oracle 26ai Free (23.26.3), Oracle 8.1.7
through the bridge, and PostgreSQL 18.6; the Oracle file uses only columns that exist from 10g on,
and no Oracle between 8i and 23 was at hand to run it on.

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
- **The RMAN metrics skip an instance older than 10g (0.34.0).** `BACKUP_AGE` /
  `BACKUP_LAST_RESULT` read `v$rman_backup_job_details`, which exists from 10g Release 2. Their
  one Oracle variant used to claim every release, so the SQL failed with ORA-00933 / ORA-00900
  every cycle on 8i and each 8i record switched the two metrics off for itself. The catalogue now
  bounds `oracle_rman` to `min_major_version` 10 and gives older releases an unsupported variant
  with its reason, as `JOB_FAILED` has - every 8i skips them with nothing to set. (The estate's
  three 8i records also carry `metric_overrides.<CODE>.enabled: false` with a `disabled_reason`,
  written before the bound; it is harmless.)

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

PostgreSQL support (added for the SRE lab DBs) began with a core set: `INSTANCE_STATUS`, `DATABASE_STATUS`, `INSTANCE_CONNECTIONS`, `QUERY_LONG_RUNNING`, `LOCK_BLOCKING_SESSIONS`, `STORAGE_DATA_FILE_SPACE`, plus a dedicated `POSTGRES_REPLICATION` metric (primary: streaming replicas + byte lag; standby: replay lag). The catalogue now gives 29 active metrics a PostgreSQL SQL variant - the `POSTGRES_*` catalog below, and the shared codes ported to it above - plus the two docker collectors `POSTGRES_BACKUP_LAST_RESULT` and `POSTGRES_SERVER_LOG`. OS (`cmd`) metrics do not apply to containerized lab DBs — turn the whole class off per target with `metrics.disabled_collector_types` (see below). An HA cluster's nodes share one IP but are separate targets: give each a distinct `instance_name` (→ distinct `target_id`) **and its own `server_id`** (suffix it with the port), so their metrics do not collide under one key, and its own `port`, so the collector connects to and stores each node independently.

**Switching metrics off for one target**, in order of bluntness:

| Switch | Where | Use it for |
|---|---|---|
| `metrics.enabled: false` | `db_instances.json` | Collect nothing at all from this target. |
| `metrics.disabled_collector_types: ["cmd"]` | `db_instances.json` | **A whole class of collector.** `cmd` = every OS metric, `sql` = every database metric. Use it when the target has no OS to log into (a database in a container) — listing the OS metric codes one by one means every OS metric added *later* starts producing noise until someone remembers to extend the list. An unknown value (`["command"]`) raises rather than silently collecting everything. |
| `metric_overrides.<CODE>.enabled: false` | `db_instances.json` | One named metric, next to its other overrides. Say why with `disabled_reason` (`metric-toggle` with `reason`, 0.34.0); switching it on clears it. |

**`report_policy.disabled_metric_codes` is not on this list (0.34.0).** It keeps one metric's
alerts out of the reports on one target - the per-target twin of `collect_only` - and the metric is
still collected and stored, so the server page, the inventory and the charts keep it. Until 0.34.0
the collector read it as well, and a code put there for a noisy alert stopped being collected:
One SQL Server had listed its nine `OS_*` codes since its `cmd_access` was `local`, kept them after SSH
worked, and its CPU tile could name no socket and its memory tile not the host's RAM (0.31.0 sheet
1.189). The six records whose lists were collection switches were rewritten through `metric-toggle`
the same day: the `OS_*` codes taken off (a target without host access skips them by itself) and
the Oracle 8i records' `BACKUP_AGE` / `BACKUP_LAST_RESULT` switched off with their reason.
`reports.metrics_reports._filter_rows_for_reports` applies the list; the SLA app still leaves a
policy out of scope on a target where every metric it reads is listed.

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
the login. The login failed. (4060)` on every SQL Server target at once — 4 743 failed rows
across 6 servers on 2026-08-01 — because the login has no such database to open. The rule is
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

Target config + metric definitions + metric files + secrets -> collector dispatch -> one `common.cli metric-batch` per target (SQL, script or local items) -> the answers graded -> normalized `MetricResult` rows -> `metric_runs`, `metric_results`, and `target_health` in the runtime store -> reports/SLA/manual CLI reads.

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

`--test-run` reaches the **one** target named by `--target-id` or `--target-ip`, switched off or
not; runs every metric its engine has (the interval does not apply; a window still does unless
`--include-windowed`); and prints each metric's rows as it graded them - `TEST target=...
metric=... status=... rows=N`, then one line per row. Nothing is written: no run row, no results,
no health rebuild, nothing for an alert to read.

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
| `MAINTENANCE_HEAP_FRAGMENTATION` | sqlserver | **Heaps** — tables with no clustered index, which `MAINTENANCE_INDEX_FRAGMENTATION` cannot see (it filters `index_id > 0`). Forwarded records and page fullness | nightly |
| `MAINTENANCE_STATISTICS_AGE` | sqlserver, oracle, mysql | Statistics never gathered, older than 30 days, or invalidated by modifications since the last gather. Oracle 8i reads `dba_tables.last_analyzed` (ANALYZE, not DBMS_STATS) and reports "never analyzed" as its own case, because on 8i that means the optimizer is on the rule-based path for that table | ~daily |
| `INDEX_UNUSABLE` | oracle (all releases) | Indexes **and index partitions** the optimizer cannot use. Not a slow index — an absent one: queries silently full-scan and DML raises ORA-01502. Checks `dba_ind_partitions` too, because a partitioned index carries its state per partition and reads `N/A` at the index level, which is exactly what partition maintenance breaks | hourly |
| `INVALID_OBJECTS` | oracle (all releases) | Stored code that will not compile, grouped by owner and object type. `collect_only`: the first real run found 76 already-invalid objects in one schema, and a standing backlog that alerts every cycle is the pattern `collect_only` exists to stop. Turn `collect_only` off once a schema is clean and a newly invalidated object becomes a real alert | hourly |
| `TOP_SEGMENT_SIZE` | oracle (all releases) | The largest tables and indexes by allocated size. `TABLESPACE_FREE_SPACE` answers "is there room left"; this answers "what used the room", which had no metric on any Oracle release. Status always OK — the value is the trend across runs | 6-hourly |
| `SEGMENT_EXTENT_LIMIT` | oracle 8i only | Dictionary-managed segments approaching `MAX_EXTENTS` | 6-hourly |
| `MAINTENANCE_INDEX_USAGE` | sqlserver, postgresql | Indexes with writes and no reads, plus (SQL Server) the optimizer's missing-index suggestions | nightly |
| `DATABASE_VLF_COUNT` | sqlserver 2016+ | Virtual log files per transaction log — the real "database-level fragmentation" on SQL Server | daily |
| `DATABASE_DATA_SIZE` | sqlserver, postgresql, mysql | Allocated size of each database, in GB | daily |
| `DATABASE_LOG_SIZE` | sqlserver | Allocated size of each transaction log, in GB | daily |
| `POSTGRES_TABLE_BLOAT` | postgresql | Dead tuples as a share of the table — really "autovacuum is behind on this table" | 12-hourly |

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
  columns were always empty.)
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

## OS Metrics

Fourteen OS metric codes exist under `category: "os"`:

| Code | Rows it returns |
| --- | --- |
| `OS_INFO` | `os_name` (family/edition/version/build/architecture in the message), `hostname`, `timezone`, `last_boot_time` (+ `uptime_seconds`) |
| `OS_CPU_USAGE` | `cpu_usage` % (+ model, sockets, cores, `cores_per_socket` and `logical_per_socket` counted socket by socket - a VM's sockets need not be alike - and logical_cpus), and `load_average` on Linux / `processor_queue_length` on Windows |
| `OS_MEMORY_USAGE` | `memory_usage` % of **physical** memory (+ total/used/available GB), and `swap_usage` / `pagefile_usage` |
| `OS_DISK_USAGE` | one row per mount/drive: used % (+ total/used/free GB, free %, filesystem, label), plus **host-wide** IO rows — `disk_read_kbps` / `disk_write_kbps` on both, `disk_iops` on Linux, `disk_queue_length` on Windows (see below) |
| `OS_NETWORK` | one row per interface: IP address (+ link, speed, bytes sent/received, errors, dropped) |
| `OS_PROCESS_TOP_CPU` | one row per process, ranked by current CPU % (Windows: `% Processor Time` divided by logical CPUs, not cumulative CPU seconds). Linux leaves out processes younger than `OS_TOP_MIN_AGE_SECONDS` (10): `ps`'s `%cpu` is over the process's life, so `ps` itself and the `docker exec` the other collectors start read 50 - 100 % |
| `OS_PROCESS_TOP_MEMORY` | one row per process name, ranked by resident memory; processes with the same name are summed (`process_count` in the message) |
| `OS_CPU_COUNTERS` | cumulative, ungraded (`collect_only`): `host_busy_ms` / `host_idle_ms` since boot (Windows `GetSystemTimes`, Linux `/proc/stat` with iowait as idle), and `db_cpu_ms` for the database process - see below |
| `OS_SERVICE_STATUS` | one row per configured service (see `collector_env` below) |
| `OS_EVENTLOG_CRITICAL` | Windows: one row per event log with the count of Critical/Error events in the window. Linux: journald priority ≤ 3. Both read at most `OS_EVENTLOG_MAX_EVENTS` (500) newest events — see below |
| `OS_REBOOT_PENDING`, `OS_UPTIME`, `OS_TIME_SYNC` | as before |
| `OS_TCP_PORT_STATUS` | one row per configured port: `OPEN` / `LOOPBACK_ONLY` / `CLOSED` (see below) |

### `SYSTEM_CPU_MEMORY` on SQL Server on Linux: its own share, and its own limit (0.34.0)

SQL Server on Linux sees the machine through SQLPAL, and two of its readings are of SQLPAL rather
than of the host. Measured on 2026-10-23 on both Linux instances of the estate (0.31.0 sheet 1.190,
1.191):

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

### `OS_CPU_COUNTERS`: the host's CPU, and the database process's, as totals (2026-10-16)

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

**A deep-probe failure is WARNING, never CRITICAL**, and the row stays `OPEN`: the socket *is*
open, so the finding is "open but not serving". TLS and HTTP bring their own ways to fail that
have nothing to do with the service being down (client certificates, SNI, a proxy in the path, a
protocol floor the host does not offer), and TCP is the signal this metric has always been right
about. Raise it once a given endpoint has proven the probe is reliable against it.

The cadence is 900s. It was 7200s until 2026-08-07, when the ERP AOS on 192.0.2.119 dropped 443
and the first alert arrived roughly two hours later — a front door's outage lasts until the next
collection, so the collection interval *is* the detection latency.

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
default), not an average over the interval — a single high reading is a spike, not a trend. Use
the report's history chart before acting on one sample.

`OS_TOP_PROCESSES` is **retired** (`active: false`): it returned a single row whose `metric_value` was a JSON blob, which cannot be queried, thresholded, or reported per process. `OS_PROCESS_TOP_CPU` and `OS_PROCESS_TOP_MEMORY` replace it. Its history stays in `metric_results`.

These are `collector_type: "cmd"` metrics. Each has two variants — `windows_powershell` (`.ps1`) and `linux_bash` (`.sh`) — selected by `target.platform`. Scripts live under `dbabrain/metrics/collectors/os/windows/` and `dbabrain/metrics/collectors/os/linux/`.

**Target requirements:**

- `platform` must be set to `"windows"` or `"linux"` on the target.
- `cmd_access.enabled: true` and a valid `method` must be configured.
- A target with **no database** (`db_type: null`) runs only these cmd collectors: no SQL variant matches an empty db_type, so no database collector is dispatched to it.

**Per-target collector input (`collector_env`)**

Written with `python -m dbabrain.common.cli metric-env '{"server_id": ..., "env": {NAME: value}}'` (a value of `null` removes NAME; `metric_code` writes the metric's own block). The folder a PostgreSQL base backup is read from is one of these, `PG_BACKUP_DIR`, and the metrics app's own: it does not read `restore_config.json` - backup and metrics are separate apps and never read each other's configuration (the operator, 2026-10-19). A target that states none is read at the default folder, and its FULL reads never backed up (1.183).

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

**SSH transport (primary for Windows and Linux remote targets):** Uses `paramiko` (listed in `requirements.txt`). Supports `auth_type: password` or `auth_type: key`, and the target must state which: an SSH `cmd_access` with no `auth_type` fails its host metrics, naming the field (rules R50, `lib/stated_facts.py`). Since 0.25.0 the script travels as a file, never inline: it is written to `.dbabrain_script_<uuid>.ps1` / `.sh` in the login's home, run with stdin closed, and removed (`common/remote_exec.py`) - a bash script on stdin was read by any command in it that reads stdin, and `-EncodedCommand` ran out of command line past ~8 KB. SSH requires OpenSSH Server on Windows targets; see the setup subsections below.

**WinRM dependency (legacy):** `pypsrp` is retained in `requirements.txt` for existing WinRM targets. If it is not installed, `execute_winrm` falls back to a native `powershell.exe -EncodedCommand` wrapper that calls `Invoke-Command`. This fallback is Windows-only. Migrate Windows targets to `method: ssh` where possible.

**Script output contract:** Each script must output a JSON array of objects with `metric_item`, `metric_value`, `metric_unit`, `status`, and `message` fields. On error, scripts should catch the exception and output a single row with `status: "UNKNOWN"` rather than exiting non-zero.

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
| `enabled` | yes | — | `true` to enable OS metric collection. |
| `method` | yes | — | `ssh` (primary) \| `local` \| `winrm` (legacy) |
| `host` | no | target `ip` | Hostname or IP for SSH. |
| `port` | no | `22` (ssh), `5985` (winrm) | Port number. |
| `shell` | no | inferred from `platform` | `powershell` or `bash`. |
| `auth_type` | yes (ssh) | — | `password` or `key`. Stated, never defaulted (rules R50): an SSH target without it fails its host metrics. |
| `key_file` | no | — | Private key path (key auth). Omit to use SSH agent / default key. |
| `credential_name` | cond. | — | Entry in `users.json` (`remote_credentials`). Required for `auth_type=password` and WinRM. |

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
  **It cannot make a failure wait longer**, which this page claimed until 2026-09-19. The shared rule checks "still running", then "`repeat_interval` elapsed", then "failed" ([`lib/time_window.py` `explain_due`](../dbabrain/lib/time_window.py)), so a failed metric is due the moment its repeat interval elapses whatever `retry_interval` says — and the 600s default therefore does nothing at all for the many metrics whose interval is shorter than 600s. `tests/test_repeat_interval_is_measured_from_start.py` pins both directions.

Both are per-metric and optional in `data/metric_definitions.json`'s `time_window`; omit `retry_interval` to use the 600s default. "Failed" is judged from `metric_results`: the last collection is a failure when the newest row is newer than the last non-error row for that `(target, metric_code)`.

### A metric's interval is a floor, not a promise — the pass has to reach it

`repeat_interval` only says when a metric *becomes* due. It is collected when the pass gets to it,
so the real cadence is the interval **plus** however long the pass takes to come round again.

The pass therefore groups work into **batches by `(server_id, category)` running in parallel**, capped
by `collection.max_parallel_servers` in `data/metric_definitions.json`:

```json
"collection": { "max_parallel_servers": 16 }
```

A metric's `category` (`availability`, `performance`, `capacity`, `os`, `maintenance`, ...) forms its
batch group. Due metrics of one category on one server run sequentially in a single batch, while
different categories—on the same server or across different servers—run concurrently and never wait
for each other.

Why it matters, twice over. A pass used to be one queue over every target: a WinRM call to an ERP
application server held a pass for 490 of its 598 seconds, and in that window the ERP *database's*
lock metrics were never sampled - a blocking chain grew from 21 s to 570 s with no CRITICAL. Grouping
by server fixed that between servers but not inside one, and the pass still ended with its slowest
server while the daemon, running `APP-METRICS` `sync`, started no other. Measured on 2026-10-16
(24 h): a pass took 27-35 s at p50, and the 01:00 pass **1105 s** - `MAINTENANCE_INDEX_FRAGMENTATION`
ran 1009 s on the largest instance, and `INSTANCE_STATUS` (then every 60 s) went unsampled on
**every** server for ~18 minutes. The next slowest were `QUERY_LONG_RUNNING` (87 s on one server),
`LINKED_SERVER_STATUS` (56 s) and `PERFORMANCE_IO_LATENCY` (45 s). Now a slow batch holds only its
own category of its own server. A server may get one session per category at a time - the price of
that, and the reason the unit is the category and not the metric.

Set `max_parallel_servers` to `1` to run all batches sequentially; a missing or malformed `collection`
block also defaults to 1.

#### Batch claiming and `run_mode: async`

The metric collection app command `APP-METRICS` runs under `run_mode: async` (with `repeat_interval: 1`
and `max_parallel: 4`). An async command must refuse its own duplicate work. Batches prevent concurrent
overlap using non-waiting file locks:

1. **Batch Claiming:** Before executing a batch, the worker acquires an exclusive non-waiting lock at
   `runtime/metric_claims/<server>__<category>.lock` via `FileLock(..., wait=False)`. If another pass
   already holds the claim, the batch is skipped, logged as `SKIP claimed`, and recorded in
   `skipped_claimed_count`. The lock is released as soon as the batch finishes, or automatically by the
   OS if a worker process terminates.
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

## `STORAGE_FILE_PLACEMENT`: backups beside the data are graded (0.35.0)

The metric listed where each data, log and backup file lies and alerted on nothing. From 0.35.0
(1.239 - plan 2026-10-30, *ransomware and backups kept beside the data*, R-1) each database with a
backup in the last two days gets one graded row, `PLACEMENT | <db>`:

| Status | When | Why |
| --- | --- | --- |
| **CRITICAL** (`same drive`) | a backup on the same drive as one of that database's data or log files | the drive failing, or encrypted, takes the data and its backup together |
| **WARNING** (`same host`) | every backup on the database host | another drive survives a failed disk, not ransomware, which encrypts every drive the host has |
| OK (`off host`) | a backup on a UNC share or a URL | |

The message carries `same_drive_as_data`, `off_host` and one example path. A Linux path cannot be
compared by drive letter: on the host only, it is WARNING with `mount_points_compared=0`. The file
and backup rows stay as they were (status OK), so the inventory's disk block reads them unchanged.
Read on the estate when it was written: 7 of 12 instances CRITICAL, every one at least WARNING.

## Who can take a database's files - two inventories and a change alert (0.38.0)

The operator, 2026-11-11: *the backups are protected now, but anyone who gets onto the VM can copy
the database's own data files and open them on their machine.* Encryption at rest protects a copied
file and a stolen disk, never against an administrator on the running machine - so there are two
readings, both detection only (nothing is installed or changed on a host), both in the `security`
category, hourly:

| Metric | Reads | One row per |
| --- | --- | --- |
| `SECURITY_DATA_ENCRYPTION` (sql) | SQL Server `sys.dm_database_encryption_keys` with the certificate or key protecting the database key; Oracle `v$encryption_wallet` and `dba_tablespaces.encrypted` (11g without the wallet's type); PostgreSQL `pg_tde` or `provider=none`, per database | user database (Oracle: permanent tablespace, and each keystore) - `metric_value` is the engine's own word: `encrypted`, `not encrypted`, `encrypting`, ... |
| `SECURITY_HOST_ADMINS` (cmd) | Linux: members of `sudo` / `wheel` / `admin` / `docker` (`HOST_ADMIN_GROUPS` in `collector_env` names others), uid 0 accounts, sshd's `PermitRootLogin` and `PasswordAuthentication` (`sshd -T`, else the config files), the keys in root's `authorized_keys`. Windows: members of local Administrators and Remote Desktop Users (found by SID, read through ADSI), whether Domain Admins (RID 512) is among the administrators, whether Remote Desktop is on | `<section>:<name>` - `group:sudo:alice`, `uid0:root`, `sshd:PermitRootLogin`, `root_key:<fingerprint>` |

Not read: SQL Server before 2008, Oracle before 11g and MySQL (each variant says why); sudoers
rules; volume encryption under a PostgreSQL data directory, which SQL cannot see.

**Status is always OK.** With TDE off everywhere, or `sudo` holding three people, a graded row
would be a warning on every host, on every read, for ever. The pages name the finding
(docs/06, *Protection*); what alerts is a change.

**A section that cannot be read is one row saying why** - `metric_unit` `unreadable`, the section
as its item (`root_key`, `group:Administrators`), the reason as its message - never a missing row.
Root's `authorized_keys` needs root: the script uses `sudo -n` and never prompts, so on a host whose
login has no passwordless sudo the row reads *needs root: dbadmin is not root and sudo without a
password is not allowed*. `read_as` (unit `summary`) says which account read and whether it had root.

### `change_alert` - a change between two reads is the event (1.324)

A metric may state which kinds of change it reports, and at what status:

```json
"change_alert": {"added": "ERROR", "changed": "ERROR", "removed": "WARNING"}
```

After a read is graded and before it is stored, the collector holds it to the read before it
(`lib.change_alert.changes`, by `metric_item`) and adds one row per change to the same read:
`metric_item` `change:<kind>:<item>`, `metric_unit` `change`, the stated status, and a message
naming what changed and the two reads it lies between. The level reports deliver it once, like any
finding, and a target's `severity_map` reaches it like any row (a lab host maps ERROR down).

- **The first read is the baseline** - nothing to compare, nothing reported.
- **A read that failed reports nothing and is never a baseline**: its one row has no item and is
  not OK. The next good read is held to the last good one.
- **A section unreadable on either read is skipped whole**: losing access to root's keys is not
  "every key was removed", and regaining it is not "every key is new".
- **A kind left out is not reported.** `SECURITY_DATA_ENCRYPTION` states `changed` only - a
  database's encryption turned off is an event, a database created or dropped is not;
  `SECURITY_HOST_ADMINS` states all three.
- **A change row is an event, not inventory**: it is left out of the next comparison, so one
  change is one row.

An unknown kind or status is refused when the catalogue loads. A collector whose items are renamed
by an upgrade reports each once on the first read after it. `SECURITY_DATA_ENCRYPTION`'s
`report_policy.edition_rule` is not the collector's: it is the reports' rule for 1.325 (docs/06).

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
`tests/test_sleeping_open_transaction_grading.py` so it cannot rot into a silent no-op.

## Common Issues

- **`target_count: 0`: the run says why, in its last line.** Since 2026-09-16 a collection that
  found nothing to collect from names which of the five situations it is in — no inventory at all,
  every instance `enabled: false`, every instance `metrics.enabled: false`, a `--db-type` /
  `--target-id` that matched nothing (it names what the estate *does* have, because the cause is
  usually a typo), or an inventory that should have produced targets and did not, which says
  **defect** rather than advice. The sentence is `CollectSummary.message`, printed after the
  counts and stored on the run. Before that, all five ended at the same accurate, useless `0`.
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

Folded in from the former `13_postgresql_metrics_and_sla.md` on 2026-08-15. It was the only doc
in `docs/` that was neither an app nor the shared layer — an engine slice split across two apps,
which meant the PostgreSQL half of the metrics contract was documented away from the metrics
contract. The SLA half moved to [`09_sla_slo_compliance_app.md`](./09_sla_slo_compliance_app.md).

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

### Catalog

PostgreSQL SQL supports versions 10 and later. Version-dependent `pg_stat_io`, newer
replication-slot columns, logical-replication error columns, and exact bloat scans are not
collected.

| Metric code | Description | Unit | Source | Role | Min version | Privilege | Cost | Default | SLA domain |
| --- | --- | --- | --- | --- | ---: | --- | --- | --- | --- |
| `POSTGRES_IDENTITY_ROLE` | Version, role, read-only state, uptime | status | settings/functions | both | 10 | CONNECT | LIGHT | enabled | availability |
| `POSTGRES_REPLICATION` | Primary streams or standby replay health | bytes/status | `pg_stat_replication`, recovery functions | both | 10 | pg_monitor | LIGHT | enabled | replication |
| `POSTGRES_REPLICATION_SLOTS` | Activity and retained WAL | bytes | `pg_replication_slots` | primary | 10 | pg_monitor | LIGHT | enabled | replication/capacity |
| `POSTGRES_WAL_ARCHIVE` | Archive successes and failures | count | `pg_stat_archiver` | both | 10 | pg_monitor | LIGHT | enabled | data protection |
| `POSTGRES_BACKUP_LAST_RESULT` | Newest FULL / DIFF / LOG backup, one row per type | hours | `$PG_BACKUP_DIR/base/*_FULL\|_INCR` + `pg_stat_archiver` | primary | 10 | docker + pg_monitor | NORMAL | enabled/60m | backup |
| `INSTANCE_CONNECTIONS` | Connection saturation | sessions | `pg_stat_activity` | both | 10 | pg_monitor | LIGHT | enabled | capacity |
| `LOCK_BLOCKING_SESSIONS` | Bounded blocking detail | seconds | `pg_stat_activity` | both | 10 | pg_monitor | LIGHT | enabled | performance |
| `POSTGRES_LONG_TRANSACTIONS` | Bounded old transaction detail | seconds | `pg_stat_activity` | both | 10 | pg_monitor | LIGHT | enabled | operational health |
| `POSTGRES_VACUUM_HEALTH` | Dead tuples and vacuum freshness | count | `pg_stat_user_tables` | both | 10 | CONNECT | NORMAL | enabled/30m | operational health |
| `POSTGRES_XID_WRAPAROUND` | Frozen-XID age against freeze limit | transactions | `pg_database` | both | 10 | CONNECT | LIGHT | enabled | integrity |
| `POSTGRES_DATABASE_HEALTH` | Size and database counters | bytes | `pg_stat_database` | both | 10 | CONNECT | LIGHT | enabled/15m | capacity |
| `POSTGRES_INVALID_INDEXES` | Invalid/not-ready indexes, limited to 50 | boolean | `pg_index` | both | 10 | CONNECT | HEAVY | enabled/nightly | integrity |

High-cardinality queries are bounded and normal collection does not expose query text. Disable any
metric per target with `metrics.metric_overrides.<CODE>.enabled=false`;
`report_policy.disabled_metric_codes` keeps a metric's alerts out of the reports and no longer stops
its collection (0.34.0). Numeric
defaults can be replaced per target with `warning_threshold`, `critical_threshold`, and
`higher_is_worse` under the same override. They grade the number of a row the metric left at OK, LOGGING or
WARNING, and **never overrule a CRITICAL, ERROR or NO_DATA the metric decided itself** (0.26.0): a
database offline that reports `0`, or a failed check, became OK once any threshold existed for the
metric (review 0.25.0, F3.2). To lower such a verdict, say so with `severity_map`, which runs after. The PostgreSQL statement timeout is set from the metric
definition's timeout before the SQL runs.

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
  a cluster that is backed up nightly — the ACME lab uses `/opt/pgbackup/dbops`, the CLOUD lab
  `/var/lib/postgresql/backup/dbops`.
- It is turned **off** on streaming replicas
  (`metric_overrides.POSTGRES_BACKUP_LAST_RESULT.enabled: false`). A replica holds no base backup
  of its own, so it would truthfully report "never backed up" and paint the fleet card critical
  for a cluster whose backups run on the primary. Backup coverage is a property of the primary.
- `archive_mode` is mapped to the SQL Server recovery model whose meaning matches (`on`/`always` →
  `FULL`, `off` → `SIMPLE`) so one `backup_policy.json` covers every engine — that mapping is what
  makes a stalled archiver an RPO violation rather than silently "not required".

### Not collected yet

Logical replication, `pg_stat_io`, restore-test ingestion, capacity forecasting, and exact bloat
analysis. (`pg_stat_statements` is read since 0.30.0, by `POSTGRES_STATEMENT_TOTALS` - above.)

## Optional Integrations

The metrics app has no optional integrations. It writes to the runtime store and exits. Other apps (reports, SLA) consume its output independently.

## Running Outside the Repository

- `DEFAULT_DATA_DIR` and `DEFAULT_DEFINITIONS_PATH` come from the tool root in `dbabrain/lib/paths.py`: `DBABRAIN_HOME` when set, else a working directory holding `data/` or `config.json`, else the package's own location (`DBABRAIN_DATA_DIR` moves the data folder alone; the definitions path stays `<tool root>/data/metric_definitions.json`). The metrics CLI has no data-directory flag; set one of those variables when running outside the repo.
- Secrets (`data/encrypted_secret_text.json`, decrypted at runtime with the `--key_base64`/`--key` passphrase or `DBABRAIN_SECRET_KEY`) and inventory (`data/db_instances.json`) are resolved from the `data/` directory via `dbabrain/lib/data_sources/`. Both degrade gracefully to empty if absent — targets relying on them will fail to connect.
