# SQL Task Runner

## Purpose

The SQL Task Runner runs scheduled SQL task workflows against configured targets and records success/failure in the runtime store.

## Package / Files

- `dbabrain/sql_tasks/` - the runner is `runner.py` (the CLI, the scheduler scan, the forced-run gate, and `run_one_sql_task`) over four modules, in import order: `runner_plan.py` (the execution plan, the progress line, the notify rule), `runner_parameters.py` (named, positional and legacy DEFINE values, bound into the SQL), `runner_output.py` (the result formatted, trimmed for the store, written to a file, queued to Telegram) and `runner_execute.py` (the SQL files resolved, the login stated, the text checked, the run bounded by its deadline, a failed connect diagnosed). `runner` re-exports every name; a test replaces a collaborator with `conftest.patch_sql_runner`, which reaches every module that binds it
- `data/sql_commands.json`
- `data/sql_targets.json`
- `assets/tasks/` — the SQL, and `assets/tasks/python/` for a task fed by a program
- the runtime store declared in `data/store_config.json` (`runtime/dbabrain.sqlite` when the backend is `sqlite`, which is where a fresh `init` starts; PostgreSQL when the file says so)

## Runtime Tables

- Reads `sql_runs` to decide whether a target/task is due.
- Writes `sql_runs` for each attempted task run: what ran and how it ended, and its result only while that is small
  ([*What a run's row keeps of its result*](#what-a-runs-row-keeps-of-its-result-stored_resultmax_bytes-29)).
- May queue notifications in `telegram_send_messages` when configured.

## Config Files

`data/sql_commands.json` defines SQL command IDs/codes and SQL script definitions using `script_type` plus `script_path` or `script_paths`. `data/sql_targets.json` maps commands to database targets, credentials, optional `database_name`, repeat intervals, time windows, timeout, and alert behavior, and states once for the whole file how large a result a run keeps in the store (`stored_result.max_bytes`).

**Timezone**: `time_window` hours are the **configured timezone** (`config.json` → `timezone`), so `from_hour: 1` runs at 01:00 in that zone on every node, whatever clock the host keeps. Store rows (`sql_runs.created_at` etc.) are written in **UTC (+00)** on either backend and are unaffected; the CLI listings render them on the display clock and print its offset. See "Timezone convention" in [`docs/13_common.md`](./13_common.md).

For SQL Server targets, set `database_name` in `data/sql_targets.json` when a task must execute inside a specific database, for example `"database_name": "Globex_Prod"`. `service_name` identifies the database service/instance target; it is not the execution database name. When `database_name` is omitted, SQL Server tasks connect to `master`.

**Connect first, ask the server on failure** (0.23.0). Before a run, the target is looked up in
`db_instances.json` by `server_id` + `db_type` + `instance_name` - what connecting needs, the
instance compared ignoring case on SQL Server - and nothing else: the record's `database_names` is
**not** a gate.

- an instance the server's record does not have fails naming the ones it has (*`ACME-…-11` has no
  sqlserver instance 'APPINST' in db_instances.json - it has: MSSQLSERVER*); `sql-target-add` refuses
  it at registration, the same way, when the inventory has records;
- a database that does not open (4060) is diagnosed by asking the server - `common.cli
  list-databases` in `master`, same login: *does not exist … did you mean 'APPDB_Testing'?*, *the
  server has 'APPDB_Prod' - use that spelling*, or *exists, but this login cannot open it*; a login
  refused (18456) and an instance not reached are named as such; the driver's own words follow;
- messages and log lines name a SQL Server target as `server/instance.database` - `master` when no
  database is named - and never by its `service_name`; the Telegram block shows `database_name`
  instead. `lib/sql_task_target.py` is the rule.

**Autocommit tasks.** By default a SQL Server task runs inside one transaction and commits at the end (atomic; a mid-script failure rolls back). Set `"autocommit": true` on the `sql_commands.json` entry to run with the connection in **autocommit mode** — no wrapping transaction, each batch commits on its own. Required for procedures that refuse to run inside an open transaction, e.g. `pay.usp_CloseMonth` raises `must not be called inside an active transaction because RUNNING logs must be committed before SQL execution`. Note two things also apply to such scripts: an EXEC parameter must be a **constant or variable**, never an inline expression (`@p = CAST(DATEADD(...) AS DATE)` fails with *Incorrect syntax near 'DATEADD'* — compute it into a `DECLARE`d variable first); and `GO` batch separators are honored (each batch runs in order).

SQL files live under `assets/tasks/`, and a task fed by a program keeps that program in `assets/tasks/python/` (see `input_type` below). `script_type=array` runs multiple files in the configured order, `script_type=folder` runs discovered `*.sql` files sorted by filename, and execution stops at the first failed file. Folder tasks treat filenames as execution order: schema or table-structure changes that stored procedures depend on must have an earlier prefix such as `001_...`. Before running or approving a folder task, use dry-run output to inspect `file_order=[...]`, not just the file count.

## Where the rows come from: `input_type`

`script_type` says what the SQL half is. **`input_type` says where the task's rows come from**, and
the two are separate fields on purpose:

| Field | Values | Says |
| --- | --- | --- |
| `script_type` | `single` \| `array` \| `folder` | one SQL file, a listed order, or a discovered folder |
| `input_type` | `none` (default) \| `python` | nothing feeds the SQL, or a program does |

`none` is every task that existed before this: the SQL is the whole task and runs once per file.
`python` runs a program first, reads **one JSON document from its stdout**, and hands the rows to
that same SQL — as a bound parameter, in batches, through the same executor and the same credential
as every other task.

They were briefly one field (`script_type: "python"`) and that was wrong within the hour: it makes
every combination of the two a new word, and the first thing it forced was a python task pretending
to be an `array` — a spelling right about the files and silent about the part that matters. A fetch
feeding a *folder* of scripts is a sentence the config can now say.

```json
{
  "sql_id": 31, "sql_code": "SQLSERVER-031-LOAD-ATTENDANCE", "db_type": "sqlserver",
  "script_type": "single",
  "script_path": "assets/tasks/sqlserver/031_load_attendance.sql",
  "input_type": "python",
  "input": {
    "script": "assets/tasks/python/get_attendance.py",
    "args": ["--fromdate", "{fromdate}", "--todate", "{todate}"],
    "rows_path": "data", "parameter": "payload", "batch_rows": 2000,
    "timeout_seconds": 900, "accept_exit_codes": [0]
  },
  "parameters": [
    {"name": "payload", "type": "nvarchar(max)"},
    {"name": "fromdate", "type": "date"}, {"name": "todate", "type": "date"}
  ]
}
```

The program lives in `assets/tasks/python/`. Its contract is four rules:

1. **One JSON object on stdout**, and nothing else there. A file would need a path both sides agree
   on, cleanup nobody does, and a rule about last run's leftovers; stdout has none of that.
2. **The rows are a list**, under `input.rows_path` (default `data`). Every other top-level key —
   `status`, `total`, `errors` — is kept in `sql_runs.metadata_json`, under `input.envelope`.
3. **Progress goes to stderr**, which is captured (tail, 4000 chars) and never parsed.
4. **Exit 0**, or the task fails having sent nothing. `accept_exit_codes: [0, 1]` opts into a
   partial pull — the case this feature invites, because a fetcher that gives up on half its pages
   and still prints what it got produces a load that looks exactly like a complete one.

**The program is never handed the passphrase.** `DBABRAIN_SECRET_KEY`, `DBABRAIN_KEY_BASE64`,
`DBABRAIN_SECRET_SOCKET` and `SQLCMDPASSWORD` are taken out of its environment: a fetcher is an HTTP client
or vendor code and never needs the key to every credential. A program that does the database work
itself - SQLSERVER-030, `calculate_working_hour_queue.py`, which runs a stored procedure per queue
row on ten connections - asks for **its target's connection** instead:
`"input": {..., "target_connection": true}`. The runner, which has already resolved that target's
login for the task's own SQL, writes `{"connection": {...}}` to the program's **stdin** - one login,
never an argument (`ps` shows those), never the environment (everything the program starts would
inherit it). The program hands it to `sql_run.resolve_stated_connection` and connects. On 0.26.0,
which had neither, such a program failed every run with *No decryption key provided*. Only `true`
counts; anything but a boolean is refused, by `sql-command-add` and by the runner.

**A program that reads a second database names it: `input.source_connection`**. The
attendance tasks read an open API (SQL029) and a clock-in device (SQL036) and needed no login; an
asset system on MariaDB feeding a SQL Server table does, and the program had no way to hold one but
a password in a file. So the command names the source the way a target is named, and never with a
password:

```json
"input": {"script": "assets/tasks/python/get_assets.py", "parameter": "payload",
          "source_connection": {"server_id": "ACME-192-0-2-57", "db_type": "mysql",
                                "credential_name": "mysql_assets_reader"}}
```

The runner resolves it like a target - `find_instance` in the inventory, the login by
`credential_name` from `users.json` under the **source's** engine, the password by `password_ref`
from the store - and writes it to the program's stdin as `{"source_connection": {...}}`, beside
`connection` when `target_connection` is also asked for. The program runs its SQL there and prints
the rows like any fetcher. Switching the login is one edit in `users.json`; the command and the
program do not change. An instance or login the runner cannot find fails the task with the reason
before the program starts. `sql-command-add` refuses a `source_connection` missing `server_id`,
`db_type` or `credential_name`, one carrying any other key (a `password` above all), and one whose
instance is not in `db_instances.json`.

**`input.payload_format: "xml"` for a SQL Server older than 2016**. `OPENJSON` arrived
in 2016, and the first source-fed task writes to a SQL Server 2008 R2. With `xml` each batch is
`<rows><row McSerialNumber="COMP0001" Factory="F1" .../></rows>` - one element per row, one
attribute per key, a `None` left out so `value()` reads NULL - and the SQL reads it on any version:

```sql
DECLARE @x xml = @payload;
SELECT r.value('@McSerialNumber', 'nvarchar(255)') FROM @x.nodes('/rows/row') AS t(r);
```

An empty pull is `<rows />`. A key that cannot be an attribute name, or a character XML 1.0 cannot
carry, fails the task naming the row: changing either to fit would load a value that is not the
source's. `json` stays the default and is not written into the command.

**A program that works on the database's host, and reports what it did: `input.host_connection`
and `input.rows_as_result`** (2.2.0). The Oracle 8i idle-session task (SQL task 42) KILLs a session
over SQL and then `orakill`s its thread on the Windows host over WMI, one session at a time - on 8i a
session's server process is a thread inside oracle.exe, and `KILL SESSION` alone leaves it holding a
`processes` slot. Such a program needed two things it could not have:

- **The host's login.** `"host_connection": true` writes `{"host_connection": {...}}` to its stdin -
  the target's `cmd_access` with the password resolved and the machine's facts, the `access` block
  `common.cli run-cmd` takes (`request_fill.host_access`). The program states whole `run-cmd`
  requests with it (rules R09); it still opens no store. With `target_connection` on a bridge target
  the runner also writes `sql_secrets` - only the secrets that target's `sql_access` names - so it can
  state whole `run-sql` requests too. A target with no `cmd_access` fails the task before the program
  starts.
- **A place for its rows.** `"rows_as_result": true` makes the program's rows the run's **first
  result set** (columns are the rows' keys, in the order first seen) and binds them to nothing: the
  SQL runs once, as written, and needs no `parameter`. It reads what the work left - task 42's reads
  `processes`, `KILLED` and orphan processes after the kills. The output file (`txt` writes each
  table as its own section) holds both.

```json
"input": {"script": "assets/tasks/python/sql_and_host_steps.py",
          "args": ["--spec", "assets/tasks/oracle/oracle8i_lbr_idle_ltr/042_kill_idle_sessions.steps.json",
                   "--set", "username={username}", "--set", "min_idle_seconds={min_idle_seconds}"],
          "timeout_seconds": 2700, "target_connection": true, "host_connection": true,
          "rows_as_result": true},
"parameters": [{"name": "username", "type": "varchar(30)", "default": "LTR"},
               {"name": "min_idle_seconds", "type": "int", "default": "86400"}]
```

**Such a task is a spec, not a program**. `assets/tasks/python/sql_and_host_steps.py` is
generic: its spec names a list query and the steps each listed row goes through - a SQL file or a
host command, with the regex its output must (`expect`) and must not (`refuse`) match, how often to
try (`attempts`), what to keep (`record`), and whether a dry run runs it. `{name}` in a SQL file, a
command or a regex is a value the spec declares with its kind (`name`, `number`, `path`, `flag`),
set by `--set`, or a column of the listed row - which goes into SQL or a command only as a plain
token. A new task of the kind is a new spec and SQL files; dbabrain and the program stay as they are.

**A declared parameter's `default` fills its `{name}` in `input.args`** when the run gives none
(2.2.0) - a scheduled run gives none, a manual one may give `--param`. Before, an argument naming a
parameter failed every scheduled run, so a value the program needed was written into its args or its
code. On a bridge target the same parameters reach the task's SQL as `&NAME`.

A program that exits outside `accept_exit_codes` still fails the run, its rows unwritten:
`sql_and_host_steps.py` exits 2 when a step does not come out as expected, and writes the list and
each finished row to stderr first, so the failed run's error holds them.

**Batching is not optional.** Each batch of `batch_rows` rows is one execution of the SQL, with the
JSON array bound to the parameter named in `input.parameter` — which must also appear in
`parameters` (type `nvarchar(max)`), because that entry is what writes the `DECLARE` the script
reads. Ten days of one estate's attendance scans is tens of thousands of rows and megabytes of
JSON; a single `nvarchar(max)` that size is something the driver, the network and `OPENJSON` each
get to be slow about at once. It also bounds what a failure costs — the run stops on batch 7 of 30
having committed 6, and the log says so.

Within a batch, **every file runs before the next batch starts**: stage, merge, log, then the next
few thousand rows. An empty pull still runs the SQL once, with `[]`, so a quiet day is a task that
says so rather than a task that did not run.

**`final_script_paths` runs once, after the last batch.** A step that rolls the loaded rows onward —
a proc that moves them into the table the application reads, say — is not a row consumer, and per
batch it fires once per batch: 29 times for a window that arrives in 29 batches, which is neither
what it means nor what it costs. It is a third axis, orthogonal to both the others, and it is
**not** handed the payload:

```json
"script_path": "assets/tasks/sqlserver/031_load.sql",
"final_script_paths": ["assets/tasks/sqlserver/031_sync.sql"]
```

Binding the payload to a final step would be the subtlest possible way to write something that
looks like it saw every row and saw one batch of them. A task with no `final_script_paths` plans
exactly as it always did.

The SQL is ordinary T-SQL from there:

```sql
INSERT INTO #stage (Code, TransTime)
SELECT j.code, j.at
FROM   OPENJSON(@payload) WITH (code nvarchar(60) '$.code', at datetime2 '$.at') AS j;
```

What the run row records, before any SQL runs: rows fetched, batch count, duration, exit code, the
document's envelope, and the stderr tail. A fetch that fails leaves all of that too — a failure
with nothing to look at is the one thing a scheduled task must not produce.

Three refusals worth knowing, each of them a config error caught at load rather than at 01:00: an
`input` block with `input_type: none` (nothing would read it), a `parameter` the command does not
declare (no `DECLARE`, and the SQL fails on an undeclared variable - unless `rows_as_result` binds nothing), and an `input.script` that
resolves outside the tool root (configuration that can name any file on the machine is
configuration that can run any file on the machine).

## Data Flow

SQL command config + target config + credentials + SQL files -> due/time-window check -> SQL execution -> `sql_runs` row -> optional Telegram queue row for logging or error alerts.

**The SQL itself runs in `python -m dbabrain.common.cli run-sql`**, one request object
per task target, not on a connection this app opens. It used to open one — and therefore carried
its own opinion on driver choice, the ODBC→pymssql fallback, batch splitting and which transport
an Oracle 8i target uses. `execute_on_target` now states the run and reads the answer:

| What the task decides | Request field |
| --- | --- |
| where, and as whom | `connection` - the instance and login this app already resolved, password included (`task_connection`, since 0.24.0: `run-sql` reads no configuration, rules R09), `target` as the label, `database_name` |
| the commit mode | `autocommit` / `commit` — an autocommit task commits per batch, which is what procs rejecting `@@TRANCOUNT > 0` need |
| **two** timeouts, kept apart | `timeout_seconds` (statements) and `connect_timeout_seconds` — a task allowed twenty minutes must not wait twenty minutes to learn the host is down |
| how many rows and sets to keep | `max_rows`, `capture: "all"`, `max_result_sets: 0` |
| what a parameter means here | `prelude` + `params` (bound) on SQL Server; `named_params` (bound, `:name`) and on Oracle `define` (`&name`) on a direct Oracle or PostgreSQL connection; `define` (SQL*Plus substitution) on an 8i one, which binds nothing |
| which transport | `sql_access`, straight off the target - and for an 8i bridge its signing secret in `secrets`, read here (`request_fill.bridge_secrets`) because `run-sql` opens no store |

The request carries a password, so it goes on `run-sql`'s stdin (`dbabrain.transport` does that).
Every result set is asked for and the first **five** are stored, as they always were; the rows of
the rest are still counted into the run's `row_count`, so a task never reports fewer rows than it
read. Before the switch both resolvers were run over all 12 configured task targets and agreed on
ip, port and login for every one.

## JSON Export Outputs

A task that should deliver its rows as JSON says so on its target: `"output": {"format": "json", ...}`. The run writes the result sets through the same renderer as every other file format (`{"columns": [...], "rows": [[...]]}`, see *Result delivery: the `output` block* below) and queues the file as a Telegram document; `/spbot_run_sql_task <sql_id>` runs it on demand. There is no per-task export command: the bespoke `/spbot_json_exp_ticket_detail`, which pinned one estate's `sql_id` in its argv, was removed when `json` became an output format.

Normal SQL task runtime output is written to `logs/sql_tasks_runtime.log`. Telegram failure replies should not dump normal `LOGGING` lines from that file/stdout; they should show stderr or the meaningful final error line.

## How to Run

```powershell
# `dbabrain.sql_tasks.cli` is an equivalent alias (uniform <app>.cli convention)
python -m dbabrain.sql_tasks.runner --config config.json
python -m dbabrain.sql_tasks.runner --config config.json --dry-run
python -m dbabrain.sql_tasks.runner --config config.json run-sql-id --sql-id 9 --force
python -m dbabrain.sql_tasks.runner --config config.json --dry-run run-sql-id --sql-id 9 --force
```

`--dry-run` is a **top-level** flag: it goes before `run-sql-id`, not after. Placed after the
subcommand it is an argparse usage error, not a silently ignored option.

### A forced run reaches every target of the task

`--force` selects targets by `sql_id` and engine only. A target whose `active` is `false` runs, as
does one outside its time window or inside its interval. A failure on one target does not stop the
others.

So `active: false` keeps the scheduler away and is **not** a guard against a forced run —
`/spbot_run_sql_task <id>` reaches every target the task is registered for. Remove the target from
the configuration if it must not be written to at all.

**`--server-id` runs one server's target alone** (2.2.0): `run-sql-id --sql-id 42 --force --server-id
ACME-198-51-100-236` touches .236 and not the task's other servers; the confirmation names only that
target. A server the task has no target on is refused with the servers it has - nothing runs.

### A forced run costs one typed `yes`

`--force` is *intent* — it says the caller means to skip the schedule. It is not *presence*, so
the forced path asks, through the same gate as `/spbot_kill_spid`
(`dbabrain.common.confirm`, operation `run-sql-task` at level 50 in
[`data/emergency_operations.json`](../data/emergency_operations.example.json)):

```text
========================================================================
  DANGEROUS OPERATION - this changes a live system
  Operation : run-sql-task
  Target    : sql_id 9 recalculate today
  Effect    : runs on 2 target(s): ACME-192-0-2-115, ACME-192-0-2-116
              the time window, the repeat interval and the active flag are skipped
========================================================================
  Type "yes" to proceed (anything else aborts):
```

Three ways to answer, and the gate records which one was used:

| | |
| --- | --- |
| at a terminal | leave `--confirm` out; the prompt is asked and read from the terminal |
| answered elsewhere | `--confirm yes` — how `/spbot_run_sql_task` passes the reply it collected |
| genuinely unattended | `--assume-yes`, an explicit waiver, recorded as *no human was prompted* |

What a forced run costs is this node's `data/emergency_operations.json` entry for `run-sql-task`.
The runner reads it (`dbabrain.lib.data_sources.request_fill`) and sends it to `common.cli authorize`
as the request's `rules`, since `common.cli` reads no configuration (rules R09, 0.24.0).

A **rehearsal is never asked** (`--dry-run`), and neither is the scheduled scan: a schedule was
authorized when the operator wrote it, and a daemon at 03:00 has nobody to ask. Nothing else
proceeds without an answer — a run whose confirmation is missing exits 1 having executed nothing.

**A forced run started in the background no longer hangs** (a known limitation in the
v0.17.0 notes). Backgrounded or piped, it used to select the task and then wait for ever on an
answer nobody could give: no `sql_runs` row, no output, discovered later as "the task never ran".
The cause is that **on Windows nothing distinguishes a human from a scheduler** — a fully detached
process reports an interactive stdin and opens `CON` successfully — so the prompt now has a
deadline (`confirm.ANSWER_DEADLINE_SECONDS`, 120s). Past it the run is refused, and the refusal
says nothing was reading the prompt and names `--confirm yes` and `--assume-yes`. For an
unattended run, say so with `--assume-yes` rather than relying on the timeout.

### From Telegram

`/spbot_run_sql_task <sql_id>` runs the same thing on the worker — `sql_id` is the number
`/spbot_list_sql_tasks` prints. It runs in the background (configured task timeouts reach
7200 s, too long for a foreground reply) and each target reports its own result as a separate
message, because the runner already queues those itself.

It always passes `--force`, which this CLI *requires* for a targeted run. That is the part to
be aware of: a forced run skips the time window, the repeat interval **and the active flag**, so
a task `/spbot_list_sql_tasks` hides as inactive still runs when its id is named. Deliberate —
an operator who disabled a schedule may still want one manual run — but it is why the command
ships at clearance 50, with `/spbot_kill_spid` rather than with the listings: a SQL task may be an
UPDATE against production. The number is a floor, not a fixture, and nothing in the runner depends
on the value — clearance answers *who may ask*. **How hard it is to ask is a separate question with
a separate answer**: the bot collects one `yes` and passes it as `--confirm`, so the confirmation
above is what an operator sees on a phone too. It is typed between the id and the task's own
values — `/spbot_run_sql_task 24 yes 2026-09-01` — or answered one prompt at a time by sending
`/spbot_run_sql_task 24` alone. `docs/07_telegram_app.md` says why that order is the only one that
works.

## Parameters

A task may declare parameters, and the script then reads them as ordinary T-SQL variables. On Oracle and PostgreSQL
the script says `:name` instead - see
[Parameters on Oracle and PostgreSQL](#parameters-on-oracle-and-postgresql-0240).

```json
{
  "sql_id": 12, "sql_code": "SQLSERVER-012", "db_type": "sqlserver",
  "script_type": "single", "script_path": "sqlserver/kill_report.sql",
  "parameters": [
    {"name": "spid", "type": "int", "required": true},
    {"name": "db",   "type": "nvarchar(128)", "default": "SALESDB"}
  ]
}
```

```sql
-- the script just uses them; nothing declares them itself
SELECT * FROM sys.dm_exec_sessions WHERE session_id = @spid;
```

**On an Oracle 8i target the substitution is textual, not bound.** Those targets run through
the legacy tool (`sql_access.method`, see below), which takes one statement and no bind list, and
their scripts are archived SQL*Plus files that refer to `&JOB_NO` — a marker that appears where a
bind variable is not legal anyway. So a parameter value is expanded the way SQL*Plus itself would
expand it, over the script's own `DEFINE` line. Because the value is pasted into the statement, it
is validated first: a value carrying a quote, a comment marker or a `;` is refused, and a
parameter name the task does not declare is refused rather than silently matching nothing (which
would run the archived script's own job number and look like it worked).

**A value may be given without its name.** `--param session_id=1068` and a bare `1068` mean the
same thing for a task whose first parameter is `session_id`: bare values fill the declared
parameters in order, skipping any already named, and are bound once the task is loaded
(`bind_parameter_values`). This is for the person answering `/spbot_run_sql_task` on a phone —
the prompt has just told them which parameter it wants, so demanding `NAME=VALUE` back is the
bot being obtuse about something it already said. More bare values than the task declares is an
error naming what it takes, never a silent drop.

Values come in on the run:

```bash
python -m dbabrain.sql_tasks.runner --config config.json run-sql-id --sql-id 12 --force     --param spid=505 --param db=SALESDB
python -m dbabrain.sql_tasks.runner --config config.json run-sql-id --sql-id 12 --force     --params "spid=505 db=SALESDB"
```

`/spbot_run_sql_task 12 spid=505 db=SALESDB` from Telegram. Two spellings because a shell repeats a
flag naturally while a Telegram command renders one template per argv entry and has a single slot
to fill; `--params` is split with shell quoting rules, so `"note=needs a look"` survives.

**The value is bound, never interpolated.** `lib.sql_text.build_parameter_prelude` emits
`DECLARE @spid int = ?;` and hands the value to the driver — the caller is a chat message, and
pasting it into the script is how that becomes arbitrary SQL. Only the **name** and the **type**
reach the SQL text, because neither can be bound, so both are validated first: the name against an
identifier pattern, the type against the `SQL_PARAMETER_TYPES` allow-list (`int`, `nvarchar(128)`,
`decimal(18,2)`, `date`, … — `sysname` and anything else is refused).

The declaration is repeated in front of **every batch**: a T-SQL variable does not survive a `GO`.

| Case | Result |
| --- | --- |
| value given | bound as typed |
| no value, `default` declared | the default is bound |
| no value, `required: true` | refused **before connecting** |
| no value, no default | `NULL` is bound — so `WHERE @db IS NULL OR name = @db` means "all" |

### Parameters on Oracle and PostgreSQL (0.24.0)

Neither engine reads a `DECLARE`, so the prelude above is SQL Server's alone. On a **direct**
Oracle or PostgreSQL connection the script names a parameter the way its own tools do, and the
runner reads the script to see which form it used:

```sql
-- PostgreSQL, or Oracle: a bind variable. The value is bound, never pasted.
SELECT * FROM jobs WHERE job_no = :job_no;
-- Oracle only: a SQL*Plus substitution, as an archived script writes it.
SELECT * FROM jobs WHERE job_no = '&JOB_NO';
```

- **`:name` is bound by name** - `run-sql`'s `named_params` ([13](13_common.md), `run-sql`). The
  value is data, so a quote in it is fine. The cases in the table above hold, with one difference:
  the value goes to the server as text and the server gives it the type of where it stands, so
  where nothing says (`:d IS NULL`, `SELECT :n + 1` on PostgreSQL) write a cast - `CAST(:d AS date)`,
  `:n::int`.
- **`&name` on Oracle is what it is on an 8i bridge target**: a SQL*Plus substitution, the value
  checked for quotes, comment markers and `;` first, and with no value the script's own `DEFINE`
  line stands. So a command registered for a bridge target and a direct one (`ORACLE-019` is
  written that way) means the same on both.
- A parameter a file of the task does not say is not sent to that file, and **`sql-command-add`
  refuses a parameter no script of the task says**: it would take a value and bind it to nothing.
  A name the command does not declare is refused at run time, as on SQL Server.

### A SQL task and a `common` command may answer the same question

A SQL task that traces open transactions for one application returns much the same rows as
`python -m dbabrain.common.cli trace-session`.

**Keep both.** They are not two implementations of one thing; they are the same question asked from
two layers, and the difference is *where estate-specific knowledge is allowed to live*:

| | `common.cli trace-session` | the SQL task |
| --- | --- | --- |
| Belongs to | every estate — a shared capability | **this** estate's SALESDB, named in `data/` |
| Knows about Dynamics AX | as little as possible | as much as the script wants |
| Runs where | any SQL Server; degrades if `USERINFO` is absent | SALESDB only — the `USERINFO` join will not compile elsewhere |
| Leaves behind | JSON on stdout | a row in `sql_runs`, a Telegram message, an xlsx |
| Changed by | a code change and a release | editing a `.sql` file and a JSON entry |

dbabrain does not only serve the ERP. A capability that hard-codes one ERP's tables into the shared
layer is the thing to avoid; a SQL task that does so in `assets/` and `data/` is exactly where that
belongs. So the general command stays general, and anything specific to SALESDB goes in the task.

## Useful Manual Queries

```sql
SELECT sql_run_id, created_at, run_key, sql_code, target_no, server_id, database_name, status, duration_ms, row_count, error_text
FROM sql_runs
ORDER BY created_at DESC, sql_run_id DESC
LIMIT 50;

SELECT run_key, max(created_at) AS latest_run
FROM sql_runs
GROUP BY run_key
ORDER BY latest_run DESC;
```

## Common Issues

- Task is not due: check the latest `sql_runs` row, target interval, and time window.
- Task is due and does not run: its server may be switched off in the inventory (`instance-active`). Nothing scheduled runs on such a server but a backup or
  restore entry that is active itself, and since 2.11 a SQL task neither; the scan's log says `sql_tasks.runner.scan.server_off` with the tasks, and `list-tasks` answers `server_active: false`. A run by
  hand (`run-sql-id`) still goes there.
- `run-sql-id --force` behaves differently: it bypasses the active flag, the time window and the
  interval for **every** target of that SQL ID — including targets switched off on purpose. See
  *A forced run reaches EVERY target of the task* above.
- SQL file fails midway: multi-file tasks stop at the first failure.
- Stored procedure alters fail in a folder task: check `file_order=[...]`; a DDL/table-change script with a later filename can run after dependent procedure files and break deployment.
- Telegram alert is missing: check `logging_on_run`, `alert_on_error`, and pending rows in `telegram_send_messages`.
- A run is `error` with `metadata_json` = `{"stale_running": true}`: nothing failed in the SQL — the
  run's *process* died and the row was reaped. See *Stale running rows*.
- A run is `done` at level `warning`, and Telegram says *SQL task done with a warning*: SQL Server
  sent a warning (SQLSTATE class `01`, e.g. 8153 *Null value is eliminated by an aggregate*) that
  the driver raised. The warning is in the message and in the
  file's `file_results[].warnings`; **nothing the script did after it could be read**, so an error
  after that point would not show either. A task **without** `autocommit` is rolled back and fails
  there instead, saying why - all-or-nothing cannot be checked past the warning. A task that manages
  its own transactions (an engine that commits as it goes) wants `autocommit: true`. See
  `docs/13_common.md` (`run-sql`).

### Reading the history back

`list-tasks` answers *what tasks exist*. The other question — *what ran, and how did it end* — is
`dbabrain db sql-run-history`, a JSON-object command like every other:

```bash
python -m dbabrain.db.cli sql-run-history '{"limit": 10}'
python -m dbabrain.db.cli sql-run-history '{"limit": 20, "sql_id": 28}'
```

It lives in `db.cli` rather than here for the reason `restore-drill-status` does: the question is
asked **by** operators and reports, not by the app that performs the work. `sql_tasks` runs tasks
and records them in `sql_runs`; `dbabrain.db.sql_run_history` reads that record, and the two never
import each other. `/spbot_list_sql_runs` is the same command from Telegram.

It answers the JSON envelope; `"format": "txt"` gives lines for a person (what the bot sends). 10 runs unless `limit` says
otherwise, 100 at most. A failed run carries the first line of its reason, so the answer does not require opening the store.

### A task another scan finished is not run again

`APP-SQL_TASKS` is `async`: while one scan is held by a slow task, the next scan takes the tasks
behind it. `ux_sql_runs_claim` stops the two from running one task at the same time, but the claim holds
only while a row is `running`: a task the second scan has finished is free again when the first gets to it.
Each scan therefore records when it read its due list,
and skips a task whose `run_key` has a run started since (`store.sql_run_started_since`, one
indexed probe per task). The skip is logged as `sql_tasks.runner.task.taken_by_another_scan` and
counted as skipped, like a refused claim ([03](03_app_command_daemon.md), *A claim covers the work in
flight*).

### Stale running rows

Each run's `metadata_json` says how it started (2.2): `trigger` `scheduled` (the scan) or `forced` (`run-sql-id --force`, `/spbot_run_sql_task`). An SLA graded from the task's runs counts the schedule only (`docs/09_sla_slo_compliance_app.md`, *A policy graded from SQL task runs*).

Every scan begins with `mark_stale_running_sql_runs`. A run row still `running` past its target's
`timeout` is closed as `error` with `metadata_json` = `{"stale_running": true}`, so the run_key is
free and the task can be scheduled again (a run of **another node** of the same store is never closed from here:
`close-run`, or `dbabrain db scheduler-node-gone`) — `due_sql_tasks` refuses to start a target whose latest
run is `running`, so without this one dead process would stop the task for good.

**A run of a task no longer configured is swept too - when this node left it (1.86).**
A task removed from `sql_commands.json` is never scanned, so a run it left `running` stayed open for
ever (three September runs on the 0.26 soak store, closed by hand). Such a row is judged like any
other, with the default timeout (`DEFAULT_SQL_TIMEOUT_SECONDS`), and its message says the task is
gone - but only a row this node started (its `claim_node`, or, on a row without one, its host
name): a shared store's other node may still run that task, with a timeout this one cannot know.

**A row's owner is read with its `host_name` column too (0.27.0)**, as the daemon's start-up reads
it ([03](03_app_command_daemon.md), *It closes only this node's rows*); the backup/restore sweep does
the same.

It reads **every** `running` row (`store.fetch_running_sql_runs`), not the newest one per
run_key: a run that died while a newer one of its task has started since would otherwise never be
closed, and never be told.

**A statement that runs out of time says so (0.26.0).** ODBC reports a login timeout and a query
timeout under one SQLSTATE, `HYT00`. A query timeout (and PostgreSQL's *canceling statement due to
statement timeout*, Oracle's `ORA-01013`) is said as *a statement ran past this target's timeout (Ns)*, the instance answered
(`lib/sql_task_target.classify_connect_failure`, `statement_timeout`).

**A run cannot outlive twice its timeout (0.26.0).** The target's `timeout` reaches the driver as a
query timeout, which is per call: it restarts on every batch and every `nextset()`, so a procedure
answering a stream of small results never trips it. So the runner starts each `run-sql` child with a wall-clock deadline of **twice the timeout plus the
connect timeout** (`run_deadline_seconds`), and ends it there with what it had started; the run fails with *ran past its
deadline of Ns and was stopped*, and says that what it started on another host may still be running there. Twice, not once, because the timeout bounds the statements and a
task of several batches may legitimately take longer in total. Killing the child closes its
connection; the next bullet still applies to what the server does with a statement in flight.

**A run past its timeout is over (0.26.0).** The deadline above stops a
run that nothing else is looking at. When the task is looked at again - the scheduled scan sweeps
every task at its start, and `run-sql-id` sweeps the task it is about to run - a run of it still
`running` past its target's `timeout` is closed: `status=error`, *error by timeout*, with the two
clock readings and what was done about its process.

- **The owner is stopped before the row is closed.** A row closed under a process still working
  frees the claim for a second copy on top of the first. So the scan that holds the overdue run, and the `run-sql`
  child under it, are stopped first (`process_liveness.stop_process_and_children`), and only a
  process that still carries the start time its claim recorded (`claim_started`): a pid alone is
  whoever holds the number now.
- **What the message says about the process:** *was stopped*; *had already ended*; *is on
  another host and cannot be stopped from here* (a host that names no node); or *was left running - the claim records no
  start time* (a run claimed by 0.25.0 or earlier).
- **`timeout` therefore bounds the whole run of a target** - every file of a `folder` task
  together - not each statement. A task whose runs legitimately take longer needs a larger
  `timeout`; `0` means none, and such a run is never closed on age.
- A target with `alert_on_error` is told, as for any failed run.

Two things this **cannot** do, and both have bitten:

- **It does not stop the SQL.** The runner executes a task inline in the scan process, so when the
  daemon kills that process at the `APP-SQL_TASKS` command timeout, the session on the database
  server is left executing. Closing the row says the *run* is over, not the work. A task that
  guards itself with an application lock will then report SKIPPED every cycle until that orphaned
  session is killed by hand.
- **It cannot see how long a task really takes.** Set the target's `timeout` above the longest real
  cycle, and keep it below the `timeout` on the `APP-SQL_TASKS` entry in `data/app_commands.json`
  (18000 s as shipped) — above that the daemon kills the scan first and the reaper only records the aftermath.

It reports what it closes: a target with `alert_on_error.enabled` gets a Telegram message naming the
run and warning that the SQL may still be executing.

The message carries **two** times, because a reap is reported on the next scan and can be hours
after the fact: the run's own `started at ...`, and a `time:` line for the moment the message was
written. Both are in the `timezone` of `config.json`, and both
always name their offset — a bare local time cannot be compared with `sql_runs.started_at`. The
same `time:` line is on every SQL task message, not only the error ones.

## Config Priority

The SQL task runner resolves its config file using this chain:

1. `--config <path>` CLI argument.
2. `DBABRAIN_SQL_TASKS_CONFIG` environment variable.
3. `config.sql_tasks.json` next to `config.json`, or in the current working directory.
4. `config.json` shared fallback.

App-specific config file: `config.sql_tasks.json`

## Standalone Mode vs Full-Suite Mode

**Full-suite mode** (default): the runner reads `config.json`, resolves `REPO_ROOT` paths for secrets and inventory, and queues Telegram alerts into the shared runtime store.

**Standalone mode**: copy `config.sql_tasks.json`, `data/sql_commands.json`, `data/sql_targets.json`, and relevant `assets/tasks/` files into the folder the runner is started from. Point the store at a local path - a standalone layout is the one where `sqlite_path` is still the natural setting, because it has no shared server. Credential and inventory files must be there too: a server or a login that is not found fails its task by name, without them (gracefully returning empty results).

Required config keys: `log_dir`, plus a resolvable runtime store (`store_config_file`, an inline `store` block, or `sqlite_path`).

## Optional Integrations

**Telegram alerts**: every SQL target states a `notify` object; one without it is refused. The runner reads
`logging_on_run` (a run's start and finish) and `alert_on_error` (a failure):

```json
"notify": {
  "logging_on_run":   { "enabled": true, "telegram_chat": "logging", "chat_id": "" },
  "alert_on_warning": { "enabled": true, "telegram_chat": "warning", "chat_id": "" },
  "alert_on_error":   { "enabled": true, "telegram_chat": "error",   "chat_id": "" }
}
```

- `enabled` — whether to notify at all.
- `telegram_chat` — the notify level whose group receives the message (`logging`/`warning`/`critical`/`error`/`test`/`private`); resolved against the level map in `data/telegram_groups.json` (`level_chat_map`).
- `chat_id` — an explicit chat_id override; when non-empty it wins over `telegram_chat`, routing that target to a specific chat.

`alert_on_error` fires on **both** ways a run can fail: the exception path inside `run_one_sql_task`,
and `mark_stale_running_sql_runs`, which closes out a run whose process died before it could report
anything (see *Stale running rows* below). The second one used to write the error row and log it and
nothing else, so a killed run was silent in Telegram no matter what the target asked for.

The legacy boolean form (`logging_on_run: true`) is still accepted and behaves as `{enabled: true, telegram_chat: "logging"}` (and `alert_on_error: true` → `error`). When the resolved chat_id is empty (unmapped level and no override), no row is written. If the Telegram app is not running, the queued row remains pending until it is processed. The runner does not import or call the Telegram app directly.

Use `python -m dbabrain.telegram.cli groups` to print the whole level -> chat_id map, or `python -m dbabrain.telegram.cli route <level>` for one level's `{enabled, alert, chat_id}`. Routing is the Telegram app's, so it answers; `common` reads no Telegram settings.

## Running Outside the Repository

- Credentials come from `data/encrypted_secret_text.json` (decrypted with the `--key_base64`/`--key` passphrase or `DBABRAIN_SECRET_KEY`) and targets from `data/db_instances.json`, both resolved through `dbabrain/lib/data_sources/`. Provide the `data/` directory and supply the key: without it the scan stops, and a server or login that is not found fails its task by name.
- SQL file paths in `sql_commands.json` are resolved under the tool root, then its `assets/tasks/`, then the data folder. Use absolute paths when the SQL files live elsewhere.

## Adding a SQL task at runtime (add-sql admin)

`python -m dbabrain.common.cli add-sql` registers a new single-script SQL task **and enables it**
without a redeploy. The engine is `dbabrain/common/config_admin.py`; this app does not import it,
it is one of the command's two callers (the other is the `/spbot_add_sql` conversation).

It performs three atomic writes, in dependency order:

1. writes the `.sql` text to `assets/tasks/<db_type>/<server_id>/<NNN>_<name>.sql`
   (folder keyed by the unique `server_id`), resolved by `runner.resolve_sql_file`;
2. appends a `sql_commands.json` entry (`script_type='single'`, `active`);
3. appends a `sql_targets.json` entry (server / instance / credential + time window, `active`,
   plus the `output` block described below).

Each write is a temp-file + `os.replace`, so a crash never leaves half-written config, and the
`.sql` file is written first so an enabled command never points at a missing script. `sql_id`
auto-increments from the current max; `sql_code` is derived as `<DBTYPE>-<NNN>-<NAME>`.

CLI — a JSON object, like every other `common` command:

```bash
python -m dbabrain.common.cli add-sql '{"db_type": "sqlserver",
  "server_id": "ACME-192-0-2-250", "instance_name": "APPDB",
  "credential_name": "<the login in users.json the task connects with>",
  "display_name": "Nightly cleanup", "from_hour": 20, "to_hour": 23,
  "repeat_interval": 3600, "timeout": 600, "sql_file": "./cleanup.sql"}'
```

**`credential_name` is required**: no task connects with the instance's default login by itself, and a request that names
none is refused before anything is written.

The flag form (`add-sql --db-type ... --sql-file ...`) is still accepted so pasted runbook lines
keep working; every flag is the same key without the dashes - each of its spellings, so
`display_name` and the older `sql_name` both name the task. Until 0.25.0 only a flag's argparse
dest was a key, and `display_name` (dest `sql_name`) was refused: this example, and every
registration from the Telegram bot, failed. `"inactive": true` registers without
enabling, `"manual_only": true` is a shortcut for `"repeat_interval": -1`, and
`"output": "none|plain|xlsx|csv|txt|xml|json"` sets the delivery format.

A task reports at the levels its request names - `logging_chat` for its runs, `error_chat` for its failures (or a `notify`
block), `output_chat` for the result - and **at no other**: a stream switched on with no chat named is written blank, is not
sent, and the answer says so under `warnings`. Give a level once a group carries it: `dbabrain telegram group-add --group-id
<id> --level sql`, then `"logging_chat": "sql", "error_chat": "sql"`. `sql-target-add` does the same.

**Both forms answer in the standard response envelope** (`success` / `operation` / `message` /
`error` / `error_kind` / `data` / `metrics`), and invalid input — unknown `db_type`, empty name, bad time window,
unknown output, a misspelled request key — comes back as `success: false` with the reason in
`error`, before any file is touched.

### `sql-command-add` / `sql-target-add` — the shapes `add-sql` cannot say

`add-sql` writes a file, a command and one target in one call. Three shapes need the two-call form
instead:

| Shape | Why |
| --- | --- |
| `input_type: "python"` | `add-sql` writes no `input` block |
| `script_type: array` / `folder` | it writes `single` only |
| A **second** target | it writes one, under a new `sql_id` |

```bash
python -m dbabrain.common.cli sql-command-add "@<request>.json"   # WHAT runs
python -m dbabrain.common.cli sql-target-add  "@<request>.json"   # WHERE it runs, one call per server
```

Full reference in [`13_common.md`](./13_common.md). The command half takes `script_path` (a file
that exists) or `sql_text`, in which case the file is written for you. Both validate before writing:
a missing script, an `input.parameter` no `parameters` entry declares, a `{name}` in `input.args`
that is neither a declared parameter nor `{target_server_id}` / `{target_database}`, a `target_no`
already taken, and a target whose `sql_id` has no command are all refused.

**Both read their fields from the reference (0.22.0).** `sql_command` and `sql_target` are described
field by field in `data/shared_config_objects.json` (`describe-object '{"object": "sql_target"}'`).
A request key that is neither one of those fields nor an option of the command (`sql_text`,
`replace`, `manual_only`, the flat notify/output spellings) is **refused by name** - until 0.22.0 it
was dropped and the answer was `ok`, so `"databse_name"` registered a target on the default
database. The record is checked against its entry before it is written, and a field the reference
describes is written rather than accepted and dropped: `progress_per_file`, a target's own
`sql_access`, and a `notify` block given as a block, which used to be replaced by the flat defaults.

`add-sql` remains the shortest route to a one-server task, and `/spbot_add_sql` uses it.

### The three clocks

A task's `time_window.repeat_interval` is read when the SQL task app runs, and the app runs when
the daemon starts it. So three intervals stand between a schedule and a run, and only the innermost
one is the schedule:

| | Value | Decides |
| --- | :-: | --- |
| Daemon scan (`--delay-seconds`) | 1 s | how often any app command is considered |
| `APP-SQL_TASKS.repeat_interval` | 1 s | how often this app is started |
| `sql_targets[].time_window.repeat_interval` | per target | **when the task runs** |

The outer two are 1 second so that neither of them is ever the answer to "why did it run then":
a scan reads one JSON file and compares timestamps, and the app exits immediately when nothing is
due. An outer interval longer than a task's own rounds that task up to it.

**The innermost one is counted from `sql_runs.started_at`.** A target with `repeat_interval: 300`
whose task takes 240 seconds runs again about 60 seconds after it finishes, not 300. The anchor is
the shared `dbabrain.lib.time_window.run_anchor`; see [`configuration.md` §5](./configuration.md).

### `list-tasks` — what tasks exist, as JSON

```bash
python -m dbabrain.sql_tasks.cli list-tasks              # every runnable task
python -m dbabrain.sql_tasks.cli list-tasks --sql-id 19  # one, even if inactive
python -m dbabrain.sql_tasks.cli list-tasks --all        # include inactive
```

Prints one JSON object: `sql_tasks[]` with each task's `parameters` / `parameter_names` /
`required_parameter_names`, its `targets` (server, schema, output format, time window,
`sql_access_method`), plus `command_count`, `target_count` and `hidden_count`.

It needs no runtime store and no secret key, so a caller can list tasks while the database is down. The listing is built by the
same loaders the runner executes with (`lib.sql_task_catalog`), which the Telegram bot reads too, so it cannot drift from what
running the task would do.

### `close-run` — release one run left `running` by hand

```bash
python -m dbabrain.sql_tasks.cli close-run --sql-run-id 92697 --reason "killed by the worker upgrade" --confirm yes
```

For the row the sweep does not close - another node's, or another host's inside its timeout plus an hour - when
you know its process is gone. The call the sweep makes, with its guard: the row becomes
`error` with `metadata_json` `{"stale_running": true, "closed_by": "operator", "close_reason": ...}`
**only if it is still `running`**, so a run that ended meanwhile keeps its own ending. A row that is
not running is refused. `--confirm yes` is required and never prompted for: closing a row whose
process is in fact alive lets the next scan start a second copy on top of it. Prints one JSON object
(`closed`, `sql_code`, `target_no`, the claim's pid and host, the reason written); exit code 1 when
nothing was closed. Until 0.26.0 this was a script calling `update_sql_run`.

### `run-sql-adhoc` — SQL that is not a task, against one `server_id` (0.30.0)

```bash
python -m dbabrain.sql_tasks.cli run-sql-adhoc "@q.json"
# q.json: {"server_id": "<server_id>", "database": "master", "sql_file": "q.sql"}
python -m dbabrain.sql_tasks.cli --dry-run run-sql-adhoc "@q.json"   # the request run-sql would get
```

For reading a server by hand - its DMVs during an incident, say. `common.cli run-sql` takes a
`connection` with the password in it and reads no secret store (rules R09), so reading one server
used to take a scratch wrapper that decrypted the password; that is a missing command, and it cannot
be `common`'s. This app finishes the request from this node's `data/` - the instance in
`db_instances.json`, its `default_credential_name` or the `credential_name` the request names, the
password from the secret store - and calls `run-sql` over `dbabrain.transport`, the password on
stdin. Global options (`--key`, `--key-base64`, `--data-dir`, `--dry-run`) go before the command.

| Field | |
| --- | --- |
| `server_id` | required |
| `database` | where it runs; omitted, `run-sql`'s own choice (`master` on SQL Server) |
| `credential_name` | the login; omitted, the instance's `default_credential_name` |
| `login` | `database` (the default: the stored login, through a driver from this node) or `os` - on the database's own host, in over its `cmd_access`, signed in as its operating-system user: Windows authentication on SQL Server (WinRM), `/ AS SYSDBA` on Oracle, peer on PostgreSQL (2.1, G-19; `run-sql`'s `sql_access` `host`, [13](./13_common.md)). The host and its login are the inventory's; the inventory's facts of that host (a container, a client path, a SID) are kept. No `credential_name` with it |
| `run_as` | with `login` `os`: the OS user to become there (`oracle`, `postgres`) |
| `sql_text` / `sql_file` | exactly one. `sql_file` is read **here** (a leading `@` is allowed), so the request `run-sql` receives is the whole of what runs; `"sql_file": "-"` reads the SQL from stdin as it is (`... '{"server_id": ..., "sql_file": "-"}' < q.sql`) - no JSON escaping, and no Git Bash `/tmp` path that Windows Python cannot open |
| `commit` / `autocommit` | `true` keeps what the SQL changed. **Omitted, everything is rolled back** - `run-sql`'s contract, and what it does not undo is in `dbabrain/common/sql_run.py` |
| `confirm`, `assume_yes`, `reason` | the answer to the write's question, when nobody is at a terminal |
| `confirm_target` | the second answer - the target's `server_id` typed back - where the node's ladder prices the write at two (0.41.0; refused as unknown before, so such a write could never be answered off a terminal) |
| `format`, `output_path`, `max_rows`, `capture`, `timeout_seconds`, `connect_timeout_seconds`, `max_result_sets` | passed to `run-sql` as they are |
| `verbose` | `true` keeps all of `run-sql`'s answer - the login, the driver it chose, the engine's profile |
| `check` | `true` compiles the SQL under `SET NOEXEC ON` and runs none of it (SQL Server). Not with `commit` / `autocommit` |
| `expect` | `{"server_name": "SALES-DB\\SALES", "database": "SALES_Prod"}`, either key or both: `@@SERVERNAME` and `DB_NAME()` are read first through the same login, rolled back, and a mismatch (case ignored) answers `refused` before anything runs or is asked (SQL Server) |

Any other field is refused: a misspelt `comit` read as "not asked" would roll back what the operator
meant to keep, and still say success.

**The answer** (2.0.0, the Claude bench): a `format` the request asked for is printed as it came. The JSON
envelope carries the rows once (not again under `result_sets` for a single set), the counts and whether it
committed - not how the connection was opened, unless `verbose` - indented to a terminal and on one line to a
program or an agent, which re-reads it on every turn after. `dbabrain --help` shows this command first.

**A write costs one typed `yes`.** `commit` or `autocommit` asks `common.cli authorize` for the
operation `run-sql-adhoc` - level 50 in `emergency_operations.json`, the ladder `run-sql-task` is
priced on - at the terminal, or answered by `"confirm": "yes"` / waived by `"assume_yes": true`
(`"confirm": true` is intent only: the terminal still asks). A node whose own ladder does not list
`run-sql-adhoc` prices it strictest (two answers: `"confirm": "yes"` and `"confirm_target": "<server_id>"`). A refused write answers `success: false`,
`error_kind: refused`, exit 1, and nothing ran. A read asks nothing.

The answer is `run-sql`'s own, passed through: its JSON envelope on stdout (exit 0 on success), or
the rendering `format` asked for. Nothing is written to the runtime store, which it does not open -
an operator reading a server must not be blocked by the store being down; the start and the end are
lines in the app's log file. `--dry-run` resolves the login and prints the request with the password
masked, runs nothing and asks nothing.

**check, expect, archive**. Runs against production went through runner scripts with their own login
for three things this command lacked. `check` wraps the SQL as `SET NOEXEC ON; GO <sql> GO SET NOEXEC OFF;`:
every batch is parsed and its names bound, nothing executes, and a `CREATE PROCEDURE` that opens the script is
still first in its batch. `expect` exists because two instances here hold a database called `SALES_Prod`: the
database's name alone does not prove where the SQL lands. With `sql_adhoc_archive_dir` in `config.json`
(relative to it; unset keeps nothing) each run that reached a server - a check, a read, a write, an `expect`
refusal - leaves one file `<UTC>_<server_id>_<check|rollback|commit|autocommit>.json`: the request's own
fields, the SQL as given and as sent, what `expect` read, the answer and the exit code; never the login.

### Oracle 8i targets (`sql_access`)

A target whose db_instance declares `sql_access.method` = `api`/`subprocess` does not get a
database connection: its SQL goes through the legacy Oracle tool
(see [`docs/13_common.md`](./13_common.md) → `oracle_bridge`), because no driver dbabrain can
install speaks to 8.1.7. The runner reads the block from
`db_instances.json` **by server_id** — the transport belongs to the server, so one entry covers
every task on it — and a `sql_targets` entry may override it.

Two things change shape on that transport, and nothing else does:

- the target's **`database_name` means schema** (Oracle connects to a service), issued as
  `ALTER SESSION SET CURRENT_SCHEMA` — which is what lets a task's DBA login run an
  application's unqualified script instead of failing with ORA-00942;
- **parameters are substituted textually**, as described under [Parameters](#parameters).

The pattern it was built for: an archived SQL*Plus script an operator
already had, one `job_no` parameter, schema `LTR`, xlsx out.

### Schedule: manual runs (`repeat_interval: -1`)

A target whose `time_window.repeat_interval` is **`-1`** is never picked up by the scheduler. It
runs only when someone forces it — `run-sql-id --force`, i.e. `/spbot_run_sql_task`.

`-1` (`MANUAL_ONLY` in `dbabrain/lib/time_window.py`) is a shared scheduling value like
`0` (`RUN_ONCE`), so it lives in the target's own `time_window` rather than in a separate
`manual_only` key. One place says when a task runs, and a `manual_only: true` sitting next to a
`repeat_interval: 3600` can never disagree with itself.

Two values it is deliberately **not**:

- **`repeat_interval: 0`** is *run-once*, and run-once still runs: `job_due` returns `True` while
  the entry has never run. `0` therefore cannot express "only when a human asks".
- **`active: false`** stops the scheduler too, but `/spbot_list_sql_tasks` hides inactive entries
  as "not in use" — wrong for a task the operator runs by hand every week. A manual target stays
  `active` and is listed as `manual (run with /spbot_run_sql_task)`.

Nothing the scheduler does starts a manual target: no first run, no retry-on-failure, no
stale-running recovery. (A stale `running` row left behind by a forced run is still cleaned up —
that is `mark_stale_running_sql_runs`, which does not consult the schedule, and alerts on what it
closes — see *Stale running rows*.) The entry keeps its
day/hour bounds in the JSON and `timeout` still applies to a forced run, but the bounds are never
consulted, so the listing does not print them.

Only `-1` is accepted; any other negative `repeat_interval` is still rejected, so a typo like
`-300` fails loudly instead of silently turning a five-minute task into one that never runs.

### Result delivery: the `output` block

What a finished run does with its rows is a property of the **target**:

```json
"output": { "format": "xlsx", "telegram_chat": "sql", "chat_id": "" }
```

| `format` | What the run delivers |
| --- | --- |
| `xlsx` `csv` `txt` `xml` `json` | The result sets are written to `runtime/output/sql_tasks/sql_<NNN>_<task>_<stamp>.<format>` and queued as **one Telegram document** message. The inline table is suppressed — it would only repeat the attachment. `txt`, `csv` and `json` hold every shape the script returned; `xlsx` and `xml` hold one table, and the run notes any set left out. |
| `none` | The task runs and reports success/failure only. What a maintenance `UPDATE` wants. |
| `plain` | The rows are rendered as a markdown table inside the run message. **The first 100 rows of each result set are shown**, and a table that is not all of them says so: *100 of 250 row(s) shown; a file output (csv, txt, xlsx) of this target carries up to 50000* — *of more than 1000* when the run itself stopped fetching. A body past Telegram's 4096-char limit is split across messages by `dbabrain.lib.telegram_text.split_telegram_message` rather than clipped. Clipped to 8 columns × 24 characters per cell, so a row stays on one phone-width line. |

**Result sets with the same columns are one table.** A task that runs its SQL once per batch
returns one small set per batch — 69 one-row sets for one run of a ten-day load. Consecutive sets
with identical columns are merged (`lib.task_output.merge_result_sets`) before they are rendered or
written, so `plain` shows one table and a file holds every batch. Before 0.20.0 a file held only the
first set, and `plain` printed one table per batch.

**One progress message per file, not per batch.** With `logging_on_run` on, a task of several
files reports each one as it finishes (`[2/6] done`). The steps of a Python-fed task are batches,
not files, and reporting each sent one message per 2,000 rows — 70 for one run of a ten-day load.
Batched tasks no longer report per batch; `"progress_per_file": true` on the command turns it back
on, and `false` turns it off for any task.

**For a long result, use a file.** `plain` costs ~one message per 30 rows plus a header per table;
`txt` costs two messages per run — the run log and the document — whatever the row count.

`output` is one of the shared config objects (`data/shared_config_objects.json`), parsed by
`lib.task_output.parse_output`: the runner, `sql-target-add` and `check-objects` hold it to the
same rule.

### `output.max_rows` — how many rows a plain target fetches

It is how many rows of each result set the run fetches, and so how many it can count: the chat is shown the first 100 of
them (`STORED_RESULT_MAX_ROWS`) and told how many there were. A number under 100 shows fewer; one over 100 makes the count
truer, not the table longer. Until 2.9 this page said that every fetched row is shown, and the table said *100 row(s)*
whatever there were.

```json
"output": {"format": "plain", "telegram_chat": "sql", "max_rows": 250}
```

- Absent → `DEFAULT_INLINE_MAX_ROWS` (**1000**).
- Range `1..MAX_INLINE_MAX_ROWS` (**5000**); anything else is **refused when the target loads**,
  not clamped — a 20000 quietly reduced to 5000 looks like it worked until somebody counts rows.
- File formats ignore it entirely and fetch `XLSX_MAX_ROWS` (50 000).

**The ceiling is Telegram, not memory.** Rows leave as ~3900-character messages, so roughly 30 rows
per message, and Telegram rate-limits a group to about 20 messages a minute. A genuinely uncapped
result would not simply be long — it would 429 partway through and arrive in pieces. Past a hundred
rows, `output.format: "xlsx"` is the right answer, not a bigger `max_rows`.

`STORED_RESULT_MAX_ROWS` (100) bounds what goes into `sql_runs.result_json` too, whatever `max_rows` says. Rows alone do
not bound a row's size - one row can hold a 30 MB cell - so the node also states a number of bytes, below.

**`output` and `notify` are required on every target, and a missing one is refused by name.**

An absent `output` used to mean `plain`, so that targets written before the field existed kept
pasting their rows into the run message. The reasoning was sound and the conclusion was half
right: `none` must never be inferred from silence — but neither must anything else. Thirteen of
this estate's seventeen targets said nothing, which meant reading `sql_targets.json` could not
answer *"what does `/spbot_run_sql_task 22` send back?"*; the answer lived in a default inside
the loader. Those thirteen now say `plain` in the file, which is exactly what they were already
doing, so nothing changed except that it is now written down.

A block that is *present* and leaves `format` empty still means `none`. That inference survives
because the operator wrote the block: the silence inside it is theirs, not the file's.

`add-sql` has always asked for `output` and marked it required, so a task registered through the
documented path is unaffected. `tests/sql_tasks/test_sql_target_output_is_declared.py` holds both halves —
the shipped configuration declares one everywhere, and the loader refuses an entry that does not.

**The rows go to whoever asked**, in whatever form the target produces. A file always did;
an inline table did not, so `/spbot_run_sql_task` in one chat answered "finished" there and
printed the actual rows in the task's configured group — which the person who ran it may not
even be in. Now a run with `--output-chat-id` queues its table to that chat as its own message
and the run log keeps only its status lines, exactly as an export has always behaved. A
scheduled run has no requester, so its rows stay on the log line as before.

**Where the export is delivered**, most specific first:

1. `--output-chat-id` on the run — `/spbot_run_sql_task` passes the chat that asked, so a file
   someone requested by hand comes back to them. Without this the first export went to the
   `Ops - Logging` group while the operator who ran the command saw only "finished" and no file.
2. the target's `output.chat_id`, then its `output.telegram_chat` notify level;
3. failing both, the target's `logging_on_run` chat — a target that sets a format but no chat
   still delivers rather than dropping the file silently.

The document is queued as **its own message**, not attached to the run log: the log is an audit
line that belongs in the notify chat, the file is a deliverable that belongs where it was asked
for — and a target with `logging_on_run` disabled must still receive the export it configured.

**Row cap.** A task normally fetches `output.max_rows` rows per result set (`DEFAULT_INLINE_MAX_ROWS`,
1000, when unset). A target that exports a
**file** (any of `xlsx` / `csv` / `txt` / `xml` / `json`) raises it to `XLSX_MAX_ROWS` (50 000, the same ceiling `/spbot_sql_to_xlsx` uses) — otherwise the
workbook holds the first rows of a larger answer and nothing says so, because the file
looks complete. What lands in the store is trimmed back to `STORED_RESULT_MAX_ROWS` (100) rows plus a `rows_omitted` count;
`row_count` stays the real total.

### What a run's row keeps of its result: `stored_result.max_bytes` (2.9)

```json
{ "stored_result": { "max_bytes": 131072 }, "sql_targets": [ ... ] }
```

A row of `sql_runs` is carried in every backup of the store, for as long as the table keeps it. Until 2.9 it held the
result twice: every row the run had fetched in `metadata_json`, with no bound, and the first 100 of each set in
`result_json`, with none in bytes. One task that returns a whole export in one cell left 60 MB in one row.

| Column | Holds |
| --- | --- |
| `metadata_json` | what ran: each file's name, status, time, `row_count` and warnings, the program's input, the claim, and `connected_to` - the `host` and `port` of the inventory at that moment (its whole record, and the login's, until 2.9; the login's name is the row's `credential_name`). Under `result`, what the result was: `bytes`, `rows`, `truncated` (the server had more), `max_bytes`, `left_out`, `kept_bytes`, `kept_rows`, and `file` - `path`, `format`, `bytes`, `rows` of the file it was written to, `null` for a target that writes none. Never a row of the result |
| `result_json` | the result: the first 100 rows of each set, while their JSON is `max_bytes` or less, in UTF-8. Over it, `{"files": [], "left_out": {"bytes", "rows", "max_bytes", "file"}, "row_count"}` - left out whole, never cut to fit |

- **The number is the node's, and has no default.** A scan and a forced run, a rehearsal too, refuse to start without it
  and name it; nothing else that reads the file asks for it - the bot's list, the SLA, `list-tasks`, a deploy's check.
  `upgrade-config` (step `stored-result`) writes 131072, the shipped number: a result had no limit, so there is none a
  node ran on. 0 keeps no result.
- **One number for the file, not one a target.** What it bounds is the store, not a task, and no task needs its result kept
  whole: a task whose result is wanted writes a file (`output`).
- **The chat and the output file do not depend on it.** Neither is made from what the row kept.
- **A run that failed** keeps what the files before the failure returned, in `result_json` and under the same number.
- **`file` says where the file was written**, on the node of the row's `host_name`. Nothing holds it there for the row's sake:
  `runtime/output` is swept after `output_retention_days`, and is memory on a sealed node, so a restart empties it.
- **A program that reads the stored result** - a bot command with a `result_file`, which takes one cell of the newest run - is
  refused when it was left out, with its size, the number and the file (`store.fetch_latest_sql_run_for_sql_id`). Raise the
  number, or have the task write a `json` file.
- **An earlier version reads a file with the block** and does not use it, so the configuration may reach a node before the
  code; that way no scan is ever refused.

Rows written before 2.9 stay as they were written. How long a run stays in `sql_runs` is the store's setting,
`sql_runs_archive_after_seconds`: past it the run moves to `sql_runs_history`, whole; a node that states no age moves none ([01](./01_runtime_store.md), *Cleanup / Retention Queries*).

A script that returns no result set produces no workbook (a one-empty-sheet file tells the
operator nothing); the run still reports its own success. A failure to *write* the workbook never
fails the task — the SQL already ran and committed, so the run is recorded as done with an
`output_note` in its metadata.

The workbook writer is `dbabrain/lib/xlsx_export.py`, shared with `/spbot_sql_to_xlsx`, so a
task-produced file and an ad-hoc one are the same artifact. The other file formats go through
`dbabrain/lib/result_format.py`, the same renderer `run-sql`'s `"format"` uses — so a scheduled
export and an ad-hoc one cannot drift into two different-looking files. In `csv` a SQL NULL is an
empty **unquoted** field and `""` is the empty string (PostgreSQL's `COPY ... WITH CSV`
convention); in `txt` and `xml` it is spelled out. Which set of formats writes a file is
`lib.task_output.FILE_OUTPUT_FORMATS` — three separate decisions read it (row cap, write the
document, suppress the inline table) and each was spelled `== "xlsx"` before the others existed.

### Telegram: `/spbot_add_sql` (admin, multi-step)

The same engine is exposed as the Telegram command `spbot_add_sql` (`command_type=100`, private
chat only). The bot walks the operator through five prompts — **server_id → display_name → schedule
→ output → SQL body** — via the standard conversation-state machinery.

**`db_type`, instance and target database are not asked for.** `db_instances.json` already
records all three against the server, so `lib.data_sources.resolve_sql_target_fields` fills in `db_type`,
`service_name`, `instance_name` and `credential_name` from the `server_id` alone. Asking made the
conversation four messages longer *and* gave the operator three more chances to enter something
that does not resolve — which is exactly how `SQLSERVER-017` was created with a null instance and
a task that could never find its database. The one case `server_id` genuinely cannot answer is a
server running two instances; that is rejected with a message naming them, rather than guessed,
because picking one would run the SQL against a database nobody named.

The **schedule** step accepts `manual` (written as `repeat_interval: -1`), `default`, or
`from_hour to_hour repeat_interval timeout`. The **output** step accepts `xlsx` / `csv` / `txt` / `xml` / `json` / `plain` / `none`.

The final SQL-body step accepts the SQL **inline** (paste as one message) **or as a
`.sql` file attachment** (the `sql_text` parameter is flagged `accept_file`; the worker downloads
the document via `getFile`, decoding UTF-8/BOM). It then runs
**`python -m dbabrain.common.cli add-sql`** with the collected values as one JSON object and replies
with the assigned `sql_id`, `sql_code`, and written path. The write engine lives in `common` (not
in the `sql_tasks` app) precisely so both this Telegram action and an operator at a shell reach it
**without one app importing another**: the bot runs the same CLI the operator does (see
`docs/13_common.md`).
`config_admin` is a pure atomic-write helper (no DB, no execution path). Every *other* cross-app
interaction (the bot running reports/backup-restore/sre) still goes through that app's CLI as a
subprocess (see `docs/07_telegram_app.md`). The new `.sql` file lands under the worker's now
read-write `assets/` mount; sync it back to the master with `control worker-pull-data-config
--writeback-config --include-sql` (see `docs/11_control_app.md`).

> Runtime writes happen on the worker's `data/` and `assets/` mounts. The master stays authoritative
> for secrets; pull config back explicitly rather than pushing from the worker.


## Which engines a task can run on

`sqlserver`, `oracle` and `postgresql`, named once in `dbabrain/lib/sql_access.py` as
`SQL_TASK_DB_TYPES` and read by both the runner's dispatch and the two registration commands.

It is deliberately narrower than `KNOWN_DB_TYPES`, which is the config vocabulary for the whole
estate: a MySQL instance is legitimate there, and metrics collect from it, but no task runs on one.

`sql-command-add` and `add-sql` both refuse an engine outside the set at registration, so a task no
runner takes is never found out when it first comes due.

### PostgreSQL tasks (0.23.0)

- **A script runs a statement at a time.** The driver returns one result set per execute, so `run-sql`
  splits a PostgreSQL script on `;`
  (`lib.sql_text.split_postgresql_statements`). A `;` inside a string, a quoted name, a comment or a
  `$$` / `$tag$` body (a function, a `DO` block) is not a split. Each set is stored the way a SQL Server task's are.
- **A parameter is `:name` in the script**, bound by name (0.24.0,
  [Parameters on Oracle and PostgreSQL](#parameters-on-oracle-and-postgresql-0240)).
- **The whole task is one transaction**, as on the other engines: committed at the end, or run with
  `autocommit: true` for a task that manages its own (`VACUUM`, `CREATE INDEX CONCURRENTLY`).
- **`timeout` is the server's `statement_timeout`**, set per session by `db_connect`, so a
  `pg_sleep(600)` task needs a `timeout` above 600. The client socket waits that long plus a
  minute. Before 0.23.0 it waited only the connect timeout (30 s), so every PostgreSQL task
  longer than that failed with *could not reach* ([13](13_common.md), `run-sql`).

### Oracle task scripts

An Oracle batch is **one** statement or one PL/SQL block. Separate them with `GO` lines:

```sql
BEGIN DBMS_SESSION.SLEEP(60); END;
GO
INSERT INTO sqltask_drill(task) VALUES ('ORA_1M');
GO
SELECT COUNT(*) AS n FROM sqltask_drill;
```

A statement's trailing `;` is dropped before it is sent (Oracle refuses it). A block keeps the one
after its `END` (PL/SQL requires it). Until 0.23.0 every batch lost it, so a task with a block failed
with PLS-00103 on every run ([13](13_common.md), `run-sql`). A task that sleeps or calls a
procedure needs a block, so this was every such task.

## The credential a target runs as (0.23.0)

**A target runs with the login it names, and only that one.** Until then a target that named
no `credential_name` ran with its instance's `default_credential_name` - a login nobody had chosen for the task,
which changed under it when the instance's default did, and which the operator had ruled out (*no fallback in
dbabrain*). Now `credential_name` is required on `sql_target` and on `sql-target-add`; a target without one fails
its run by name (*names no credential_name*), and `check-credentials` names it before a deploy. `upgrade-config`'s
`stated-sql-target-login` step writes, on each target that names none, the login it ran with until then; a target
whose instance names no default, or whose server runs several instances it does not choose between, is a
conflict, named, and the file is not written. The bot's `spbot_add_sql` still fills the login from the server's
record - into the target, where it is read and can be changed - not at run time.

`credential_name` is looked up in `users.json` by `server_id` and `db_type`, then by `instance_name`
(SID on Oracle). **On SQL Server `service_name` does not narrow the lookup** - it is a label there,
the same rule the target's own lookup follows. It used to: three targets saying `SALES-PROD` against the
server's `SALES-DEV` group failed *Credential not found* with the credential in the file. On Oracle,
which connects by service, it still narrows. When the named credential exists in a group the target
did not match, the failure says which group and why (*It is configured on <server>, in the group for
service_name 'X', the target says 'Y'*), and the SQL task reports that reason, not only the name.

