# SLA/SLO Compliance App

## Purpose

The SLA/SLO Compliance App turns the metric history already collected by the Metrics Engine into service-level reporting. For each policy it computes a **Service Level Indicator (SLI)** — the fraction of "good" metric samples in a time window — and evaluates it against a **Service Level Objective (SLO)** with an **error budget**. It is pure post-processing: it **never connects to a monitored database**. Its only input is the `metric_results` table; its only outputs are the `sla_runs` / `sla_results` tables and (optionally) a Telegram message and an HTML page.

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
- **Statuses**: `REPORTED` (2.1.0: a unit of a report-only tier - measured and shown, judged against nothing, never red, never paged), `PASSED` (meets SLO), `AT_RISK` (still meets SLO but `budget_remaining_percent <= at_risk_budget_percent`), `BURNING` (a fast multi-window burn rate alert has fired; ranked immediately after FAILED for notifications and web display; does not fail overall run), `FAILED` (below SLO), `NO_DATA` (no samples in scope). A run's overall status is `FAILED` if any result is `FAILED` or `NO_DATA`.
- **`NOT_CONFIGURED` is the run-level answer when there is no policy at all** (2026-09-16): `data/sla_policies.json` absent, empty, or every policy in it inactive. With nothing to evaluate there is nothing to fail, and the summary used to fall out of that as **`PASSED`** — a green SLA page over an estate nobody had written a single objective for. A missing config file must never make a page say something false, the same rule `backup_policy.json` follows: *"no rule required this" and "no rule exists" must never produce the same sentence.* The summary's `reason` names the file and the word **unjudged**, the page draws `NO_DATA`'s blank marker rather than a green tick, and the command still exits 0 — `APP-SLA-VALIDATE` is in the shipped schedule, and a correct install logging a failure every cycle teaches its reader to ignore the log. A policy file the caller **names** on the command line still raises when it is missing; only the default path is a configuration state.

## Runtime Tables

- Reads `metric_results` (written by the Metrics Engine). Intentional data dependency, not a code import — the SLA app imports no domain logic from metrics/reports/telegram.
- Reads `sql_runs` (written by the SQL task runner) for a policy with `sli_source: "sql_runs"` (2.2), and the task configuration through `lib.sql_task_catalog`.
- Writes `sla_runs` (one header row per validation) and `sla_results` (one row per policy **per instance**). Lazy column migration adds `sla_runs.result_count`, `sla_results.target_id` and `sla_results.details_json` to stores created by earlier versions.
- With `--notify`, queues a row in `telegram_send_messages` (the Telegram app's send queue).
- When launched by the App Command Daemon, daemon-level execution is tracked in `job_runs`.

## Config Files

`data/sla_policies.json` holds a `sla_policies` array. Fields:

| Field | Meaning |
| --- | --- |
| `policy_id`, `name`, `description` | Identity and human labels. |
| `active` | Only `true` policies are loaded. |
| `target_ids` **or** `db_types` | Scope: an explicit list of instances, **or** every target of these db types. One is required. |
| `metric_codes` | Metric codes whose samples form the SLI (e.g. `INSTANCE_STATUS`, `DATABASE_STATUS`, `BACKUP_AGE`). |
| `objective_percent` | The SLO target (e.g. `99.9`). |
| `window_hours` | SLI window (e.g. `24`, `168`). |
| `good_statuses` | Statuses counted as good (default `["OK", "LOGGING"]`). Everything else is bad. |
| `at_risk_budget_percent` | AT_RISK threshold on remaining budget (default `25.0`). |
| `aggregate` | `true` = one fleet-wide result instead of per-instance (default `false`). |
| `category` | Free-form grouping label (e.g. `availability`, `backup`). |
| `objective_from_tier` | 2.1.0, **required** on a `minutes` policy and a `restore_drill` policy: `true` grades each unit against its tier (see *Service tiers and downtime*), `false` against the policy's own objective. |
| `sli_source` | 2.2: `metric_results` (default, every policy before 2.2) or `sql_runs` - graded from the runs of SQL tasks (see *A policy graded from SQL task runs*). |
| `sql_codes`, `server_ids` | 2.2, with `sli_source: sql_runs` only: the tasks by `sql_code`, and optionally only their targets on these servers. They are its scope: `metric_codes`, `target_ids` and `db_types` are refused on it. |
| `unreachable_is_down` | 2.1.0, **required** on a metric `minutes` policy (refused as `true` on a `sql_runs` one): `true` counts a minute the instance refused every connection in as down when the collector was working; `false` leaves it unobserved, as before. |

The same file holds `tiers` (`{name: tier}`) and `tier_assignments` (`[{server_id, tier, note}]`), and an
`_error_budget_policy` note (2.1.0).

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

Three levels, top to bottom - the estate, each database engine, each instance - laid out the way
an SLO dashboard is read (overall verdict, a panel per group, a status grid, the breaches, the
detail). It was rebuilt on 2026-10-02 at the operator's word: the old page listed SLI codes per
question with no instance named (*AVAILABILITY_SUCCESS_RATIO: STALE* sixteen times) and could not
say "PostgreSQL is fine, SQL Server is not". It inlines `lib.page_style` - the stylesheet the
report pages share - and, since 2026-10-30, the Tabler rules it uses (`lib.page_kit`, see
`docs/06_reports_app.md`), plus its own few rules (engine cards, the matrix's group rows, the folded
instance blocks).

| Section | What it answers |
| --- | --- |
| Masthead | the overall verdict, *N instances on M engines, x of y checks passed*, the six counters below |
| **By database engine** | one card per engine (`lib.engine_sections`: SQL Server, Oracle, PostgreSQL, MySQL, Host only, Other): its verdict, the share of its checks that pass, failed / cannot measure / at risk / passed, *bad right now*, and the instances to look at |
| **Instance matrix** | rows grouped by engine, one per instance (`server_id`); a column per SLI area that has a check (availability, backup & recovery, replication / HA, performance, capacity, integrity & operations, monitoring); a cell is the worst check in that area with its reading, the policy, objective and data quality in its tooltip |
| **Needs attention** | every check that did not pass, worst first, naming its engine and instance, with now / measured / objective / data quality / why |
| **Instance detail** | grouped by engine, one collapsible block per instance - open when anything in it did not pass |
| Recent runs | the newest `WEB_HISTORY_LIMIT` runs |

The engine is the middle segment of `target_id` (`<server_id>/<db_type>/<service>`); a result whose
target is `*` names no machine and is listed last as *Fleet-wide*.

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
| `restore_drill` | the whole of backup_restore_history | count of databases in breach | restore drill freshness and RTO evaluated against data/restore_drill_policy.json and rto_target_seconds |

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

**What each number counts (2.1.0, 1.525).** A result carries `count_unit` - `samples` (a time SLO), `minutes` (one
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
- **Why backups are judged here**: Operator decision (2026-10-15): backups are graded against `data/backup_policy.json` in the SLA app; the metrics collectors only gather and report ages without grading them. Under the earlier `time_slo` policy `ALL_BACKUP_HEALTH_7D`, only sample statuses were counted, and `BACKUP_LAST_RESULT` reported status `OK` regardless of age — allowing a 133-day-old log backup to read as compliant. `backup_rpo` directly grades required backup types against warning and critical hours. Data protection is judged as the newest of FULL or DIFF under the `data_backup` objective (allowing weekly-FULL plus daily-DIFF plans to meet SLA), while FULL, DIFF, and LOG are bounded by their per-type thresholds. Each required database and backup type beyond its critical hours, or required with no backup on record, is a breach. If any breach exists, the result is `FAILED`; if only warnings exist, `AT_RISK`; otherwise `PASSED`. Missing policy (`NOT_CONFIGURED`) and missing backup samples (`NO_DATA`) remain distinct from `PASSED`. Findings name the database, backup type, age, and threshold limit. The counts are of databases - `total_count` the databases judged, `bad_count` those with at least one breach - while `actual_value` stays the number of breaches the policy compares with `target_value`: until 2026-10-19 the breaches of every (database, type) pair were subtracted from the cycle's rows, and a server whose databases each missed two or three types read `good_count` -14.
- **How far back a restore reaches** (0.36.0, 1.233): each result carries `recovery_reach` - the server's backup entries and their point-in-time reach as each entry's newest run recorded it in the backup catalog (`backup_catalog.retention_rows`, the rows `list-backups` and the backup & restore page print). The age says the newest backup is recent; the reach says whether last week can still be restored. It is kept in `details_json`, printed after the reason in the *Needs attention* table and in the matrix cell's title, and left empty where the catalog holds no retention for the server (or was never created) - never a failure. It does not change the verdict.

#### Restore drill (`restore_drill`)

- **What it reads**: every row of `backup_restore_history` (`dbabrain.db.backup_restore_history.drill_rows`, the
  query `db.cli restore-drill-status` uses too), and the backup catalog's finished `restore` runs, one row per
  database they restored (`catalog_drill_rows`, 0.36.0) - every script-driven drill is there and only there - not the policy's window: "never drilled" and "drilled too long
  ago" are different verdicts, and a window would turn the second into the first. A store that is down fails
  the run; a table that cannot be read is `NO_DATA` with the reason. The backup RPO policy reads its rows through
  `SlaStore.fetch_metric_samples(..., with_message=True)` - the message carries each backup's recovery model and
  finish time.
- **The rule it reuses**: Reuses `dbabrain.db.restore_drill.evaluate` and `load_restore_drill_policy` from `dbabrain.db.restore_drill`.
- **Why restore drills are per database**: The `backup_restore_history` table records drills at database level with `database_name` and has no `server_id` (a single database can be restored to different hosts). The policy is therefore evaluated per database at fleet scope (`target_id = "*"`), matching how `restore-drill-status` reports. A catalog row names its source server, and those are keyed `(server_id, database)` - two servers each with a database of one name are two drills, named `server / database` in a breach (0.36.0); a history row, which names no server, keeps the name alone.
- **A retired drill is named, not inferred**: an override in `restore_drill_policy.json` with `"required": false` leaves that database out (`restore_drill.is_drilled`), here and in `restore-drill-status`. The history keeps a switched-off drill's last success for ever, and cannot say which drills are retired - its `restore_id` is its own row number, and a whole-instance restore entry names no database. Reviewed against the estate on 2026-10-16: four databases whose entries had been off since June to August were the whole of the breach; named retired, the policy passes on the drills that run.
- **Breach criteria**: A database breaches when `restore_drill.evaluate` marks its drill as never-done, stale, or newest-attempt-failed, or when its newest successful drill took longer than the policy's `rto_target_seconds`. The `rto_target_seconds` field is required and validated as a positive integer for `restore_drill`. `actual_value` is the count of databases in breach, compared `<= 0`. Findings name the database, last success timestamp, restore duration, and RTO target.

### Service tiers and downtime (2.1.0)

Asked by the operator on 2026-12-11 (*continue 2.1, do all of it as recommended*), from
`audits/20261211_audit_sla_standards_gap.md` gaps 1, 2 and 8. The rules are `dbabrain/lib/sla_tiers.py`.

**An unreachable instance is down.** Every cloud database SLA (RDS, Aurora, Cloud SQL, Azure SQL) counts a minute in which
no connection succeeds as downtime. Until 2.1.0 `SlaStore.minute_counts` left every `CONNECT_FAILED` / `AUTH_FAILED` /
`QUERY_FAILED` / `PERMISSION_DENIED` minute out as *unobserved*: an outage lowered coverage, never availability, and fed
no burn pair. Read on the live store on 2026-12-11: a production SQL Server restarted twice for a cumulative update on
2026-12-07 06:11-06:20Z (`started=` moved 13:16:08 and 13:21:01 local); eight minutes refused every connection while 20
other instances answered, and INSTANCE_AVAILABILITY_30D read **100.0 % (40,096 / 40,096 minutes)**. Counted down it is
**99.98 %, 8 of the 43.2 minutes** a 99.9 % month allows.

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
instance. The shipped tiers (the audit's proposal, to be confirmed by the operator):

| Tier | Availability | RPO objective | RTO | Drill at least every | Burn alerts |
| --- | --- | --- | --- | --- | --- |
| T1 business critical | 99.9 % (43 min a month) | 30 min | 2 h | 7 days | page |
| T2 production standard | 99.5 % (3 h 36 min) | 2 h | 8 h | 30 days | ticket |
| T3 non-production | report only | 48 h | 24 h | 90 days | none |

A policy with `objective_from_tier: true` grades each unit by its server's tier: a minutes policy against the tier's
availability (its error budget and burn rates too; a `ticket` tier never pages, a report-only tier raises nothing and
reads `REPORTED`, not required); a `restore_drill` policy holds each database to its server's tier - the tier's drill age
is the default age (a per-database override in `restore_drill_policy.json` still wins) and its RTO the limit; a drill row
that names no server (`backup_restore_history`) keeps the file's defaults and the policy's `rto_target_seconds`, and
says so. **No tier is no verdict**: a unit nobody assigned reads `NOT_CONFIGURED`, not required, *Not judged: no tier is
assigned to ...* - never a borrowed number (rules R50). The page carries a *Service tiers* table (each tier, its
objectives and its instances), a Tier column in the instance matrix, the tier beside each objective (`>= 99.5 · T2`,
`report only · T3`, `no tier`) and in the calendar month table, where a month under its tier's objective is marked
*missed*. The RPO objective is stated and shown; backups are still graded against `backup_policy.json`, whose limits
the restore page reads as the RPO objective.

**Upgrading**: `upgrade-config`'s step `sla-tiers` writes `objective_from_tier: false` and `unreachable_is_down: false`
into a node's policies that state none - judged as before - the shipped tiers where the file has none, and
`tier_assignments: []`: which tier an instance is in is the operator's to say, never guessed from its name or its
`environment`. `data_sources.sla_tier_of_server(server_id)` answers a page that shows one unit's objectives.

**Error budget policy** (gap 8; `_error_budget_policy` in `data/sla_policies.json`, after the SRE workbook's example
policy - a proposal for the operator to confirm): a Tier 1 or Tier 2 unit whose 30-day budget is spent (FAILED on
INSTANCE_AVAILABILITY_30D) takes no change but fixes for the cause until it is back within its objective; one incident
taking more than 20 % of the budget gets a written post-mortem in `audits/`; a BURNING unit is worked as an incident;
the budget is reviewed monthly from the calendar month table. Planned maintenance is **not** excluded - no
`maintenance_windows` is set - so a patch restart spends budget like any outage (a production server's on 2026-12-07 did).

**Not built from the audit** (each needs a decision or another owner): a recurring maintenance calendar (gap 3); retiring
ALL_BACKUP_HEALTH_7D and the per-engine 24 h availability policies (gap 4, the operator's call); RPO as time attainment and
a backup success-rate SLI (gaps 6, 7 - they read the backup catalog, and RPO per tier belongs in `backup_policy.json`);
latency SLOs (gap 9 - needs a "share under a threshold" aggregation and the metrics' owners); Oracle replication in an
SLO (gap 10); a minimum of bad minutes per burn pair (gap 11); an off-site copy SLI (gap 12); RTO including the check
step (gap 13); moving saturation and health signals out of the verdict (section e.6).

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
Minutes are counted directly in the database store (`SlaStore.minute_counts` and `SlaStore.minute_details`), rather than retrieving raw rows into Python memory. This allows 30-day windows (~1.4 million samples) and closed previous months to be evaluated efficiently in standard SQL. Collection failures (`COLLECTION_FAILURE_TYPES`) and scheduled maintenance windows are excluded inside the query. Both read only `ix_metric_results_server_metric_time_status` - `(server_id, metric_code, collected_at, target_id, status, error_type)`, every column they use - so PostgreSQL never visits the table (2.2, ORD 559): through the three-column index it fetched each row from the heap, 22.6 s for one 30-day policy over 8 servers, and the five-minute pass took 211 s on average. Build it on a live store with `db build-index --name ix_metric_results_server_metric_time_status --apply` before the code that declares it starts.

**Multi-window multi-burn-rate alerts (Google SRE Workbook, ch. 5).** Policies with `time_slo` and `minutes` aggregation can opt into `burn_rate_alerts`, specifying pairs of short and long windows:
- A pair fires when **both** its short and long windows burn at or above its factor (`error_rate / error_budget >= factor`).
- Fast burns (`severity: "page"`, e.g. 14.4x over 1h/5m or 6x over 6h/30m) escalate `PASSED` or `AT_RISK` policies to **`BURNING`** status. `BURNING` is ranked immediately after `FAILED` for Telegram critical routing and web presentation, alerting on call immediately when active burn begins and recovering when burn subsides. It does not fail the overall run or exit code.
- Slow burns (`severity: "ticket"`, e.g. 1x over 3d/6h) are reported on the SLA page without changing policy status.
- The shipped policy `INSTANCE_AVAILABILITY_30D` (720 hours, 99.9% target, 1440 minimum samples) configures the three standard SRE burn pairs, and `APP-SLA-VALIDATE` runs every 300 seconds (`repeat_interval: 300`) to evaluate 5-minute windows promptly.

**Calendar month availability reporting.** Policies with `calendar_month_report: true` generate an **Availability by calendar month** table on the published web report, detailing availability %, down minutes, and coverage % for both "this month to date" and "previous closed month". Month boundaries follow the local display timezone (`dbabrain.lib.timezone.display_zone()`). Because older data moves to `metric_results_archive` (which lacks secondary indexes), the closed previous month is computed once with `include_archive=True` and cached in `<runtime_dir>/sla/months/<policy_id>_<YYYY-MM>.json`; later runs read the cache file. A month with no measured minute is not cached (a store that holds none of its rows would otherwise fix it at nothing for ever), and nothing is cached when no runtime folder is named - there is no default folder. Moving a month's file away makes the next run count it again. The month table, the 30-day policy and the five burn windows read their minutes in two queries a policy; on the estate's store the 30-day pair took ~10 s, so a 5-minute run takes ~35-40 s.

**A latency SLO is a share of good samples, not a percentile of mixed rows** (1.155, 0.30.0).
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

**Examples** live in `data/sla_policies.example.json`, which carries one policy per shape with the reasoning beside it:
standalone, primary with two replicas, standby, Docker, HA lab, target/database overrides,
maintenance, heavy scheduling, OS exclusions, and Telegram summary configuration.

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
