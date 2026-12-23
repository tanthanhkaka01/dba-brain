# SLA/SLO Compliance App

## Purpose

The SLA/SLO Compliance App turns the history the other apps already wrote into service-level reporting. For each policy it computes a **Service Level Indicator (SLI)** — the fraction of "good" metric samples in a time window, or the count its policy model names — and evaluates it against a **Service Level Objective (SLO)** with an **error budget**. It is pure post-processing: it **never connects to a monitored database**. It reads the runtime store — `metric_results`, and for the policies that say so `sql_runs` and the backup catalog — and the node's configuration; it writes the `sla_runs` / `sla_results` tables and, on request, a Telegram message and an HTML page.

## Package / Files

- `dbabrain/sla/` — `models.py`, `policies.py`, `compliance.py` (SLI/SLO compute), `availability.py` (which minutes were down, 2.1.0), `sql_run_sli.py` (a policy graded from SQL task runs, 2.2), `months.py` (availability by calendar month), `publish.py` (Telegram + web), `cli.py`; `storage.py` only re-exports `SlaStore`, which lives in `dbabrain/db/sla_store.py`.
- `dbabrain/lib/sla_tiers.py` — the service tiers and the rule that makes an unreachable minute downtime (2.1.0); read by the SLA app, `upgrade-config` and `data_sources.sla_tier_of_server`.
- `data/sla_policies.json` — policy definitions (`init` seeds it from `dbabrain/sla/catalogue/sla_policies.json`).
- the runtime store declared in `data/store_config.json` — reads `metric_results`; writes `sla_runs` / `sla_results`.
- `runtime/reports/sla.html`, `runtime/reports/index.html` — published web pages (with `--publish-web`).

## Concepts

- **SLI** = `good_samples / total_samples * 100` over the window, per instance.
- **SLO** = `objective_percent` sustained over `window_hours`.
- **Error budget** = `100 - objective_percent`. `budget_remaining_percent` shows how much of that tolerance is left (clamped to `[0, 100]`; undefined/`0` for NO_DATA).
- **Per-instance by default**: a policy is evaluated **once per `target_id`** (one monitored instance/database). Scope (`db_types` or `target_ids`) only selects *which* instances the policy applies to; results are never lumped together unless `aggregate: true` is set.
- **Out of scope only when not collected**: a target is left out of a metric policy when every metric the policy reads is switched off on it - `metrics.metric_overrides.<CODE>.enabled: false`, or the `cmd` collector class off for `OS_*` (`sla.compliance._policy_is_switched_off_for`); a target not measured on purpose is out of scope, not `NO_DATA`. `report_policy.disabled_metric_codes` is **not** read - `["*"]` included: it keeps a machine's metrics out of the Telegram alerts, they are still collected, and the machine is still graded.
- **Statuses of a result**: `REPORTED` (a unit of a report-only tier, or a result of a `report_only` policy - measured and shown, judged against nothing, never red, never paged), `PASSED` (meets SLO), `AT_RISK` (still meets SLO but `budget_remaining_percent <= at_risk_budget_percent`), `BURNING` (a fast multi-window burn rate alert has fired; ranked immediately after FAILED for notifications and web display; does not fail the run), `FAILED` (below SLO), `NO_DATA` (no samples in scope), `STALE` (the newest sample is older than the freshness threshold), `INSUFFICIENT_DATA` (fewer samples than `minimum_sample_count`), `NOT_CONFIGURED` (nothing to judge by: no backup policy, no tier, nothing asked of the target).
- **A run's status** is `FAILED` when any result of a policy that is `required` (the default) is `FAILED`, `NO_DATA`, `STALE`, `INSUFFICIENT_DATA` or `NOT_CONFIGURED`, else `PASSED`. A result that says nothing is asked of its target (no backup required, no tier assigned, a metric value that is not applicable) is not required, so it fails nobody. On an install whose inventory names no enabled target and where nothing was measured, the run is `NO_DATA`.
- **`NOT_CONFIGURED` is the run-level answer when there is no policy at all**: `data/sla_policies.json` absent, empty, or every policy in it inactive. Nothing was measured, so nothing is compliant: *"no rule required this" and "no rule exists" never produce the same sentence.* The summary's `reason` names the file and the word **unjudged**, and the page draws `NO_DATA`'s blank marker rather than a green tick. A policy file the caller **names** on the command line still raises when it is missing; only the default path is a configuration state.
- **Exit code**: `validate` exits 0 for a run that is `PASSED`, `NO_DATA` or `NOT_CONFIGURED` and 1 for any other; `--allow-fail` always exits 0.

## Runtime Tables

- Reads `metric_results` (written by the Metrics Engine). Intentional data dependency, not a code import — the SLA app imports no domain logic from metrics/reports/telegram.
- Reads `sql_runs` (written by the SQL task runner) for a policy with `sli_source: "sql_runs"`, and the task configuration through `lib.sql_task_catalog`.
- Reads the backup catalog for a `restore_drill` policy (`restore_runs`, `restore_run_files`, `restore_chain_files`, `backup_files`) and for the `recovery_reach` of a `backup_rpo` result.
- Writes `sla_runs` (one header row per validation) and `sla_results` (one row per policy **per instance**). Lazy column migration adds `sla_runs.result_count`, `sla_results.target_id` and `sla_results.details_json` to stores created by earlier versions.
- With `--notify`, queues a row in `telegram_send_messages` (the Telegram app's send queue).
- When launched by the App Command Daemon, daemon-level execution is tracked in `job_runs`.

## Config Files

`data/sla_policies.json` holds a `sla_policies` array. Fields:

| Field | Meaning |
| --- | --- |
| `policy_id`, `display_name`, `description` | Identity and human labels (`policy_id` required). |
| `active` | Only `true` policies are loaded (absent counts as `true`). |
| `required` | `false` keeps a policy on the page without letting it fail the run (default `true`). |
| `target_ids` **or** `db_types` | Scope: an explicit list of instances, **or** every target of these db types. One is required, except on a `restore_drill` or a `sql_runs` policy. |
| `metric_codes` | Metric codes whose samples form the SLI (e.g. `INSTANCE_STATUS`, `DATABASE_STATUS`, `BACKUP_AGE`). |
| `objective_percent` | The SLO target (e.g. `99.9`). |
| `window_hours` | SLI window (e.g. `24`, `168`). |
| `good_statuses` | Statuses counted as good (default `["OK", "LOGGING"]`). Everything else is bad. |
| `at_risk_budget_percent` | AT_RISK threshold on remaining budget (default `25.0`). |
| `aggregate` | `true` = one fleet-wide result instead of per-instance (default `false`). |
| `category` | Free-form grouping label (e.g. `availability`, `backup`). |
| `objective_from_tier` | 2.1.0, **required** on a `minutes` policy and a `restore_drill` policy: `true` grades each unit against its tier (see *Service tiers and downtime*), `false` against the policy's own objective. |
| `report_only` | 2.7.0.47, optional: `true` measures and shows the policy and fails nobody by it - each result is `REPORTED` with what it would have been. For an objective every unit misses, which says something of the objective; none is shipped with it |
| `not_applicable_values` | 2.7.0.54, optional: the metric values that say there is nothing of this kind on the target (`BACKUP_JOB_STATUS` reads `NOT_FOUND` where no Agent job takes backups). Such a sample is neither good nor bad, and a target with no other reads `NOT_CONFIGURED` - it was a pass, 688 of 688, on servers with no backup job. Read by the policies counted in samples and items |
| `sli_source` | 2.2: `metric_results` (default, every policy before 2.2) or `sql_runs` - graded from the runs of SQL tasks (see *A policy graded from SQL task runs*). |
| `sql_codes`, `server_ids` | 2.2, with `sli_source: sql_runs` only: the tasks by `sql_code`, and optionally only their targets on these servers. They are its scope: `metric_codes`, `target_ids` and `db_types` are refused on it. |
| `unreachable_is_down` | 2.1.0, **required** on a metric `minutes` policy (refused as `true` on a `sql_runs` one): `true` counts a minute the instance refused every connection in as down when the collector was working; `false` leaves it unobserved, as before. |

The same file holds `tiers` (`{name: tier}`), `tier_assignments` (`[{server_id, tier, note}]`) and `notification`.

## Data Flow

```text
sla_policies.json (active) -> per policy: fetch metric_results in scope+window
  -> group by target_id (or aggregate) -> SLI + SLO + error budget per instance
  -> SlaValidationSummary -> store sla_runs/sla_results
  -> [--notify] queue telegram_send_messages   [--publish-web] write sla.html + index.html
  -> text/JSON CLI output; nonzero exit on failure unless --allow-fail
```

## How to Run

```powershell
# Compute per-instance SLIs, evaluate SLOs, and store the run (default persists):
python -m dbabrain.sla.cli --config config.json validate --format text

# Full scheduled form: store + Telegram + web page, never fail the daemon:
python -m dbabrain.sla.cli --config config.json validate --format text --notify --publish-web --allow-fail

# Compute only, no writes:
python -m dbabrain.sla.cli --config config.json validate --no-store

# Evaluate against a fixed window end (backfill/debug):
python -m dbabrain.sla.cli --config config.json validate --window-end 2026-05-28T04:00:00Z

# Read stored history:
python -m dbabrain.sla.cli --config config.json history --limit 10
python -m dbabrain.sla.cli --config config.json history --run-id 2
```

`validate` flags: `--policies <path>`, `--window-end <iso>`, `--format json|text|markdown`, `--no-store`, `--notify`, `--notify-always`, `--publish-web`, `--web-dir <dir>`, `--allow-fail`. `validate-config` checks the policy file without evaluating data; `list-definitions` lists the active SLI/SLO definitions.

The shipped schedule runs `APP-SLA-VALIDATE` every 5 minutes (`repeat_interval: 300`) on any node (`node_role: "all"`; a two-node estate pins it to the worker):

```text
python -m dbabrain.sla.cli --config config.json validate --format text --notify --publish-web --allow-fail
```

## Delivery Channels

### What the page shows

The page is read by **system** first - a service or a cluster - then by instance.

**`system`** is a field of the instance record in `data/db_instances.json` (declared in the reference, entry
`db_instance`; optional for every engine, not blank when stated): the system or service the machine is part of - every
machine of one service names the same value. A label, compared and printed; nothing in the code names a value, and
nothing infers one from the site, the environment, a host name or an ip. `validate --publish-web` hands the page the
node's records (`data_sources.load_db_instances`); a caller that gives none (a test, a re-render) gets every instance
under *Not in the inventory*.

| Section | What it answers |
| --- | --- |
| Masthead | the overall verdict, *N instances on M engines, x of y checks passed*, the KPI strip below |
| Filter bar | *System*, *Engine*, *Show* (every instance / not passing / bad right now), *Find instance*; the page's own script hides what does not match; `sla.html?system=<name>` opens it on one system |
| **By system** | one row per system, worst first: verdict, instances graded of the active machines the inventory puts in it, checks passed (x of y, %), failed, burning, at risk, cannot measure, bad now, engines, tiers. After the systems: *No system set* (a record states none), *Not in the inventory* (a result's server has no record), *Fleet-wide* (a result that names no machine) - each a state, never a system made up |
| **By engine** | the same checks counted per engine (`lib.engine_sections`) - the 2026-10-02 question *is PostgreSQL fine while SQL Server is not* |
| **One section per system** | its counts; the active machines of the system that no policy graded this run, by name; its matrix (instance x SLI area, with Engine and Tier columns; a cell is the worst check in that area, the policy, objective and data quality in its tooltip); *Not passing* (folded, its count in the summary; opened when one system is picked); each instance's every check, one folded block per instance - closed until a link to it is followed |
| Availability by calendar month | `months.py`, unchanged |
| Service tiers, Recent runs | folded: reference, the newest `WEB_HISTORY_LIMIT` runs |

The instance is the first segment of `target_id` (`<server_id>/<db_type>/<service>`). Its **engine** is its record's
`db_type`; a server with no record keeps the `target_id`'s middle segment, the only statement of it there is (a host
registered with `target_id` `<server_id>/<host name>` read its host name as an engine and landed under *Other*). A
result whose target is `*` names no machine and is listed last as *Fleet-wide*.

The headline splits four questions that used to be one red number:

| Card | Means | Who acts |
| --- | --- | --- |
| **Bad right now** | the newest collection is failing | on call, now |
| **Window breach** | the rolling objective is missed; the service may already have recovered | review |
| **Objects in backlog** | operational debt from `finding_inventory` policies | schedule work |
| **Cannot measure** | `NO_DATA` / `COLLECTION_FAILED` / `STALE` / `INSUFFICIENT_DATA` | fix the monitoring |

Each policy row carries a **Now** column beside the window figure, from `SlaPolicyResult.current_status` (the newest cycle alone). This is what stops a historical breach reading as a live incident: on `ACME-192-0-2-250`, `OS_REBOOT_PENDING` was warning 07-29 to 08-02 and OK on 08-03 and 08-04 — `2/7 = 28.57%` was correct and the host was not pending a reboot.

The page also states how the run differs from the previous one (`newly failing / recovered / worse / better / unchanged`), using the same comparison that drives the Telegram routing so the two cannot disagree. A key that vanished is reported as "no longer evaluated", never as recovered.

**Retention.** `sla.html` is the stable name everything links to. Alongside it, `archive_daily` writes **one dated copy per day** (`YYYYMMDD_sla.html`), overwritten within the day. It previously stamped every run (`YYYYMMDD_HHMMSS_sla-report.html`), which left 696 files and 422 MB in the serving directory in four weeks and grew without bound. The history table shows the newest `WEB_HISTORY_LIMIT` (15) runs and now says so on the page — the store keeps them all.

### Policy models — which question a policy answers

`policy_model` in `data/sla_policies.json` picks the evaluation semantics. It defaults to `time_slo`, which is what every policy used to get; the other two exist because a row-weighted ratio is only meaningful when the rows are time samples.

| Model | Reads | Actual value | Use for |
| --- | --- | --- | --- |
| `time_slo` (default) | the whole window | % of good samples | availability, connectivity, saturation, latency |
| `current_state` | the newest cycle per metric | binary: `compliant` / `not compliant` | reboot pending, security configuration, service state, latest CHECKDB |
| `finding_inventory` | the newest cycle per metric | count of distinct affected objects | stale statistics, fragmented indexes, risky roles, configuration exceptions |
| `backup_rpo` | the newest cycle of backup rows per target | count of breaches | backup RPO evaluated against data/backup_policy.json |
| `restore_drill` | the backup catalog's restore runs, and the databases it holds a backup of | count of databases in breach | restore drill freshness and RTO evaluated against data/restore_drill_policy.json and rto_target_seconds |

Why the split — measured on production, 2026-08-05:

- `POSTGRESQL_SECURITY_24H` reported **50% security compliance** from one warning (`postgres@cluster` holds superuser) plus one good row. As `current_state` it reads *not compliant, 1 affected*.
- `SQLSERVER_MAINTENANCE_7D` reported **4.09%** from 144 good and 3,377 bad rows covering 1,631 distinct objects. As `finding_inventory` it reads **1,631 objects affected** — the number someone has to work through, instead of a figure that measures how often the collector looked.
- `SQLSERVER_RECOVERY_CHECKDB_7D` averaged 125 snapshots of 39 databases, diluting this morning's CHECKDB with a week of the old state.

Constraints the parser enforces, because both failure modes are silent:

- An unrecognised `policy_model` **fails the config**. A typo that fell back to `time_slo` would restore the old misreporting without a log line.
- A `finding_inventory`, `backup_rpo`, or `restore_drill` policy **must** set `comparison_operator` to `<=` or `<` and **must** set `target_value`. Left at the default `>= 99`, a backlog or breach count compares as count `>= 99` and reports PASSED — healthy precisely when it is worst.
- A `restore_drill` policy **must** specify `rto_target_seconds` as a positive integer.
- A `current_state` or `finding_inventory` policy **must** state `database_scope` (2.1.0, `dbabrain/lib/sla_scope.py`):
  `user` counts the instance's own databases and leaves the engine's system databases (SQL Server master, model, msdb,
  tempdb; PostgreSQL postgres, template0, template1; MySQL's and Oracle's own) out of the count, naming them on a line of
  their own (`not_counted`, on the page as *Not counted: system databases master LOGGING, ...*); `all` counts every item
  the metric returns. The code supplies no default; `upgrade-config`'s step `sla-database-scope` writes `all`, how such a
  policy counted before, into one that states none. Why: one SQL Server's CHECKDB row read **3 / 8** - its five databases
  all unchecked for 121 days, and master, model and msdb, never checked, read as LOGGING and counted good. With `user`
  it reads **0 / 5**. A database is the metric item itself (`msdb`) or its last part (`PLACEMENT | ACME_PROD`).

**What each number counts (2.1.0).** A result carries `count_unit` - `samples` (a time SLO), `minutes` (one
counted in minutes), `databases` (backup RPO, restore drills, a `user`-scoped policy) or `items` (the newest cycle of
a counting policy) - and the page prints good / total with it: *0/5 databases* beside *591/598 samples*, where both
read as bare fractions in one column. A PASSED whose data quality is not OK says so under the badge (*data
COLLECTION_FAILED, coverage 92.8%*). A `current_state` or `finding_inventory` row read more than an hour ago says
when (*OK now, read 14 h ago*) - a CHECKDB read once a night is not the present at noon. The CLI's text and the
transition message print each model in its own words: objects, compliant / not ok, breaches - never the `0.0%` a
count of objects used to print.

Coverage, freshness, `NO_DATA` and `minimum_sample_count` are always judged on the **full window**, never on the narrowed cycle: they are questions about the collector, not about the verdict. Error budget and burn rate apply to `time_slo` only — a count of objects or breaches has no budget to burn.

#### Backup RPO (`backup_rpo`)

- **What it reads**: The newest cycle of backup rows (`BACKUP_LAST_RESULT` for SQL Server and Oracle, `POSTGRES_BACKUP_LAST_RESULT` for PostgreSQL) for each target instance.
- **The rule it reuses**: Reuses `dbabrain.lib.backup_policy` (`evaluate_backup_policy`, `collect_evidence`, `policy_is_configured`) with the policy loaded from `data/backup_policy.json` via `dbabrain.lib.data_sources.load_backup_policy`.
- **Why backups are judged here**: backups are graded against `data/backup_policy.json` in the SLA app; the metrics collectors only gather and report ages without grading them. `backup_rpo` directly grades required backup types against warning and critical hours. Data protection is judged as the newest of FULL or DIFF under the `data_backup` objective (allowing weekly-FULL plus daily-DIFF plans to meet SLA), while FULL, DIFF, and LOG are bounded by their per-type thresholds. Each required database and backup type beyond its critical hours, or required with no backup on record, is a breach. If any breach exists, the result is `FAILED`; if only warnings exist, `AT_RISK`; otherwise `PASSED`. Missing policy (`NOT_CONFIGURED`) and missing backup samples (`NO_DATA`) remain distinct from `PASSED`. Findings name the database, backup type, age, and threshold limit, and are the list the pages print (`findings` of each database): a copy to the repository that failed is a breach, a row too old to judge by or a catalog that could not be read is `AT_RISK` - docs/06, *Backup is judged per database against a policy*. How old a row may be is read off `metric_definitions.json`'s interval. The counts are of databases, the policy's own: `total_count` those a backup is asked of, `good_count` those within policy - *12 of 20* here and on every page - and `bad_count` those with at least one breach - while `actual_value` stays the number of breaches the policy compares with `target_value`: until 2026-10-19 the breaches of every (database, type) pair were subtracted from the cycle's rows, and a server whose databases each missed two or three types read `good_count` -14.
- **A server no backup is asked of is not judged**: where `backup_policy.json` turns every requirement off for it, the result is `NOT_CONFIGURED`, not required, and its reason says so - with or without backup rows, and never `PASSED`. A copy dbabrain was to make and that failed is still a breach.
- **How far back a restore reaches** (0.36.0): each result carries `recovery_reach` - the server's backup entries and their point-in-time reach as each entry's newest run recorded it in the backup catalog (`backup_catalog.retention_rows`, the rows `list-backups` and the backup & restore page print). The age says the newest backup is recent; the reach says whether last week can still be restored. It is kept in `details_json`, printed after the reason in a system's *Not passing* table and in the matrix cell's title, and left empty where the catalog holds no retention for the server (or was never created) - never a failure. It does not change the verdict.

#### Restore drill (`restore_drill`)

- **What it reads**: the backup catalog's finished `restore` runs, one row per database whose files a run used
  (`dbabrain.db.restore_drill.drill_runs`) - the whole history, not the policy's window: *never restored* and *restored too
  long ago* are different answers - and every database a backup is held of (`held_databases`), of the servers that are in
  the register and switched on. A store that is down fails the run; a catalog that cannot be read is `NO_DATA` with the
  reason. `backup_restore_history` is not read since 2.7.0.44: it names no server, nothing has written it since 2.2.0, and on
  2026-12-22 it was 16 of the policy's 35 failures.
- **One rule, in one place**: `dbabrain.db.restore_drill` judges, and this policy counts what it says, as the
  backup page, the restore page and `db.cli restore-drill-status` print it. Its answers: `proven`; `slow` (over the RTO,
  WARNING); `stale` (over the deadline, WARNING; over twice it, CRITICAL); `failing` (a drill failed after the last
  success, CRITICAL - when somebody believes they are protected and is not); `never_restored` (drills ran and none
  succeeded, CRITICAL, with the newest one's error); `never_drilled` (nobody tried:
  `restore_drill_policy.json` `defaults.never_drilled_status`, shipped WARNING); `not_required`; `not_judged`.
- **Whose numbers**: the database's own override in `restore_drill_policy.json`, else its server's tier when the policy
  states `objective_from_tier` (below), else the file's `defaults.max_age_hours`; the RTO is the tier's or
  `rto_target_seconds`, which the policy must state as a positive integer.
- **Breach criteria**: every database whose answer is not OK. `total_count` is the databases a drill is asked of,
  `actual_value` those in breach, compared `<= 0`. A database never restored counts: until 2.7.0.44 it was in no count, so an
  estate that drilled one database of ten passed on the one. Each is named `server / database` with the reason.
- **A proof is a run that ended `done`** with no database failed, and - where the run kept its chain - applied a file of
  that database. A run that ended in error after its database was checked is a failure as recorded, and is named:
  `catalog-correct-run` ([08](./08_backup_restore_app.md)) is how such a row is corrected.
- **A database nobody means to drill is named**: an override with `"required": false` leaves it out, on every server that has
  one of that name.

### Service tiers and downtime (2.1.0)

The rules are `dbabrain/lib/sla_tiers.py`.

**An unreachable instance is down.** Every cloud database SLA (RDS, Aurora, Cloud SQL, Azure SQL) counts a minute in which
no connection succeeds as downtime, and so does `unreachable_is_down: true`.

With `unreachable_is_down: true` a minute of a target is **down** when all three hold:

1. every sample of the minute is a connect-phase failure (`CONNECT_FAILED`, `AUTH_FAILED` - refused, timed out, login
   refused); a `QUERY_FAILED` or `PERMISSION_DENIED` sample means a connection succeeded;
2. no sample of it is good;
3. **the collector was working**: another target reached *the same way* - directly, or through the same bridge
   (`sql_access.method` / `bridge_url`, `sla_tiers.access_route`) - was measured in that minute.

Anything else stays unobserved, a monitoring gap: the worker down (no rows), no key or secret, a network failure on
the worker's side (every target fails at once - no peer), the legacy Oracle bridge down (every target behind it fails -
on 2026-11-20 it timed out for 21 hours and both 8i rows read `CONNECT_FAILED`, because its error says "timed out"), a
script error. On the live store's 30 days the rule finds 88 down minutes on ten instances (8 on that SQL Server, 16 on an 8i
instance - `ORA-01034` while its twin answered through the same bridge ...) and keeps 284 bridge minutes per 8i instance
unobserved. The cost, said plainly: an estate with one target per route never counts a down minute, and two instances
down at the same moment through one bridge are unobserved. The store reads the candidate minutes by status and error
type and then only the samples of those minutes (`sla_store.unreachable_minute_rows`, 2.1 s on the live month; the
same read as one statement took 33 s). The rolling windows, the burn windows and the calendar months count the same
minutes (`dbabrain/sla/availability.py`); a cached closed month records which rule counted it and is recounted under
the other. A down minute's rows stop counting as a collection failure; the result's `unreachable_minutes` and
`failures_by_status.UNREACHABLE` carry the count, and its reason says how many minutes were down and how many stayed
unobserved.

**Tiers.** `sla_policies.json` states `tiers` - each with `display_name`, `availability_objective_percent` (`null` =
report only), `rpo_objective_minutes`, `rto_objective_seconds`, `restore_drill_max_age_hours`, `burn_rate_alerts`
(`page` / `ticket` / `none`) and `note`, all required - and `tier_assignments`, one `{server_id, tier, note}` per
instance. The shipped tiers, a starting point to confirm for your own services:

| Tier | Availability | RPO objective | RTO | Drill at least every | Burn alerts |
| --- | --- | --- | --- | --- | --- |
| T1 business critical | 99.9 % (43 min a month) | 30 min | 2 h | 7 days | page |
| T2 production standard | 99.5 % (3 h 36 min) | 2 h | 8 h | 30 days | ticket |
| T3 non-production | report only | 48 h | 24 h | 90 days | none |

A policy with `objective_from_tier: true` grades each unit by its server's tier: a minutes policy against the tier's
availability (its error budget and burn rates too; a `ticket` tier never pages, a report-only tier raises nothing and
reads `REPORTED`, not required); a `restore_drill` policy holds each database to its server's tier - the tier's drill age
is the default age (a per-database override in `restore_drill_policy.json` still wins) and its RTO the limit. **No tier is no verdict**: a unit nobody assigned reads `NOT_CONFIGURED`, not required, *Not judged: no tier is
assigned to ...* - never a borrowed number (rules R50). The page carries a *Service tiers* table (each tier, its
objectives and its instances), a Tier column in the instance matrix, the tier beside each objective (`>= 99.5 · T2`,
`report only · T3`, `no tier`) and in the calendar month table, where a month under its tier's objective is marked
*missed*. The RPO objective is stated and shown; backups are still graded against `backup_policy.json`, whose limits
the restore page reads as the RPO objective.

**Upgrading**: `upgrade-config`'s step `sla-tiers` writes `objective_from_tier: false` and `unreachable_is_down: false`
into a node's policies that state none - judged as before - the shipped tiers where the file has none, and
`tier_assignments: []`: which tier an instance is in is the operator's to say, never guessed from its name or its
`environment`. `data_sources.sla_tier_of_server(server_id)` answers a page that shows one unit's objectives.

**Planned maintenance is not excluded** unless a policy states `maintenance_windows`: a patch restart spends the error budget
like any outage.

**Telegram (`--notify`) — notifies on state change, not on schedule.** The run is every 5 minutes; the message is not. Each run's `{policy @ target: status}` map is compared against the previous stored run (`SlaStore.fetch_previous_state`) and a message is queued only when something crossed a line:

| Situation | Sent? | Message kind |
| --- | --- | --- |
| A policy newly fails, or gets worse (`AT_RISK` -> `FAILED`) | yes | `transition` |
| A policy recovers, or improves without recovering | yes | `transition` |
| Nothing moved, findings outstanding, last message < 24h ago | no | suppressed, reason logged |
| Nothing moved, findings outstanding, last message >= 24h ago | yes | `reminder` |
| Nothing moved, nothing outstanding | no | — |
| First run ever, with findings | yes | `baseline` |

The 24-hour ceiling is `notification.reminder_after_seconds` in `data/sla_policies.json`. The clock runs from the last message **actually queued** for `source_type='sla'`, not from the last run — a run that stayed silent must not postpone the reminder.

The body carries the headline movement, the `new failed / recovered / unchanged` counts, the current fleet totals, and up to six named findings per group; the standing detail stays on the web page, which the message links to. Before this change the app sent every hour and restated every non-passing row: 78 messages in 76 hours averaging 3,852 characters. A change message is typically under 700.

A key that was failing and is simply **absent** from this run is reported as "no longer evaluated", never as recovered — a retired policy must not announce a fix that never happened.

A group configured for the `sla` level receives every SLA run, pass or fail. Without one it is routed by severity to `config.telegram.groups`: any `FAILED` or `BURNING` -> `critical` group, any `AT_RISK`/`NO_DATA` -> `warning` group, else `logging` group. The message's own emoji reflects the **change** (new failure -> critical, recovery-only -> success), applied centrally by `dbabrain/telegram/severity.py`; the producer does not tag. `--notify-always` bypasses all suppression. Requires `config.telegram.enabled = true` and a group for the routed level; otherwise it logs a skip (never errors).

**Web (`--publish-web`)** — renders a self-contained themed page to `<runtime>/reports/sla.html` (plus the day's `YYYYMMDD_sla.html` archive) and refreshes `<runtime>/reports/index.html`, a landing hub linking to the SLA page and the inventory report. Served by the Web host app at `http://<worker>:8080/report_dba/sla.html` and `/report_dba/`. The page is only rewritten when `validate --publish-web` runs (every 5 minutes in the shipped schedule), so a browser hard-refresh may be needed to see a new run.

### A policy graded from SQL task runs (2.2)

The engine read `metric_results` only, so a check only a SQL task can make - a sign-in probe through a web front, a
cluster's health read from its own tables, a queue of stuck batch jobs - could hold no objective without a metric
built for one server. A policy with `sli_source: "sql_runs"` names the tasks by `sql_code` and is graded like any
other time SLO: objective, error budget, tier, burn rate, NO_DATA, STALE, the page and Telegram
(`dbabrain/sla/sql_run_sli.py`). Nothing in the code names an application: the task's SQL decides what is checked.

```json
{"policy_id": "APP_SIGNIN", "display_name": "Sign-in works", "category": "availability",
 "sli_source": "sql_runs", "sql_codes": ["SQLSERVER-071-SIGNIN-PROBE"], "server_ids": ["ACME-192-0-2-31"],
 "policy_model": "time_slo", "aggregation": "minutes", "objective_percent": 99.5, "window_hours": 720,
 "objective_from_tier": true,
 "burn_rate_alerts": [{"severity": "page", "factor": 14.4, "long_window_minutes": 60, "short_window_minutes": 5}]}
```

- **Units**: one per task target, `<server_id>/sql_task/<sql_code>/<target_no>` - every active target of the tasks in
  `sql_targets.json`, or those on `server_ids`. The population is the configuration's: a target with no run reads
  NO_DATA instead of vanishing; an inactive task or target is out of scope; a `sql_code` no task carries is named on
  the policy's row. The tier is the `server_id`'s.
- **A run**: `done` is good; `error` is bad - a task that THROWs when what it checks is wrong is how it says *bad*.
  A run the stale sweep closed for passing its timeout is bad. Not counted: a run still `running`; a **forced** run
  (`run-sql-id --force`, `/spbot_run_sql_task` - the runner writes `trigger: forced` / `scheduled` into
  `sql_runs.metadata_json` since 2.2; an older row has none and counts as scheduled); a run the sweep closed because
  the node running it was gone, or one closed by hand (`close-run`) - a monitoring failure, shown as
  `COLLECTION_FAILED`, the split a metric policy makes. A run after a failure (`retry_interval`) counts like any other.
- **`aggregation: "success_ratio"`**: each counted run in the window is one sample (`runs` on the page).
  **`aggregation: "minutes"`**: each run's verdict holds from its finish until the next counted run's, at most the
  target's `repeat_interval` + `timeout`; a minute nobody covers is unobserved (lower coverage, not a failure). A
  probe every five minutes that fails once is five bad minutes. Tiers and burn rate pairs work as on a metric
  minutes policy; `unreachable_is_down` and `calendar_month_report` are metric-only and refused.
- **Freshness**: the newest counted run older than `freshness_threshold_seconds` - by default the unit's hold - is
  STALE; no counted run in the window is NO_DATA.

## Useful Manual Queries

```sql
-- Latest run's per-instance results, worst first
SELECT policy_id, target_id, status, actual_percent AS sli, objective_percent AS slo,
       budget_remaining_percent AS budget_left, good_count, total_count, window_hours
FROM sla_results
WHERE sla_run_id = (SELECT MAX(sla_run_id) FROM sla_runs)
ORDER BY status, policy_id, target_id;

-- Recent runs
SELECT sla_run_id, finished_at, status, result_count,
       passed_count, at_risk_count, failed_count, no_data_count
FROM sla_runs ORDER BY sla_run_id DESC LIMIT 10;
```

## Common Issues

- Policy returns `NO_DATA`: check `target_ids`/`db_types`, `metric_codes`, `window_hours`, and whether the metrics app has collected matching samples recently.
- Policy returns `STALE`: the samples exist but are older than the freshness threshold — check daemon timing and collector failures, not the policy.
- Permission errors behind `NO_DATA` on PostgreSQL: grant only `pg_monitor` before considering broader access (see [`04_metrics_engine.md`](./04_metrics_engine.md)).
- A failing instance is hidden: it is not — each instance is a separate `sla_results` row. Use per-instance output/queries; only `aggregate: true` collapses to one number.
- No Telegram message: this is usually correct — nothing changed since the last run and the daily reminder is not due. `logs/` records the reason (`sla.notify suppressed: ...`). Otherwise verify `config.telegram.enabled` and a group for the routed level; `--notify-always` forces a send.
- Web page shows an old run: it only regenerates on the scheduled `--publish-web` run (every 5 minutes as shipped); hard-refresh the browser.
- Daemon should not stop on failed compliance: use `--allow-fail`.

## Config Priority

The SLA app resolves its config file using this chain:

1. `--config <path>` CLI argument.
2. `DBABRAIN_SLA_CONFIG` environment variable.
3. `config.sla.json` next to `config.json`, or in the current working directory.
4. `config.json` shared fallback.

The selected source is printed to stderr on startup. App-specific config file: `config.sla.json`.

## The multi-engine contract

Folded in from the former `13_postgresql_metrics_and_sla.md` on 2026-08-15 — that file documented
one engine slice across two apps, so its SLA half belongs here and its metric half in
[`04_metrics_engine.md`](./04_metrics_engine.md). Existing policy fields and commands are
unchanged by the move.

Policies can scope SQL Server, Oracle, PostgreSQL, and MySQL/MariaDB. The app stays pure
post-processing across all of them: it reads `metric_results` and never connects to a monitored
database, so adding an engine is a matter of the metric codes a policy names, not of new
connection code.

`collector -> metric_results -> historical aggregation -> SLI -> SLO evaluation -> SLA rollup -> report`

**Aggregation.** Status success ratio, `minutes` (availability in whole UTC minutes), plus numeric `average`, `minimum`, `maximum`, `sum`,
`count`, `latest`, and p95 `percentile`; comparison operators; rolling-hour windows; minimum
samples; expected collection interval; freshness threshold; maintenance exclusions;
required/optional SLIs; and the missing-data policies `unknown`, `bad`, `good`, `ignore`.

**Availability counted in minutes (`minutes` aggregation).** The cloud SLA rule for uptime: a minute is considered good as long as at least one check within that UTC minute succeeded (`OK` or `LOGGING`), and bad only when every attempt within that minute failed. A minute with no observations is not judged as up or down — it forms the coverage gap (`expected_count = window_hours * 60`, `coverage = observed_minutes / expected * 100`).
Minutes are counted directly in the database store (`SlaStore.minute_counts` and `SlaStore.minute_details`), rather than retrieving raw rows into Python memory. This allows 30-day windows (~1.4 million samples) and closed previous months to be evaluated efficiently in standard SQL. Collection failures (`COLLECTION_FAILURE_TYPES`) and scheduled maintenance windows are excluded inside the query. Both read only `ix_metric_results_server_metric_time_status` - `(server_id, metric_code, collected_at, target_id, status, error_type)`, every column they use - so PostgreSQL never visits the table: through the three-column index it fetched each row from the heap, 22.6 s for one 30-day policy over 8 servers, and the five-minute pass took 211 s on average. Build it on a live store with `db build-index --name ix_metric_results_server_metric_time_status --apply` before the code that declares it starts.

**Multi-window multi-burn-rate alerts (Google SRE Workbook, ch. 5).** Policies with `time_slo` and `minutes` aggregation can opt into `burn_rate_alerts`, specifying pairs of short and long windows:
- A pair fires when **both** its short and long windows burn at or above its factor (`error_rate / error_budget >= factor`).
- Fast burns (`severity: "page"`, e.g. 14.4x over 1h/5m or 6x over 6h/30m) escalate `PASSED` or `AT_RISK` policies to **`BURNING`** status. `BURNING` is ranked immediately after `FAILED` for Telegram critical routing and web presentation, alerting on call immediately when active burn begins and recovering when burn subsides. It does not fail the overall run or exit code.
- Slow burns (`severity: "ticket"`, e.g. 1x over 3d/6h) are reported on the SLA page without changing policy status.
- The shipped policy `INSTANCE_AVAILABILITY_30D` (720 hours, 99.9% target, 1440 minimum samples) configures the three standard SRE burn pairs, and `APP-SLA-VALIDATE` runs every 300 seconds (`repeat_interval: 300`) to evaluate 5-minute windows promptly.

**Calendar month availability reporting.** Policies with `calendar_month_report: true` generate an **Availability by calendar month** table on the published web report, detailing availability %, down minutes, and coverage % for both "this month to date" and "previous closed month". Month boundaries follow the local display timezone (`dbabrain.lib.timezone.display_zone()`). Because older data moves to `metric_results_archive` (which lacks secondary indexes), the closed previous month is computed once with `include_archive=True` and cached in `<runtime_dir>/sla/months/<policy_id>_<YYYY-MM>.json`; later runs read the cache file. A month with no measured minute is not cached (a store that holds none of its rows would otherwise fix it at nothing for ever), and nothing is cached when no runtime folder is named - there is no default folder. Moving a month's file away makes the next run count it again. The month table, the 30-day policy and the five burn windows read their minutes in two queries a policy; on the estate's store the 30-day pair took ~10 s, so a 5-minute run takes ~35-40 s.

**A latency SLO is a share of good samples, not a percentile of mixed rows** (0.30.0).
`SQLSERVER_IO_LATENCY_24H` reads `PERFORMANCE_IO_LATENCY_INTERVAL`, which grades each 10-second sample
by file type (log writes 20 / 50 ms, data reads 50 / 200 ms), and asks that 99 % of samples be good -
the form Google's SRE book gives a latency SLO. A `percentile` over that metric's values would put a
log write and a data read in one number against one threshold, because a policy cannot filter items;
`percentile` stays for a metric whose rows all mean the same thing. The policy is its own, not part
of `SQLSERVER_PERFORMANCE_24H`: a time-SLO pools rows, and up to two per database every 300 s would
outweigh every other metric there.

**Missing observations are not automatically downtime.** `NO_DATA`, `STALE`,
`INSUFFICIENT_DATA`, and maintenance-excluded observations stay distinct — collapsing them into
"failed" would report an outage every time the collector itself was the thing that broke. A
critical *required* SLI fails the overall rollup; optional failures stay visible without masking
required health. Coverage is actual samples over expected samples; burn rate is observed failure
percentage over allowed failure percentage.

**Examples** live in `data/sla_policies.example.json`: the shipped policies with the reasoning beside them, the three tiers and
two sample `tier_assignments`.

A primary with `expected_replica_count=0` is healthy with no replicas; a configured expected
count that is not met is critical. The count is `POSTGRES_REPLICATION`'s `sql_settings` since 2.1.0 - 0 in the
catalog, a primary's own in db_instances.json `metrics.metric_overrides.POSTGRES_REPLICATION.sql_settings` - and
the SQL grades it (docs/04, *`sql_settings`*); `upgrade-config` (`metric-inputs`) moves an older
`metrics.expected_replica_count`.

## Standalone Mode vs Full-Suite Mode

**Full-suite mode** (default): reads `config.json` and the shared runtime store written by the metrics app.

**Standalone mode**: copy `config.sla.json` and `data/sla_policies.json` into the folder the app is started from. The store must resolve to the same database the metrics app writes. If the metrics app has never run, all policies return `NO_DATA`. Telegram/web delivery additionally need the relevant `config.json` sections (`telegram`, `runtime_dir`).

Required config keys: `log_dir`, a resolvable runtime store (plus `runtime_dir` for `--publish-web`, `telegram` for `--notify`).

## Running Outside the Repository

- The `--policies` path defaults to `sla_policies.json` in the resolved data folder (`DBABRAIN_DATA_DIR`, else the tool root's `data/`). Pass it explicitly when running outside the repo.
- The app reads `metric_results` and writes only its own `sla_runs` / `sla_results` (and, on request, `telegram_send_messages` and HTML files). It writes no metric data.
