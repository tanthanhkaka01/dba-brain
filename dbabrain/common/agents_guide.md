# Running this toolkit for the first time

**For AI agents (Codex, Claude, ...) and for people.** This file is written into the tool root by `dbabrain init` and
**replaced by every later `init`**, so it always matches the installed version. A copy somebody edited is saved to
`runtime/agents_guide/` first - keep your own notes in another file. Before a root exists, `dbabrain guide` prints it.
Read it before running anything: this toolkit reaches real databases and sends to real chats.

**Get this node a free key from dbabrain.dev first** (section 2, after the passphrase): it links the node, which then
registers for the certificate reports, backups and the assistant need; the assistant walks you through, reading only.

## 0. The ten rules

1. **Run every command from the tool root** - the directory holding `config.json`, `data/`,
   `runtime/` and this file. `dbabrain` finds its configuration by where you stand.
2. **Configuration is data.** Everything the toolkit monitors, runs and sends is in `data/*.json`.
   There is no hidden config in code. Change the JSON, never the installed package.
3. **Prefer a registrar to a hand edit.** `instance-add`, `sql-command-add`, `backup-add`, ... check what they write
   against the reference and refuse by name. A hand edit is checked by nothing until it fails on a schedule - so
   after any hand edit, run `check-objects` and `check-references`.
4. **Never put a secret in a file, an argument or a log.** Passwords and tokens go into the encrypted store:
   `secret-set` on stdin, or `password` inside `instance-add`. Config files hold a *reference*, never a value.
5. **Every `dbabrain common` command takes ONE JSON object** - inline, `@file.json`, or `-` for stdin.
   On Windows, **single-quoted JSON breaks**: write the request to a file and pass `@file.json`.
6. **Ask before anything that changes a database or a host.** Listing, `describe-*`, `check-*`, `--dry-run`,
   `due-check`, `self-status`, `ops-status` are safe. Restores, `run-sql`, `run-cmd`, the EMERGENCY commands,
   `host-restart` and password rotation are not - see section 9.
7. **Exactly one scheduler per estate.** Two daemons on one estate double every collection, backup
   and alert, and the second is invisible in the first's store.
8. **"Not configured" is a state, not a failure.** No Telegram token, no groups, no inventory: the
   app says what is missing and skips. Configure the missing thing; do not "fix" the message.
9. **Set the timezone before anything is scheduled** (section 3): schedule hours are on that clock.
10. **Verify by asking the tool, not by reading logs.** Section 8 lists the questions it answers.

## 1. Install and create the root

```bash
python -m venv .venv && . .venv/bin/activate   # Windows: py -m venv .venv; .venv\Scripts\Activate.ps1
pip install "dbabrain[all]"   # every command below runs in this venv
dbabrain init          # writes config.json, data/, runtime/, secrets/ and this AGENTS.md
dbabrain guide         # prints this file; writes nothing
```

`[all]`: every extra but `wmi` (`mssql` needs Microsoft ODBC Driver 18 too). After an upgrade: re-run `init`
(adds new files, never overwrites yours), then the new names - read the plan, apply **before the daemon**:

```bash
dbabrain common upgrade-config '{}'                     # plan; writes nothing
dbabrain common upgrade-config '{"dry_run": false}'     # apply; copies each file to runtime/ first
```

**Windows console:** set `PYTHONIOENCODING=utf-8` - the console is cp1252; some output carries emoji.

## 2. The secret key

Every secret is encrypted in `data/encrypted_secret_text.json` by a passphrase **you choose and keep** - unrecoverable:

```bash
read -rsp 'Passphrase: ' DBABRAIN_SECRET_KEY; echo; export DBABRAIN_SECRET_KEY
# PowerShell: $env:DBABRAIN_SECRET_KEY = [Net.NetworkCredential]::new('', (Read-Host 'Passphrase' -AsSecureString)).Password
```

Commands also take `--key-base64`. Without the key, anything that needs a password fails - each app says so in its run, and a store on PostgreSQL cannot be opened at all.

### Register the node with dbabrain.dev

Free, with a person's own email. **Reports and their alerts, backup / restore, SRE, the MCP tools that change something and
the assistant run only while the node's registration certificate holds**: its admin runs `dbabrain mcp register` again every
14 days, and dbabrain.dev must have confirmed it within the last 6 hours - else they stop, a restore a person asks for too.
Metrics, SLA and SQL tasks need neither. `register` is refused until Telegram has a `critical` chat (section 12).
```bash
dbabrain key-request '{"server": "https://mcp.dbabrain.dev"}'   # prints a link a person approves; later key-renew
dbabrain key-status                                 # the key's days left
dbabrain mcp connect                                # links the node with the key, then ends
dbabrain mcp register "@admin.json"                   # the node and its admin: the certificate
dbabrain mcp connect                                # keep running: an AI app signed in with that email reaches this
                                                    # node at https://mcp.dbabrain.dev/mcp
dbabrain ai-key                                     # the assistant, on your own Anthropic key
dbabrain telegram ai-ask "What do I set up next?"   # ask here; in Telegram: section 12
```
A local MCP call and `ai-ask` run as `local_user_id` of `mcp_tools.json` (null: refused). One key per email. dbabrain.dev
keeps each request an AI app sends through it, the SQL included, never an answer.

## 3. The clock

```bash
dbabrain db --config config.json timezone --format txt      # what this node resolved; no store
dbabrain db --config config.json timezone --set Asia/Ho_Chi_Minh
```

`init` writes `UTC`. Stored times are always UTC; the timezone decides what is **shown** and what
`from_hour` / `to_hour` mean - set it **before** the first scheduled run, or every such schedule moves.

## 4. Add a database to monitor

One call writes the inventory record, the login and the encrypted password:

```json
{"server_id": "ACME-SQL01", "db_type": "sqlserver", "ip": "192.0.2.50", "port": 1433,
 "major_version": 16, "service_name": "ACME-SQL01", "instance_name": "MSSQLSERVER", "site": "ACME", "environment": "prod",
 "os": "Windows Server 2022", "platform": "windows", "server_name": "acme-sql01", "owner": "DBA", "username": "monitor_user"}
```

```bash
dbabrain common instance-add "@instance.json"   # asks for the password, not shown; "password" in the file only where no terminal is
dbabrain common instance-add --help             # every field, per engine
```

Mistakes that do not name themselves:

- **The login is `username` + `password`** (or `password_ref`, a stored secret). `instance-add` never asks for a
  password and writes `default_credential_name` itself: the login put there instead is a target with no login.
- **`server_id` is the only key a machine has.** Every other file joins on it - never on an ip.
- **`service_name` is a label on SQL Server, not a database.** Collection connects to `master`.
  Putting a database name there fails every SQL Server target with `Cannot open database (4060)`.
- **PostgreSQL and MySQL need `database_name`** - the database to connect to (`postgres` for the
  instance itself). Oracle connects by service.
- **State `major_version`** (SQL Server 10 = 2008 / 2008 R2, 11 = 2012, 12 = 2014, 13 = 2016, 14 = 2017, 15 = 2019, 16 = 2022, 17 = 2025; PostgreSQL 18 for 18.6): SQL that differs by version is not guessed.
- **`db_type: "host"`** is a machine with no database (OS metrics only). Give it `platform`
  (`windows`/`linux`) and a `cmd_access` block, then its OS login with `remote-credential-add`.
- **`cmd_access.method: "local"` runs on THIS machine** - on a remote host it reports this machine's CPU under that
  host's name. Use `ssh` or `winrm`, and set `auth_type` explicitly (it defaults to `key`).

Least privilege for monitoring SQL Server:

```sql
CREATE LOGIN monitor_user WITH PASSWORD = '...';
GRANT VIEW SERVER STATE TO monitor_user;
GRANT VIEW ANY DEFINITION TO monitor_user;
USE msdb; CREATE USER monitor_user FOR LOGIN monitor_user;
ALTER ROLE db_datareader ADD MEMBER monitor_user;     -- backup age reads msdb.dbo.backupset
```
The older path (by hand, then `dbabrain encrypt-secret`) **replaces** the whole store - never use it after `secret-set`.

Then prove it before trusting it:

```bash
dbabrain check-credentials                      # every target resolves to a real login
dbabrain common check-secret '{}'               # each stored login signs in on its server
dbabrain metrics collect --dry-run              # resolves targets and queries; connects to nothing
dbabrain metrics collect                        # collects once
dbabrain metrics summary-latest                 # reads the result back
```

## 5. Know the files before editing them

| File in `data/` | What it holds | Registrar |
| --- | --- | --- |
| `db_instances.json` | the inventory: one record per database or host, and per-server metric switches | `instance-add`, `instance-active`, `metric-toggle`, `metric-severity`, `metric-env`; `instance-remove` (refused while named) |
| `users.json` | logins per server (references only, no passwords) | `instance-add`, `remote-credential-add`; `credential-remove` (refused while named) |
| `encrypted_secret_text.json` | every secret, encrypted | `secret-set`, `instance-add`, `secret-remove` (one ref, with its value) |
| `app_commands.json` | which apps the daemon runs, and when | `app-command-set` |
| `metric_definitions.json` | the metrics, their SQL/commands and schedules (shipped; edit with care) | - |
| `sql_commands.json` / `sql_targets.json` | scheduled SQL: WHAT runs / WHERE and WHEN | `sql-command-add` / `sql-target-add` |
| `restore_config.json` | backups (`backups[]`) and restore drills (`restores[]`) | `backup-add`, `restore-add`, `entry-active` |
| `reports_config.json` | the scheduled reports, the inventory included (`rp_inventory_health`) | - (edit; `check-objects` after) |
| `bot_telegram.json` | which bot this node is: the ref of its token in the store, its id and username | `telegram use-bot` |
| `telegram_config.json`, `telegram_groups.json` | alerts on or off; which group gets which level | `group-level` |
| `store_config.json` | where results go: SQLite (default) or PostgreSQL | `db use-store` |
| `shared_config_objects.json` | **reference**: every config record, every `common` request and answer, and its own shape | read-only |

Ask the reference instead of guessing a field:

```bash
dbabrain common describe-object '{}'                                   # every object it describes
dbabrain common describe-object '{"object": "time_window"}'            # all fields of one
dbabrain common describe-object '{"object": "sql_target", "field": "output"}'
dbabrain common describe-object '{"object": "input_run_sql"}'           # a command's request
dbabrain common describe-object '{"object": "output_run_sql"}'          # and its answer
```

After ANY edit:

```bash
dbabrain common check-objects '{}'       # every record against the reference: missing / value / unknown
dbabrain common check-references '{}'    # every pointer (server_id, credential_name, ...) lands somewhere
```

Both exit 1 on a violation. `deprecated` and `unlisted` are notices, not failures.

**One name per concept** (since 0.22.0). Write these; the old spellings are still read, reported as
`deprecated`, and moved by `upgrade-config`:

| Concept | Write | Not |
| --- | --- | --- |
| a record is on or off (instance, backup, restore, SQL command and target, Telegram chat and person) | `active` | `enabled`, `status: "active"` |
| a feature switch inside a block (`metrics`, `telegram_config`, a `notify` rule) | `enabled` | - it stays |
| position in a list | `sort_order` | `ord`, `app_ord`, `menu_order` |
| the database to connect to | `database_name` | `database`, `db_name` |
| a restore's source -> target pairs | `database_mappings` | `databases` |
| a restore's machines, on the entry | `server_id`, `target_server_id` | `source.id`, `target.id` |
| a password, as a key into the encrypted store | `password_ref` | `password_env` (read as the same ref; for an SSH or host login never an environment variable) |
| a title shown to people | `display_name` | `sql_name`, an SLA's `name` |
| free text on a login | `note` | `notes` |
| environment | `environment` | `env` |
| SQL Server major version | `major_version` | `sqlserver_major_version` |

Requests to `dbabrain common` follow the same names (`database_name`, `sql_text`, `destination`,
`file_path`); every answer uses them - `describe-object '{"object": "output_<command>"}'` shows one.

## 6. Schedules - `time_window`

Every scheduled record carries one:

```json
"time_window": {"from_hour": 1, "to_hour": 5, "repeat_interval": 72000,
                "retry_interval": 3600, "timeout": 7200, "weekdays": [7]}
```

- `repeat_interval` (seconds) counts from the previous run's **start**: 72000 inside a few-hour window is ONCE A DAY
  (20 h on, the window is shut; 86400 drifts). `-1` = manual only (never scheduled). `0` = run once / as a service.
- `weekdays` is ISO: `1` Monday ... `7` Sunday. Absent = any day; `[]` = **never** on a schedule.
- **`weekdays` decides which day, `repeat_interval` still decides whether due.** A weekly job is
  `weekdays: [7]` with `repeat_interval: 72000` - not 604800, which drifts and skips whole weeks.
- An app command's interval is a **floor** under everything inside that app: a SQL task declaring
  60 s inside an app running every 300 s runs every ~300 s.

Explain a verdict instead of waiting for it - `due.json` holds the `time_window` and a `local_now`
such as `"2026-09-27T01:30:00+07:00"` (required, or only the interval is checked):

```bash
dbabrain common due-check "@due.json"
```

## 7. Run it on a schedule

```bash
export DBABRAIN_NODE_ROLE=worker          # see below
read -rsp 'Passphrase: ' DBABRAIN_SECRET_KEY; echo; export DBABRAIN_SECRET_KEY
dbabrain daemon --config config.json --once     # one pass of every due command, then exit
dbabrain daemon --config config.json            # stay up
```

**`DBABRAIN_NODE_ROLE`** (`master` when unset) decides which app commands run here: each has a
`node_role` - `master`, `worker` or `all`. `init` writes every command as `all`, so a single node
runs everything whatever its role. Once commands are split between nodes, a node whose role matches
none of them runs nothing and still looks like a healthy idle process - `self-status` lists what
this node schedules.

Nothing restarts the daemon if it stops: `dbabrain daemon --print-service` prints the systemd unit or the scheduled task that does, and
how to put it in place. A task made by hand ends the daemon after 72 hours, and its restart looks at no exit code.

Change an app's schedule with a command, not an editor:

```bash
dbabrain common app-command-set '{"app_code": "APP-METRICS", "time_window": {"repeat_interval": 120}}'
```

## 8. Ask it what is happening

| Question | Command |
| --- | --- |
| What is this installation, what does it schedule | `dbabrain common self-status '{"format":"txt"}'` (the bot's `/spbot_self_status` adds each app's last run) |
| Did every app run on time; which is failing or overdue | `dbabrain db --config config.json ops-status '{}'` |
| Is the store there, and how big | `dbabrain db --config config.json check --counts` |
| Which targets exist; is one up, each database really queryable (SQL Server, PostgreSQL, Oracle, MySQL) | `dbabrain common list-targets '{}'`; `dbabrain common db-status '{"server_id": "...", "depth": "database"}'` - a statement is run in each, not a state column read |
| Do the credentials authenticate | `dbabrain common check-secret '{}'` |
| Latest metric results | `dbabrain metrics summary-latest` |
| Which backups/restores are configured, on which days | `dbabrain backup-restore list-backups` / `list-restores` |
| Which SQL tasks exist and when they run | `dbabrain sql-tasks list-tasks --all` |
| What an SLA says | `dbabrain sla validate` |
| Is this node's key from dbabrain.dev valid; how long is left | `dbabrain key-status` |
| What happened on a past day - blocking, a regression, an outage (the store keeps what a server drops) | `dbabrain db store-query '{"sql": "SELECT ... FROM metric_results_all WHERE server_id = '...' AND collected_at >= '...'"}'` - every metric sample, live and archived; every stored moment is UTC (a `timestamptz` on PostgreSQL) and compares with `'2026-10-07T00:00:00Z'`; a flag is `TRUE`/`FALSE` (`on_disk = TRUE`, never `= 1`); `db store-schema '{}'` lists the tables |
| Was a session killed; did the instance restart, and when | `dbabrain common db-activity '{"server_id": "...", "view": "errorlog", "search": "killed"}'` (SQL Server, PostgreSQL, Oracle, MySQL; `log_number` 1-99 reads older logs on the first two) - a session gone from the samples may have been killed: read it before saying it "finished" |

Logs: `logs/` (`logs/errors.log` holds only errors) - read after the questions above, not instead.

## 9. What changes things - ask a person first

| Command | What it does |
| --- | --- |
| `dbabrain backup-restore restore-*`, `common restore-database` | **overwrites the target database**. Never against production without explicit instruction |
| `dbabrain common run-sql` / `run-cmd` | runs your SQL / shell command on a real target |
| `shrink-log`, `kill-spid`, `start-job`, `disable-job` | EMERGENCY operations; they ask for confirmation, and `authorize` exists for a caller that performs the step itself |
| `host-restart`, `host-service` | restarts a machine or its services |
| `host-updates` (`install`) | installs the OS updates a machine waits for; may restart services, may need a reboot |
| `rotate-password` | changes passwords on the server **and** in the store, every login its `match` names at once; it lists them and asks for confirmation (`dry_run` first) |
| `delete-file`, `delete-files`, `prune-backup-files`, `delete-verified-file`, `delete-empty-folder` | deletes backups |
| `sqlserver-apply-cu` | patches SQL Server |
| `dbabrain encrypt-secret` | **replaces** the secret store with `secrets/secret_text.json` |
| `dbabrain import-data '{"bundle": "...", "force": true}'` | replaces this root's configuration with a bundle |

A **restore drill** needs room: the copy plus the restored files, often twice the backup size, on
a host that may also carry the store. Size it before switching one on.

## 10. Scheduled SQL

```bash
dbabrain common sql-command-add "@command.json"   # WHAT: script(s) + engine; --help for the shape
dbabrain common sql-target-add  "@target.json"    # WHERE/WHEN: one server, database, schedule, output
dbabrain sql-tasks list-tasks --sql-id <id> --all
```

A task runs on `sqlserver` or `oracle` only. `sql_text` in the request writes the script for you.
One task on three servers is one command and three targets - `{target_server_id}` and
`{target_database}` in `input.args` are filled per target. Unknown request keys are refused by name.

- **No `database_name` on a SQL Server target means `master`.** The script's own `USE` moves from there.
- **`instance_name` must be an instance the server's record in `db_instances.json` has** (compared
  ignoring case). `sql-target-add` refuses one it does not have and names the ones it does.
- **The database is the server's to confirm**, not a list's: the task connects to it, and if it does
  not open the answer says why - it does not exist (with the name you probably meant), the login
  cannot open it, the login was refused, or the instance was not reached.
- **`autocommit: true` on the command for a script that manages its own transactions** - an engine
  that commits as it goes. Without it each file runs in one transaction, committed at the end, and
  the script's own `COMMIT`s are nested inside it.
- **A SQL Server warning is not a failure** (SQLSTATE `01xxx`, e.g. 8153 *Null value is eliminated by
  an aggregate*): the run is `done` at level `warning` and Telegram says *SQL task done with a
  warning*. Nothing after the warning could be read - not even an error - so a file run in one
  transaction is rolled back there instead, and the message says why.

## 11. Backups and restore drills

```bash
dbabrain backup-restore backup-add "@backup.json"
dbabrain backup-restore list-backups
dbabrain backup-restore backup --backup-id <id> --job <job> --force    # one run now
```

- One entry, several **jobs** (`full`, `diff`, `log`, ...) with their own `time_window`; `backup_dir` and
  `cleanup_retention` (**seconds**) on the entry - each field in one place, stated, no code default.
- A PostgreSQL full and incremental stay in **one** entry: the incremental chains onto its newest backup.
- The engine may run in a container (`DOCKER_CONTAINER`, the instance's `container_name`) or on the host.
- An Oracle RMAN entry states `oracle_rman_configure`: `apply` sets four lasting RMAN settings on the
  database, `skip` leaves its own. Look at `SHOW ALL` first where somebody else administers it.
- On a Linux host it states `backup_files_readable_by`: the least of `owner`, `group`, `everyone` that the copy needs.
- A restore names its machines as `server_id` (read from) and `target_server_id` (restored onto),
  both server_ids in `db_instances.json` - `check-references` fails one that names neither. A target
  nobody monitors is registered anyway, switched off: `instance-add` with `"active": false`.
- A SQL Server restore states `database_mappings` (`{source_database, target_database}`) or
  `"restore_all_databases": true`, and `overwrite_existing` - `false` never replaces a database that exists.
- **Every database a restore brings back gets `DBCC CHECKDB` afterwards** unless the entry says
  `"checkdb": false`. A failed check fails the run, reported as *restored and recovered, but the
  integrity check failed*, with SQL Server's message numbers. On a SQL Server container, Msg 1823 /
  7928 means the check could not create its snapshot on that volume.

## 12. Alerts and commands on Telegram (optional)

```bash
dbabrain common secret-set TELEGRAM_BOT_TOKEN      # asks for the token from @BotFather, not shown
dbabrain telegram use-bot --ref TELEGRAM_BOT_TOKEN
dbabrain telegram bot-info
```

Send the bot one message yourself and one in each group, then name their levels (`group-add --group-id <id> --level <level>` registers a group nobody has spoken in):

```bash
dbabrain telegram user-level --user "@you" --level 100      # quote @: PowerShell reads @x as splatting
dbabrain telegram group-level --group "<group title>" --level warning   # logging|warning|error|critical|sla|backup|restore|sql|control|test|ai_assist|mcp, or your own
dbabrain telegram route critical                            # which chat a level reaches
```

**One bot token, one poller.** Two nodes polling one token get HTTP 409 and send twice. A test
node gets its own bot. Message bodies cap at 4096 characters. The AI assistant answers in a group
given a level that `ai_assist.json` `telegram_chat` names (shipped empty, so no group: `group-level --level
ai_assist`, then `"telegram_chat": "ai_assist"`), to each person `users[]` lists `"active": true`, as their `mcp_user_id`.

## 13. Web console and reports

```bash
dbabrain webhost --config config.json bootstrap-admin          # the first account, admin: its password, printed once, changed at the first sign-in
dbabrain reports --config config.json use-base-url --this-node   # the daemon serves both (APP-WEBHOST); self-status prints the URLs
```

## 14. Results store

SQLite in `runtime/` by default. PostgreSQL: fill `data/store_config.json`'s `postgresql` block, then `dbabrain db use-store postgresql` and `db init`; nodes sharing one database need different schemas.

## 15. Moving or copying an estate

```bash
dbabrain export-data '{"bundle": "estate-bundle.json", "format": "txt"}'   # old machine: config + encrypted secrets
dbabrain import-data '{"bundle": "estate-bundle.json", "plan_only": true, "format": "txt"}'   # new root: what would change
dbabrain import-data '{"bundle": "estate-bundle.json", "force": true, "format": "txt"}'
```

Each takes one JSON object (the old `--plan` / `--force` / `--root` flags are refused by name). The bundle carries `store_config.json`: point the new node at its own store, and stop the old scheduler first.

## 16. When something is wrong

| Symptom | First thing to check |
| --- | --- |
| The daemon runs and nothing happens | `self-status` (what does this node schedule?), then `DBABRAIN_NODE_ROLE` against each command's `node_role` |
| Every SQL Server target fails with 4060 | `service_name` holds a database name (section 4) |
| A schedule runs at the wrong hour | the timezone (section 3) |
| A weekly job skips weeks | `repeat_interval` too long beside `weekdays` (section 6) |
| A field seems ignored | `check-objects`: `unknown` is a misspelling the parser drops silently; `deprecated` an old name `upgrade-config` moves (section 5) |
| A SQL task fails naming the instances a server has | the target's `instance_name` is not one of them (section 10) |
| A SQL task fails *database … does not exist … did you mean* | the target's `database_name` - use the server's spelling (section 10) |
| A SQL task is `done` with a warning | SQL Server sent a warning; nothing after it was read (section 10) |
| A restore says *restored and recovered, but the integrity check failed* | the data is there; `DBCC CHECKDB` failed (section 11) |
| A backup / restore run refused, *states no ...* | run `upgrade-config` (section 1), or state the field; on Oracle / PostgreSQL a hand-built request states its `timeout_seconds` |
| Password errors after a restore drill | the target now answers to the SOURCE's logins |
| Telegram 409 | a second poller on the same token |
| Every app that needs a password fails in its run | `DBABRAIN_SECRET_KEY` not set in the daemon's environment (the daemon itself keeps running) |
| Reports, alerts, backups stopped; the log says `skip_key` | the node's registration certificate: absent, expired, revoked, superseded, its admin not active, or not confirmed by dbabrain.dev within the window the certificate carries - the sentence says which (section 2) |

## Where the full documentation is

<https://github.com/tanthanhkaka01/dba-brain> - `docs/first_run.md` step by step, `docs/configuration.md` for every
file and field, `docs/architecture.md` for how the parts fit, one `docs/NN_*.md` per component. Every command answers `--help`.
