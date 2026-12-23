# Telegram Bot Commands

Paste into BotFather `/setcommands` to register the bot menu.

```
spbot_status - Get bot status
spbot_self_status - What this installation is: product, version, host, ip, cpu, memory, disk, and the apps it schedules
spbot_list_all_command - List every command you can run here, built from the bot's own config
spbot_list_my_commands - List your own 10 most recent commands, each as one line you can run again
spbot_list_server_id - List the database targets (server_id, db_type, ip:port) you can query
spbot_list_metrics - List all metric definitions with their repeat intervals
spbot_list_backup_id - List backup IDs with engine, level and schedule
spbot_list_restore_id - List restore IDs with source and target IP
spbot_list_sql_tasks - List all configured SQL tasks with their targets and time windows
spbot_list_sql_runs - List the 10 most recent SQL task runs and how each one ended
spbot_master_cli - Cheat sheet of the master-side CLI commands (deploy, pull config, create DB)
spbot_report_inventory - Rebuild the database inventory & health report (HTML)
spbot_report_hourly_metrics - Force hourly metrics report by target IP
spbot_report_metric_history - Report one stored metric for one server over recent hours
spbot_sql_to_xlsx - Run a read-only SELECT on a server and get the result as an xlsx file
spbot_sql_export - Run a read-only SELECT and get the result as xlsx, csv, txt or xml
spbot_xlsx_to_table - Attach an xlsx or a delimited text file and load it into a new table on a server
spbot_add_sql - Add SQL task
spbot_run_sql_task - Run one SQL task now by sql_id, ignoring its schedule (optional NAME=VALUE parameters)
spbot_metric_toggle - Enable/disable metrics for one server (all, one collector class, or one metric)
spbot_backup - Run one backup by backup_id, optionally forcing full/diff/log
spbot_offload - Run one entry's repository pass now: copy, verify, encrypt, release at the source (dry-run to see)
spbot_restore_plan - What a restore would do, read only: the chain, where from, the room on the target, the steps
spbot_restore - Run point-in-time restore workflow by restore_id and point_in_time
spbot_copy_backup - Copy a restore entry's backups from server_id to its target, proven, nothing restored
spbot_create_db_docker - Create a lab database container (postgres/mysql/mssql/oracle) on the worker
spbot_shrink_log - EMERGENCY: shrink one database's log file to N MB (asks yes once)
spbot_start_job - EMERGENCY: start one SQL Server Agent job by name (asks yes once)
spbot_disable_job - EMERGENCY: stop a job running on its schedule; lists enabled jobs (asks yes once)
spbot_lockdown - see, turn on or turn off the backup lockdown (on/off ask why and yes)
spbot_trace_session - Who is holding an open transaction on a database: session, age, locks, who is blocked
spbot_kill_spid - EMERGENCY: kill one session, after showing whose it is (asks yes once)
spbot_restart_server - EMERGENCY: restart a server (asks yes, then the server id typed out)
```

## Command Details

| Command | Description |
|---|---|
| `/spbot_status` | Get bot status |
| `/spbot_self_status` | What the installation answering you actually is: product (published **DBA Brain** or a private **dbabrain** build), version, whether it runs in Docker or straight on the OS, which OS, host name and ip, node role, store, cpu, memory and disk, then one line per app command with its last run. Reads itself - no SSH - and the store only for the last-run column, so it still answers when the store is the thing that is down. No parameters. |
| `/spbot_list_all_command` | List every command **you** can run in **this** chat, with its real arguments and clearance. Built from `telegram_support_commands.json` at run time — a command added to that file appears here with no other edit. Commands above your clearance, commands that only run in the other kind of chat, and disabled ones are hidden, each counted with its own reason. Public (clearance 0), no parameters. |
| `/spbot_list_my_commands` | Your own last 10 **distinct** commands, newest first, each written back as the one line that runs it again — including the ones you answered a prompt at a time, whose arguments are separate messages in the chat and cannot be copied out of it. Repeats are counted, not listed twice. Private chat only: the history spans every chat, so a group would hear a private command read out. No parameters. |
| `/spbot_list_server_id` | List the database targets you can address in other commands: `server_id`, `db_type`, `ip:port`, instance name. Use it to find the value to pass as a target. |
| `/spbot_list_metrics` | List every **active** metric definition (`metric_definitions.json`): metric_code, collector type, db_type, and repeat interval (`every Ns` / `run-once`). Inactive definitions are hidden and counted in a footnote. If the listing exceeds one Telegram message, it is attached as a JSON document instead. No parameters. |
| `/spbot_list_backup_id` | List the backup IDs that can be run: engine, target server, level (`full`/`diff`/`log`, or `auto (Sun=full, else diff)` when the script derives it) and schedule. `[encrypted]` marks a set written with a passphrase. Only active entries; a footnote counts the rest. No parameters. |
| `/spbot_list_restore_id` | List the restore IDs that can be run: **both** kinds — the SMB restores and the script-driven ones (Oracle/PostgreSQL/SQL Server drills) — with each one's source and target. Only active entries are listed; a footnote counts the inactive ones. No parameters. |
| `/spbot_list_sql_tasks` | List every **active** SQL task (`sql_commands.json` + `sql_targets.json`): sql_id, sql_code, and per-target server/database/time window (a target with `time_window.repeat_interval: -1` shows `manual (run with /spbot_run_sql_task)` instead of a window, and any target with an `output` block shows `output=<format>`). Inactive commands and targets are hidden (a footnote counts them), as is any command left with no active target. If the listing exceeds one Telegram message, the full configuration is attached as a JSON document instead. No parameters. |
| `/spbot_list_sql_runs` | The 10 most recent SQL task runs, newest first, with the status of each and the reason for any that failed. `/spbot_list_sql_tasks` says what is *configured*; this says what actually **ran**. No parameters. |
| `/spbot_master_cli` | Reply with the master-side CLI cheat sheet (run from the repo root): worker status, deploy, pulling config/secrets back, creating a lab database, running anything inside the worker, report URLs. Static reply — it runs nothing. |
| `/spbot_report_inventory` | Rebuild the Database Inventory & Health report from the last 7 days of metrics (no parameters) and reply with the report URL |
| `/spbot_report_hourly_metrics` | Force hourly metrics report for a target (a `server_id`, or `<db_type> <ip> [port]`). Resolves to the unique `server_id` internally. |
| `/spbot_report_metric_history` | Report one stored metric for one server over a recent hourly window without collecting metrics |
| `/spbot_sql_to_xlsx` | Run a **read-only SELECT** on a server and send the first result set back as an `.xlsx` document. Asks for a **target** (a `server_id`, or `<db_type> <ip> [port]`) and the SQL text (paste it or attach a `.sql` file). Works on **any** engine in the inventory — SQL Server, PostgreSQL, MySQL, Oracle. Any statement that changes rows is refused and rolled back — but rollback is **not** a sandbox (see `dbabrain/common/sql_run.py`), so this runs as the instance's DBA login. Clearance 10, runs on the worker. |
| `/spbot_sql_export` | The same read-only SELECT as `/spbot_sql_to_xlsx`, but you choose the file: **xlsx**, **csv**, **txt** (aligned table) or **xml**. Asks for a **target**, then the **format**, then the SQL text. The format comes *before* the SQL because the SQL argument consumes the rest of the message. Clearance 10, runs on the worker. |
| `/spbot_xlsx_to_table` | Attach an `.xlsx` **or a delimited text file** (`.txt` / `.csv` / `.tsv`, including a block copied straight out of Excel — tab, comma, semicolon or pipe) and get a **queryable table**. Asks for a **server_id**, a **database**, a **schema**, then the file; the format is read from the file itself, not from its name. Every column is created `NVARCHAR(4000)` (or the engine's equivalent) — a type guessed from a spreadsheet is wrong on the row nobody checked; `ALTER` afterwards, having seen the data. Row 1 (of the first sheet, for a workbook) is the column names; blanks become `column_2`, duplicates get a suffix. For a text file the reply says how it was read (`tab-delimited text (utf-16-le)`), because the delimiter and encoding are guessed. The table name is **not** asked for: it is `temp_<random>` and the reply tells you what it was. Pass a 5th word to choose one. **An existing table is never overwritten** — the command fails and says so. **No size limit of ours**, but Telegram itself will not serve a bot more than **20 MB** per file, whatever you attached; above that, put the file on the worker and use the `create-table-from-xlsx` CLI with `"file_path"`. Private chat only, clearance 10, runs on the worker. |
| `/spbot_add_sql` | Register and enable a new SQL task from a conversation: **server_id → display_name → schedule → output → sql_text**. `db_type`, instance and credential are read from `db_instances.json` by `server_id`, never typed. Schedule accepts `manual` (runs only via `/spbot_run_sql_task`), `default`, or `from_hour to_hour repeat_interval timeout`. Output accepts `xlsx` (send a workbook), `plain` (rows as text), `none` (status only). Private chat only. |
| `/spbot_run_sql_task` | Run one SQL task now by `sql_id`, `--force`: it ignores the schedule, the interval and the active flag, but never a run already in flight. Each target replies separately. **Optional second argument and beyond: `NAME=VALUE` pairs** for the parameters that task declares in `sql_commands.json` — e.g. `/spbot_run_sql_task 12 spid=505 db=SALESDB`. The script reads them as `@spid` / `@db`; the values are **bound**, never pasted into the SQL, so a chat message cannot become a statement. A value containing spaces goes in quotes. A task that declares no parameters takes no extra arguments. Use `/spbot_list_sql_tasks` for the id. |
| `/spbot_run_sql_task` | Run one SQL task now by `sql_id` (the number `/spbot_list_sql_tasks` shows). Runs every target configured for that task, in the background, and each target reports its own result as a separate message — the runner already queues those. Always `--force`, which the CLI requires for a targeted run: it ignores the time window, the repeat interval **and the active flag**, so an id that `/spbot_list_sql_tasks` hides as inactive will still run if you name it. Requires clearance 10, the same as `/spbot_restore` and `/spbot_add_sql`, because a task may be an UPDATE against production. |
| `/spbot_metric_toggle` | Enable/disable metric collection for one `server_id` in `db_instances.json` (atomic write; the bot runs the `common.cli metric-toggle` command itself, so there is one engine and one caller path). Scope: `all` (the target's `metrics.enabled`), `collector:<sql\|cmd\|docker\|k8s>` (one collector class via `disabled_collector_types`), or one metric_code (`metric_overrides.<CODE>.enabled`; enabling also removes the code from `report_policy.disabled_metric_codes`, the list that keeps a metric's alerts out of the reports - so *on* means collected and reported; a server whose list is `["*"]`, every metric, keeps it and the reply says so). Clearance 10, private chat only — switching collection off produces no alert of its own. Afterwards, pull the change back to the master with `control worker-pull-data-config --all-json --overwrite`. |
| `/spbot_backup` | Run one backup now by `backup_id`, always with `--force` (ignores the schedule, but never a run already in flight). Optional second argument sets the level: `full` \| `diff` \| `log`, or `-` to let the script decide as it would on a scheduled run. One word for every engine — it is translated to that engine's own name (Oracle 0/1, PostgreSQL full/incr, SQL Server full/diff/log). Use `/spbot_list_backup_id` to find the id. |
| `/spbot_offload` | The repository pass of one backup entry now (0.39.0): every step after the backup - copy to the repository, verify, encrypt, verify the encryption, release at the source, the repository check - as the entry states them, in one pass. `dry-run` as the second word says what it would copy, encrypt, release and expire, and does none of it. The scheduled workflow runs the same pass after every backup; this brings it forward. The same clearance (10) as `/spbot_backup`. |
| `/spbot_restore_plan` | A restore's dry run (0.39.0): `restore-workflow --restore-id <id> --dry-run`, with the same arguments as `/spbot_restore`. Reads the chain where the copy would read it (the repository for `restore_from: repository`), each file with the bytes it will have on the target, whether the staging folder is usable and the files fit, the steps after the copy, and anything that would refuse the restore. Copies, makes and restores nothing. Clearance 2. |
| `/spbot_restore` | Run point-in-time restore workflow by restore_id and point_in_time |
| `/spbot_copy_backup` | Copy only (0.34.0): the restore entry's copy from its `server_id` to its target, every file proven by checksum, then stop - nothing restored, no metadata replayed, the staged files kept. `restore-workflow --copy-only`. The same arguments and clearance (10) as `/spbot_restore`. |
| `/spbot_create_db_docker` | Create a lab database container, on the worker host **or directly on a remote Ubuntu VM over SSH** — one unified parameter set for every engine. Private chat only. Fourteen parameters, in order: **name · engine · version · mode · host_port · password_env (DB secret ref) · password_text (DB password value) · deploy_target · remote_user · remote_password_ref · remote_password_text · remote_key_name · recreate · install_docker**. See the Usage section below for what each means and inline examples. Both passwords come in two forms — a **ref** already in the encrypted secret store, or a **text value** (handed to the CLI through the environment, never rendered onto a command line). `deploy_target` = `worker` runs in-container on the worker host (as before); an **IP** provisions on that Ubuntu VM over SSH (`remote_user` + one of the SSH password forms). Engines: `postgres`/`mysql`/`mssql`/`oracle` (26ai = tag `23.26.2`/`latest`; oracle `ha-lab` = Data Guard 1+1). `recreate=yes` = `--force`: **destroys the existing containers and their data volumes**. Afterwards pull the new connection + secret back to the master with `control worker-pull-data-config --all-json --include-secrets --overwrite`. |
| `/spbot_shrink_log` | **EMERGENCY, clearance 50.** `DBCC SHRINKFILE` one database's log down to a size you give in MB. Asks for the server, the database, the size, then one `yes`. Before it asks it reports the file's current size, how much is in use, the recovery model and `log_reuse_wait` — a log waiting on `LOG_BACKUP` is warned about, because shrinking one frees nothing and it grows straight back. Never touches the recovery model: flipping to SIMPLE to force truncation is what breaks a log chain. |
| `/spbot_start_job` | **EMERGENCY, clearance 50.** Start one SQL Server Agent job by exact name. Asks for the server, the job name, then one `yes`. Refuses a job that is already running, warns when the job is disabled (starting it runs it once; it stays disabled on its schedule), and says plainly that success means *started*, not *finished* — check the job history for the outcome. |
| `/spbot_disable_job` | **EMERGENCY, clearance 50.** Stop one scheduled job running on its schedule. Asks for the server, then the job name — **listing the jobs that are actually enabled on that server**, so the exact name does not have to be recalled — then one `yes`. Works on SQL Server (Agent), Oracle (DBMS_SCHEDULER *and* the older DBMS_JOB, dispatching on whichever owns the name) and PostgreSQL (pg_cron); says plainly when a PostgreSQL server has no scheduler installed at all rather than answering "no jobs". Disable only — there is no drop-job, because a dropped Agent job takes its schedule, steps and history with it. A job already disabled reports OK, not an error. **A run already in progress is not stopped.** |
| `/spbot_lockdown` | **Clearance 50, private.** The lockdown (0.35.0): while it is on, no prune, no backup delete, no restore over an existing database and no free SQL write - backups and checks keep running. `status` reads it. `on` asks what was seen, `off` what was checked and found clean; both are kept with who typed them (`telegram:<user id>`), and both ask one `yes`. It also engages by itself: three or more stored backup files found changed or gone by the scrub, or ransomware's marks in a backup folder. Turning it off is what lets the cleanup delete again. |
| `/spbot_trace_session` | **Read-only.** Every open transaction on the server and database you name, with **who** is behind it where the application says so. The DMV half works on any SQL Server: `tran_age`, `log_bytes`, `locks`, and the blocking chain. On a Dynamics AX database it additionally decodes the AX caller out of `context_info` and resolves the id through `USERINFO`, so a line reads `app_user=CEN01.PU (ORDER PROCESSING), app_session=4654, tran_age=389m, log_bytes=1875268, locks=3931, blocking=52,1266` — worth having where it applies, because through an AOS every session reads `login=axdbadmin program=axOnline`, which names nobody. That lookup is a separate query in a `try`, so a database with no `USERINFO` loses the name and nothing else. Arguments: **server**, **database**, and optionally a **SPID** (**0**, the default, means every transaction older than five minutes). It runs through `run-sql`, which always rolls back, so unlike `/spbot_kill_spid` it changes nothing and asks for no confirmation. `log_bytes` is the field to read before killing anything: static means the session is holding locks and doing nothing, growing means real work would be lost. |
| `/spbot_kill_spid` | **EMERGENCY, clearance 50.** `KILL` one session. Asks for the server and the SPID, then one `yes` — but first it reports whose session it is: login, host, program, database, open transactions, how long the transaction has been open, how long the session has been idle and how many sessions are blocked behind it. Refuses system sessions (`spid <= 50`) and a SPID that is no longer active, because ids get reused. Reports the rollback estimate when there is one. |
| `/spbot_restart_server` | **EMERGENCY, clearance 100.** Restart a host. Two answers: `yes`, and then the server id typed out in full. The second answer is not a second `yes` on purpose — it cannot be given from muscle memory, and it means a message written for one host is refused by another. Every service on the host stops, sessions are lost, and an FCI may fail over. |


> **2026-08-27 — the two barcode update commands are gone.** Each wrote one server, one
> database and one credential into its own configuration, which is a SQL task's job and is why
> this command set could not ship with dba-brain. They are SQL tasks 25 and 26 now: run them with
> `/spbot_run_sql_task 25 <InternalBarcode>` and `/spbot_run_sql_task 26 <PackageBarcode>`. The
> scripts and the estate they run against live in `assets/tasks/sqlserver/` and
> `data/sql_targets.json`, where every other target does.

> Removed the same day: the ticket-detail JSON export, which pinned `--sql-id 14` in its
> own argv and so shipped to every install as a command that ran *this* estate's task.
> It is `/spbot_run_sql_task 14` now, and task 14's own `output.format` is `json`, so the
> file arrives the same way every other task's export does.

## Usage

### Target specs (server_id or `<db_type> <ip> [port]`)

Commands that address one database accept a **target** in either form (resolved against `data/db_instances.json`). `server_id` is the unique per-instance key and is preferred; an IP can be shared by several instances (e.g. HA lab containers on one host), which is why the IP form may need a port.

- a `server_id` — e.g. `ACME-192-0-2-248`
- `<db_type> <ip>[:port]` — e.g. `mssql 192.0.2.248 1433` **or** `mssql 192.0.2.248:1433` (the `ip:port` form matches the `/spbot_list_server_id` output). `db_type` accepts friendly words (`mssql`=`sqlserver`, `pg`=`postgresql`, ...). If the **port is omitted**, the first instance at that ip (top-1 by config order) is used.

Run `/spbot_list_server_id` to see every valid target. The multi-word `<db_type> <ip>[:port]` form is best used via the interactive prompt (one target per message); inline, use the single-token `server_id` form. Commands using this: `/spbot_sql_to_xlsx`, `/spbot_report_hourly_metrics`.

### `/spbot_self_status`

Replies with what this installation is and how much room it has left:

```
DBA Brain / dbabrain - current state
product   : dbabrain (private build)  [pip: dbabrain 2.87.1]
version   : 2.87.01  (public 0.5.0)
running   : in Docker, on Ubuntu 24.04.4 LTS (6.8.0-generic)
python    : 3.12.3
host      : d247fe5052dd
ip        : 192.0.2.115
tool root : /app/tools/dbabrain
node_role : worker
store     : postgresql postgres@192.0.2.115:5433/db_ops
cpu       : 8 core(s), load 1.24 / 0.98 / 0.71 (0.16 per core)
memory    : 3.1 GiB used of 7.8 GiB (40%), 4.7 GiB free
            source: cgroup
disk      : 351.0 GiB free of 489.0 GiB (26% used)

apps      : 9 configured, 9 scheduled on this node (role worker)
  APP-SQL_TASKS                  on          async x4 every 1s 00-23h   last done 3s ago
  APP-METRICS                    on          sync     every 2m 00-23h   last done 83s ago
  APP-BACKUP-RESTORE             on          async x4 every 30s 00-23h  last done 12s ago
  ...
```

**The product line comes before the version, because the version cannot be read without it.** The
published wheel and a private build are the same toolkit under two distribution names and two
numbering schemes — `0.5.0` and `2.87.01` — and on 2026-09-03 both ran the same estate within an
hour. `[pip: ...]` is the installed distribution; a tree that was never installed says so instead.

**The memory line names its source.** Inside a container `/proc/meminfo` reports the *host's*
memory, not the limit the process actually has, so the cgroup is read first and the source travels
with the number. A figure that quotes the host's 64 GiB while the cgroup allows 2 is the number
somebody uses to wrongly rule memory out.

**The `apps` block says what this node schedules** (0.22.0): every app command in
`data/app_commands.json`, including inactive ones (`off`) and ones for another role (`worker only`),
with how it runs, when, and its last run. It runs `python -m dbabrain.db.cli self-status`, because the
last run is read from `job_runs`; when the store cannot be read the column is replaced by one line
saying why, and the rest of the reply still arrives.

Anything the platform cannot answer — a load average on Windows, memory without `/proc` or a
cgroup — is reported as unavailable rather than guessed. No parameters.

### `/spbot_list_all_command`

Replies with every command you can run, in this chat, right now — derived from
`data/telegram_support_commands.json` itself. No parameters.

```
/spbot_list_all_command
```
```
Bot commands you can run here: 22
/spbot_sql_export <target> <format> <sql_text...>  [clearance 10]
/spbot_sql_to_xlsx <target> <sql_text...>  [clearance 10]
/spbot_status
...
(3 hidden: above your clearance.)
```

Each line is generated: `<required>` and `[optional]` come from the command's own `parameters`
block, `...` marks the `consume_rest` argument that swallows the rest of the message, and the
clearance is its `command_type`. **Adding a command to the JSON is the only step** — this listing
picks it up, which is what the table above and the BotFather block cannot do (both are hand-kept,
and `tests/test_listing.py` exists because they drifted twice).

What it hides, and why each is counted separately rather than as one number:

- **above your clearance** — something to ask an admin about;
- **only runs in a group / in a private chat** — something to fix by moving;
- **turned off with `command_type < 0`** — a config change, not a permission.

Offering a command the permission check would refuse is the failure `dbabrain/common/listing.py`
exists to prevent, and it matters most here: this is the command someone types *because* they do
not yet know what they may run.

### `/spbot_list_my_commands`

Replies with your own last 10 distinct commands, newest first, each as one line to copy:

```
Your last 4 command(s), newest first:
1. /spbot_run_sql_task 18 0 30
    2026-09-04 06:16:22  x3
2. /spbot_run_sql_task 28 aksdhf
    2026-09-04 06:15:04  last one failed
3. /spbot_list_sql_tasks
    2026-09-04 06:12:47  x9
4. /spbot_shrink_log ACME-192-0-2-250 SALESDB 2000
    2026-09-03 22:40:11
(1 unanswered prompt(s) skipped: the bot asked a question and never got an answer, so there is
no whole command to repeat.)
```

**The line is rebuilt, not quoted from the chat.** A command answered one prompt at a time is not
one message: the message that started it says `/spbot_run_sql_task` and nothing else, and the `18`
and the `0 30` are separate messages further down, indistinguishable from ordinary conversation.
Scrolling for them is the trip this command exists to save, so the answers are joined back in
argument order — the same order the bot reads them in — and the result is a line that runs.

Distinct by that line: someone chasing a problem runs one command nine times, and nine copies of it
is not a history. The repeats are counted (`x9`) rather than dropped without saying so.

Only commands that **ran** are listed. A prompt the bot asked and never got an answer to is half a
command, and offering it invites someone to run it and find out which half is missing — those are
skipped and counted in the footnote. A command that ran and *failed* is listed, marked, and keeps
the argument that was refused: after a failure it is the line most likely to be typed again.

Whose history it is comes from the message, never from an argument — there is no way to ask for
somebody else's. Reads `telegram_command_messages` and `telegram_conversation_states` through
`dbabrain db telegram-command-history`, which takes `{"user_id": "...", "limit": N}`. No parameters
on the Telegram side.

### `/spbot_list_server_id`

Replies with the list of database targets you can query — `server_id | db_type ip:port | instance` — one per line (OS-only hosts with no database are omitted). **Disabled targets are not listed**: the listing exists to be copied from into another command, and a disabled target is one the resolver refuses. A footnote counts them. No parameters.

### `/spbot_list_metrics`

Replies with every metric definition and its repeat interval:

```
INSTANCE_STATUS [sql/multi] every 60s
OS_DISK_USAGE [cmd/multi] every 600s
```

Inactive definitions are not listed — a trailing footnote counts them instead. When the listing is longer than one Telegram message, it is attached as a JSON document (metric_code, db_type, collector_type, active, repeat_interval, timeout). No parameters.

### `/spbot_list_backup_id`

Replies with every backup ID that can be run:

```
Backup IDs (7):
- CLOUD_MSSQL_FULL  [encrypted]
    sqlserver CLOUD-203-0-113-188-MSSQL-1433
    level: full | schedule: 01-05h
- CLOUD_ORA_DB  [encrypted]
    oracle CLOUD-203-0-113-188-ORA-1521
    level: auto (Sun=full, else diff) | schedule: 01-05h
- CLOUD_PG_WAL
    postgresql CLOUD-203-0-113-188-PG-5433
    level: wal (no full/diff level) | schedule: every 15m

Run one:  /spbot_backup <backup_id> <full|diff|log|->
Use - to let the schedule's own rule pick the level.
(4 inactive backups hidden; set active:true to use them.)
```

`level:` is the part worth reading before running one — it says whether the level is fixed or
derived, which is what decides if the second argument of `/spbot_backup` means anything for that
id. A log/archive job says `(no full/diff level)` because it has no such choice. No parameters.

### `/spbot_list_sql_tasks`

Replies with every configured SQL task and its schedule, one command per block:

```
#15 SQLSERVER-015-RUN-ENGINE-V2-YESTERDAY-TODAY
  -> ACME-192-0-2-111 db=APPDB_Testing day 1..31 hour 1..5 every 72000s timeout 7200s

(2 inactive entries hidden; set active:true to use them.)
```

Time windows are the node-local (+07) `from_*`/`to_*` bounds; `every Ns` is `repeat_interval` and `run-once` means `repeat_interval=0`. When the listing is longer than one Telegram message, the full `sql_commands.json` + `sql_targets.json` content is attached as a JSON document. No parameters.

### `/spbot_list_sql_runs`

Replies with the last 10 SQL task runs, newest first — the history, not the schedule:

```
Last 10 SQL task run(s), newest first:
#937 [DONE] sql_id=28 SQL028-ACME-RUN-ENGINE-EVERY-5-MINUTES
    2026-09-03 12:06:51 took 256s rows=67 on ACME-192-0-2-250
#936 [ERROR] sql_id=28 SQL028-ACME-RUN-ENGINE-EVERY-5-MINUTES
    2026-09-03 11:57:43 took - on ACME-192-0-2-250
    stale running exceeded timeout_seconds=900.
```

The status is first on each line because that is the column being scanned, and a run that failed
carries the first line of its reason — without it the reader has to open the store, which is the
trip this command exists to save. The listing stops before Telegram's 4096-character limit and says
how many it dropped, rather than letting the transport cut the newest rows off silently.

Reads `sql_runs` through `dbabrain db sql-run-history`, which takes `{"limit": N, "sql_id": N}` if you
want a different depth or one task's history. No parameters on the Telegram side.

### `/spbot_report_metric_history`

Builds and queues a report from metric data already stored in dbabrain. It does not run metric collection. The time window starts at the current time minus `hours` and ends at the current time.

**Inline (all args at once):**
```
/spbot_report_metric_history ACME-192-0-2-115 INSTANCE_STATUS 24
```

Arguments:

- `server_id`: one server identifier, using letters, numbers, dot, underscore, colon, or hyphen
- `metric_code`: one metric code, for example `INSTANCE_STATUS`
- `hours`: positive integer lookback window in hours

The command is restricted to bot administrators (`command_type=10`) and runs on the worker node.

### `/spbot_sql_to_xlsx`

Runs one **read-only SELECT** on the SQL Server target and sends the first result set back as an `.xlsx` document. The statement is executed without committing; if it changes any rows (INSERT/UPDATE/DELETE/DDL, incl. `SELECT INTO`) it is **refused and rolled back**. The result is capped at 50,000 rows (you are told when it is truncated).

**Inline (single-token target only):**
```
/spbot_sql_to_xlsx ACME-192-0-2-248 SELECT TOP 100 * FROM Globex_Prod.dbo.SomeTable
```

**Interactive (bot prompts each parameter):**
```
/spbot_sql_to_xlsx
> Target? a server_id (e.g. ACME-192-0-2-248) or: <db_type> <ip> [port] ...
mssql 192.0.2.248
> Paste the SELECT statement now (single message), or attach a .sql file. Only read-only SELECT is allowed:
SELECT Id, Name FROM Globex_Prod.dbo.Employee
```

Arguments:

- `target`: a `server_id`, or `<db_type> <ip> [port]` (see "Target specs" above) — connection + credential are resolved from `data/db_instances.json`
- `sql_text`: the SELECT statement — paste it as one message or attach a `.sql` file

### `/spbot_sql_export`

The same query, with the file format as an argument. `/spbot_sql_to_xlsx` is unchanged and still
produces exactly what its name says — this exists because adding a format argument to *that*
command would have re-read every existing invocation: its SQL argument consumes the rest of the
message, so the first word of someone's SELECT would have become the format.

**Inline:**
```
/spbot_sql_export ACME-192-0-2-248 csv SELECT TOP 100 * FROM Globex_Prod.dbo.SomeTable
```

**Interactive:**
```
/spbot_sql_export
> Target? ...
ACME-192-0-2-248
> Format? xlsx (spreadsheet), csv (spreadsheet or another tool), txt (aligned table), xml (structured).
csv
> Paste the SELECT statement now ...
SELECT Id, Name FROM Globex_Prod.dbo.Employee
```

Arguments:

- `target`: as above
- `format`: `xlsx` | `csv` | `txt` | `xml`. `raw` and `json` are refused — they render fine but are
  not documents anyone opens; `raw` exists to be piped in a shell.
- `sql_text`: the SELECT statement — **must come last**, it consumes the rest of the message

In `csv` a SQL NULL is an empty **unquoted** field and `""` is the empty string (PostgreSQL's
`COPY ... WITH CSV` convention); in `txt` and `xml` it is spelled out. The rendering is
`dbabrain/common/result_format.py`, the same code a scheduled SQL task's `output.format` uses, so an
ad-hoc export and a scheduled one are the same artifact.

The command is restricted to bot administrators (`command_type=10`) and runs on the worker node.
### `/spbot_metric_toggle`

Enable/disable metric collection for one server (admin, private chat only). Three parameters, prompted if not inline:

```
/spbot_metric_toggle ACME-192-0-2-115 off OS_DISK_USAGE
/spbot_metric_toggle ACME-192-0-2-249-PGLAB-5433 off collector:cmd
/spbot_metric_toggle ACME-192-0-2-245 on all
```

- `server_id`: the target to change (see `/spbot_list_server_id`)
- `state`: `on` or `off`
- `scope`: `all` = the whole target (`metrics.enabled`) · `collector:<sql|cmd|docker|k8s>` = one collector class (`metrics.disabled_collector_types`) · a metric_code = one metric (`metrics.metric_overrides.<CODE>.enabled`; see `/spbot_list_metrics`)

The change is written atomically to the worker's `data/db_instances.json` and takes effect on the next collection tick. Enabling a single metric also removes it from `report_policy.disabled_metric_codes`, the list that keeps a metric's alerts out of the reports on that server (since 0.34.0 it no longer stops collection). The reply reminds you to pull the config back to the master (`control worker-pull-data-config --all-json --overwrite`).

### `/spbot_backup`

Run one backup immediately, by `backup_id`:

```
/spbot_backup CLOUD_MSSQL_FULL
/spbot_backup CLOUD_ORA_DB full
/spbot_backup CLOUD_ORA_DB -
```

Always runs with `--force`, which means **ignore the schedule** — not "ignore a run already in
flight". A second press while the first is still running is refused rather than starting a
second backup against the same database.

The optional level is one word for every engine and is translated per engine (Oracle `0`/`1`,
PostgreSQL `full`/`incr`, SQL Server `full`/`diff`/`log`). Pass `-` to leave the decision to the
script, exactly as a scheduled run would.

### `/spbot_offload`

Run one backup entry's repository pass now, by `backup_id` (0.39.0):

```
/spbot_offload CLOUD_MSSQL_FULL
/spbot_offload CLOUD_MSSQL_FULL dry-run
```

The pass is every step of the flow after the backup, as the entry states them: copy each catalogued
file to the repository and prove it by size and sha256, encrypt it (`offload_encrypt`) and prove the
`.age` decrypts back, release the source (`offload_delete_source` - the newest chain too when
`offload_source_keeps_newest_chain` is false), expire repository copies past `offload_retention`,
and check the repository folder against the catalog. The scheduled workflow runs the same pass after
every backup; this brings it forward, so `/spbot_backup` followed by `/spbot_offload` is the whole
flow from a chat.

`dry-run` answers what the pass would copy, encrypt, release and expire, and changes nothing. A run
takes at most the entry's `offload_files_per_pass` files. One pass per entry at a time: a second is
skipped. The release at the source waits while a lockdown is on; the copy goes on. Each step is
reported in the entry's backup group, as a scheduled pass's is; the chat that typed the command gets
one line - what was done, or that there was nothing to do.

### `/spbot_restore_plan`

What a restore would do, before it does it (0.39.0):

```
/spbot_restore_plan APP_TO_LAB LATEST
/spbot_restore_plan APP_TO_LAB 2026-11-12 21:00:00 +07:00
```

The answer is one line: how many files and GB, read from where (the repository or the source server), decrypted through what, how many are on the target already, whether the rest fit, what the staging folder is, then the steps after the copy - or `WOULD BE REFUSED` with each reason (an entry the workflow refuses, a file no offload proved, a folder that is not a staging folder, not enough room). Nothing is copied, made, restored or deleted, and no run is claimed. Run it before `/spbot_restore`.

### `/spbot_restore`

Starts a restore workflow in the background. The bot will prompt for parameters if not provided inline.

**Inline (all args at once):**
```
/spbot_restore ACME_APPDB_TO_DRILL 2026-06-13 21:00:00 +07:00
```

**Interactive (bot prompts each parameter):**
```
/spbot_restore
> Please input restore_id
ACME_APPDB_TO_DRILL
> Please input point_in_time (example: 2026-05-30 18:00:00 +07:00) or send LATEST
LATEST
```

`point_in_time` accepts:
- `LATEST` — restore to the newest available backup
- `YYYY-MM-DD HH:MM:SS +HH:MM` — restore to a specific point in time (requires log backups)

### `/spbot_copy_backup`

Copy only, from a restore entry (0.34.0). The same copy a restore makes - from the entry's
`server_id` to its target, every file hashed on both sides and copied again up to the entry's
`integrity.copy_max_retry` - then it stops: no RESTORE, no verify, no logins or Agent jobs replayed,
and the staged files are kept. The catalog records the run as `copy_only`; it never counts as a
restore drill.

```
/spbot_copy_backup ACME_APPDB_TO_DRILL LATEST
/spbot_copy_backup ACME_APPDB_TO_DRILL 2026-06-13 21:00:00 +07:00
```

`point_in_time` is read as for `/spbot_restore`: `LATEST` copies the newest chain, a moment copies
the chain that moment needs. An entry whose `action` is `copy_only` also copies only through
`/spbot_restore`, and on its own schedule.
### `/spbot_create_db_docker`

One command, one parameter set, every engine — deploys either **in-container on the worker host** or **directly on a remote Ubuntu VM over SSH**. Private chat only (passwords are involved). Fourteen positional parameters:

| # | Parameter | Meaning |
|---|---|---|
| 1 | `name` | Instance name (letters, numbers, `_`, `-`). |
| 2 | `engine` | `postgres` / `mysql` / `mssql` / `oracle`. |
| 3 | `version` | Image tag. oracle 26ai = `23.26.2` or `latest`. |
| 4 | `mode` | `single` / `ha-lab`. |
| 5 | `host_port` | Host port, or `-` for the engine default. |
| 6 | `password_ref` | **DB password — secret ref** (`-` = default `<NAME>_PASSWORD`). |
| 7 | `password_text` | **DB password — value** (stored in the secret store, passed via env). Send `-` to **reuse the ref in position 6 exactly as it is stored** — nothing is written, and an existing ref is neither overwritten nor treated as a collision. |
| 8 | `deploy_target` | `worker` = in-container on the worker host (192.0.2.249); or an **IP** = provision on that Ubuntu VM over SSH. |
| 9 | `remote_user` | SSH user on the VM (`-` when `deploy_target=worker`). |
| 10 | `remote_password_ref` | **SSH password — secret ref** already in the store (`-` to skip). |
| 11 | `remote_password_text` | **SSH password — value** (passed via env, never argv; `-` to skip). |
| 12 | `remote_key_name` | **SSH key** file name in `data/ssh_keys/` on the worker (key-auth VMs, e.g. Oracle Cloud), or `-`. |
| 13 | `recreate` | `yes` = `--force` (destroys existing containers + volumes) / `no`. |
| 14 | `install_docker` | `yes` = install docker + compose on the VM over SSH if missing (needs the SSH user to have sudo), add it to the docker group, create the containers dir. `no` for `worker` or a VM that already has Docker. |

SSH auth for a remote VM has three mutually exclusive forms — an SSH **password ref** (pos 10), an SSH **password value** (pos 11), or an SSH **key** (pos 12, a file placed in `data/ssh_keys/` on the worker). Give one and set the others to `-`. The DB password (pos 6/7) likewise takes a ref or a text value. Both password values are handed to the CLI through the environment, never on a command line.

Order: `name engine version mode host_port password_ref password_text deploy_target remote_user remote_password_ref remote_password_text remote_key_name recreate install_docker`.

**Inline, one message — deploy on the worker host (the old path):**
```
/spbot_create_db_docker ora_dg_lab oracle 23.26.2 ha-lab 15210 - 'DbPass#123' worker - - - - yes no
```

**Inline — deploy on a remote Ubuntu VM over SSH, SSH password by ref:**
```
/spbot_create_db_docker ora_lab oracle 23.26.2 single 1521 - 'DbPass#123' 198.51.100.146 dba_user REMOTE_198_51_100_146_DBA_USER - - no no
```

**Inline — fresh Ubuntu VM, SSH password as text, install Docker first:**
```
/spbot_create_db_docker pg_lab postgres 18 single 5433 - 'DbPass#123' 198.51.100.146 dba_user - 'my-ssh-pass' - no yes
```

**Inline — key-auth VM (Oracle Cloud): SSH key in data/ssh_keys/ on the worker, install Docker:**
```
/spbot_create_db_docker pg_cloud postgres 18 single 5433 - 'DbPass#123' 203.0.113.188 ubuntu - - oracle-cloud.key no yes
```

With `install_docker=yes` the bot SSHes in and installs docker + the compose plugin if they are missing (via `get.docker.com`, falling back to the distro packages), adds the SSH user to the docker group, and creates the containers dir — so a bare Ubuntu VM works from one command. With `install_docker=no` the VM must already have docker + the compose plugin and a writable containers dir (`sudo mkdir -p /opt/db_ops/containers && sudo chown <user>: /opt/db_ops/containers`). The connection is registered on the master with the VM's IP as host. Long post-start steps (Oracle Data Guard) run detached on the VM, so the one command completes on its own. Leave any parameter blank in the step-by-step flow and the bot prompts for it; quote values that contain spaces when sending inline.

