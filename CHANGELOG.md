# Changelog

What changed in each released version of DBA Brain, for someone deciding whether to upgrade: what
is different for them, and what they must do about it. The evidence behind a release - what was run,
and what is known not to work - is in its notes, [`docs/releases/vX.Y.Z.md`](./docs/releases/).

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html). From 0.40.0 a version is written
short: what to do on upgrade first, then a line or two per change.

This file keeps the last 4 released versions. Older ones, back to 0.1.0, are in
[`docs/releases/CHANGELOG_ARCHIVE.md`](./docs/releases/CHANGELOG_ARCHIVE.md).

## [Unreleased]

## [2.8.0] - 2026-12-24

### Upgrading

- **`/spbot_xlsx_to_table` and `create-table-from-xlsx` need `max_unpacked_mb`**, the megabytes a file may come to when it is read, and are
  refused by its name without it. `upgrade-config` writes the shipped 256 into the bot's command; a script of your own that calls
  `create-table-from-xlsx` states it in its request.
- **The shipped `docker-compose.yml` starts the daemon locked**: hand it the passphrase after every start of the container, a
  reboot included, with the line at the top of the file. It was shown on `daemon --key`, where `ps` and `docker inspect` read it.
- **`"sslmode": "disable"` of the PostgreSQL store is a plain connection now**, as it says: it took TLS wherever the server had it.
  A server that lets nobody in without TLS needs `prefer`, the default, or stronger.
- **`run-sql-script` over MCP needs level 80**, where it needed 50: a script of the engine's own client can start a command of the
  host, which is `run-cmd`, level 80. A person below it keeps `run-select` and `run-sql-write`; raise their level if they need scripts.
  A tool above its user's level gives that user nothing now; it refused every user of the node. `mcp user-list` names them.
- **`upgrade-config` writes one more number into `metric_definitions.json`**, `collection.collect_process_seconds`: until it has run no metric
  batch runs, naming it. `deploy-code` runs it with the code; after a `pip` upgrade, run it before the scheduler starts.
- **A Windows host whose `cmd_access` states `ssl` and `cert_validation` has its certificate checked by its backups and restores too**: one
  this node does not trust stops them. Before the upgrade, run any command on that host (`run-cmd`): it makes the same check.
- **A PostgreSQL metric of your own that reads a table by its bare name names the schema now** (`public.orders`): the connection of
  a metric looks for a bare name in `pg_catalog` alone. The shipped metrics need nothing. Three of them now say `public.<table>` in the
  item of a table there (`DATABASE_CONSTRAINT_HEALTH`, `DATABASE_KEY_EXHAUSTION`, `POSTGRES_AUTOVACUUM_ACTIVITY`), so its history starts anew.
- **`copy-schema` on MySQL leaves triggers out unless the request says `keep_definer_rights: true`**: a trigger runs with its definer's
  rights, and on the destination that is the login of the copy. The plan names each one.

### Added

- **How long the dated report pages are kept**: `dated_pages_retention_seconds` in `reports_config.json`, a day at least. Each page build
  removes what is older; the newest of each page stays, and nothing goes while a lockdown is on. Not stated, all are kept, as before.
- `backup_restore restore-stop --restore-id <id>` ends a running restore on the host it runs on and closes both its
  records, as `backup-stop` does a backup. What a step had started on the target is named, not ended.

### Changed

- **The console asks an admin and their password for what decides inside `restore_config.json` and a server's `metrics` block**: a
  backup's script, server, secrets, folders and retention, a restore's target and mappings, a collector's variables. These files are
  one record, and only its outermost field was compared, so an account of level 50 changed all of it.
- **The bot runs no free SQL on the node's own store or host below the admin level** (`/spbot_sql_to_xlsx`, `/spbot_sql_export`,
  `/spbot_xlsx_to_table`), as over MCP.
- `run-sql` without `commit` refuses a text that holds a `COMMIT`. It kept the change and answered `committed: false`.
- A variable handed to a script on a host must have a variable's name.
- A question of a bot command waits for its answer `question_timeout_seconds` (`telegram_config.json`, 3600 as shipped). A later
  answer runs nothing and says so; a question had no end, and a word typed months later was its answer.
- A node's own `data/mcp_tool_levels.json` states only the levels it raises. It had to restate the whole table, so a version that
  brought a tool refused every MCP call of the node. A whole table is still read.
- The texts of commands, errors, pages and stored rows no longer carry work-item numbers such as *(1.506)*. Rows already
  stored keep theirs.
- A connection to PostgreSQL, the store's or a target's, costs a sixth of the CPU it took (21.5 to 3.4 ms): each one read the
  machine's list of certificate authorities, to check no certificate. It is encrypted as before.
- The scheduler keeps the key it derives from the passphrase for as long as it holds the passphrase: it derived it again for each
  connection of each pass, 66 ms of CPU a time.
- A command run in the container image costs a half to a third of the CPU it took to start (`metrics collect` 278 to 132 ms): the image
  carries dbabrain's compiled bytecode, where every process compiled what it imported again.
- A run of the assistant's job that finds nobody wrote costs less than half the CPU it took: it no longer loads the package that reaches
  the model. A question is answered in the run that finds it, as before.
- The scheduler of a sealed node looks for pages and archived logs to seal with a tenth of the CPU: with 28,000 pages, a second every ten
  seconds, on the standby node too. What it seals has not changed.
- A collect pass plans with a third less CPU: it reads `metric_definitions.json` once, where it read it four times. What it plans has not changed.
- A scan of the SQL tasks with nothing due no longer reads each task's last result from the store, which is as large as the tasks make it:
  two reads of 31 MB a scan on one node, now of a few KB.
- A collect process goes on to the next pass by itself while metrics are due, with the processes it keeps, for the seconds the node states
  (60 as shipped): on a busy node each pass started the tool again and six processes with it. `job_runs` shows fewer, longer runs of `APP-METRICS`.
- An index usage page of tens of thousands of rows answers a click in a second: the largest took 28 seconds and 8 GB of the browser's
  memory, and takes 0.3 GB. Every row is in it as before, for the browser's search too.
- `backup.html` answers a click in a third of a second where it took 1.4: what an opened row says is drawn when it is opened, not for each of
  2,300 files before the page answers. A server's page too: a quarter of a second, from a half.
- A report page no longer carries the comments of its source: its template's, its script's and the site kit's. The library's licence stays.
- A build of the report pages costs a third less CPU, and a run of the SLA evaluation a seventh: the kit's stylesheets, a server's catalog rows
  and a metric's judgement are worked out once a build, and a run's reads go over one connection to PostgreSQL.
- The index usage pages are built when there is a new reading, once a night, or anything around it changed - not every half hour over the same
  one. `index-usage-report` run by hand always builds them.
- The fleet page is a third smaller on disk, where one is kept for every build: its data no longer carries the indentation of a source file.
- The web host sends a report page compressed, a tenth to a fifth of its size, and answers 304 for one the browser holds: on a sealed
  node every page and data file was sent whole at each open.
- A pass of the backup workflow with nothing to do costs a fraction of its CPU: what a repository's retention would delete
  is decided from the copies that can decide it, not from every copy of the server. What it deletes has not changed.
- `control rotate-passphrase` changes the passphrase on every worker node in one run (it was refused with more than one),
  and a run that stopped half way is finished by running the same command again.

### Fixed

- `send-file` to a host reached over WinRM answered that it had failed when the file was there: how the file took its name (`move-item`)
  was no word its own answer knew.
- `sre run-cmd-adhoc` with `runtime` was refused after it had been authorized: the field goes in the target's `profile`.
- A collect pass no longer replaces a `metric-batch` process after each batch that reached a host over SSH: a closed session left a thread for
  a tenth of a second, which was taken for a script still running. One that really is still ends its process.
- `copy-schema` works on SQL Server: every call failed at *Incorrect syntax near ','*, a plan too. A column of a type of your own is copied
  once the type is there. On every engine a copy that had been made answered that it failed, over the form of its own answer.
- `POSTGRES_STATEMENT_TOTALS` and `db-activity`'s `top_queries` find `pg_stat_statements` in whichever schema it was created.
- `table-info` answers for a PostgreSQL table that was never analyzed; its unknown number of rows failed the answer.
- `deploy --merge` and the pull of a worker's SQL files refuse a file name that Windows would write outside `assets/`, and pull nothing.
- A failed Oracle RMAN backup says RMAN's own error where it said *RMAN failed*, and an instance that answers nothing, on a host going down,
  is no longer called a wrong `ORACLE_SID`.
- An inline host login that states `passphrase` is refused and told the name that is read, `key_passphrase`. It was ignored.
- `/spbot_create_db_docker` no longer offers *SSH key file* for a new host: the command refuses every stored key, after the last question.
  A node's own `data/telegram_support_commands.json` offers it until the command is taken over from the shipped file.
- A node's own `data/mcp_tool_levels.json` no longer stops its backups, restores, SRE commands and reports: one that a new version left a
  tool short made the node's registration certificate read as invalid. It still refuses the MCP calls, naming what it lacks.
- A SQL Server backup that failed for one database is retried for that one: the retry took every database again, each `retry_interval`,
  until the one was mended. The others keep their own interval, a full taken for a differential no longer puts the full job's next run off,
  and a run you start yourself still takes all.
- A restore with `imp` imports the dump it copied: an export that finished during the copy was asked for in its place, and the restore refused.
- `run-sqlcmd` (MCP `run-sql-script`) on a Windows host over WinRM takes a batch with double quotes in it: `AS "one"` lost its quotes, and
  a quoted name with a space failed the batch.
- A SQL Server differential run backs up every database that has a full behind it: one that had none, such as a database created since the last
  full, stopped all of them. That one is still refused by name, and the run ends failed.
- On Windows, a broken connection while one database is backed up no longer ends the run for the databases after it.
- `host-restart`, `host-updates` and the SQL Server patch commands take their approved window as `start` and `end`; each ended in an internal
  error (`TypeError`) when one was stated. The two are read in the node's timezone.
- `sqlserver-verify-build` refuses a `registry_key` that is not an instance's own, as the precheck does.
- The report address without its closing slash (`/report_dba`) opens the landing page with links that work: on a node with sealed pages, or
  for a reader with the assistant's box, each of them led to a 404.
- `db.cli check` no longer gives one installation's sizes and dates as the reason an index is retired.
- A backup password holding a typographic quote no longer breaks a backup on Windows.
- `dbabrain common --help` lists every command, where it named two, and a command it does not have is answered with where the
  list is. The reference declares the three time limits `cmd_access` has always read.
- The Always On lab tool (`sre/data_folder/deploy_sqlserver_ag.py`) gives Ansible the user its input names, where it gave a
  fixed one, and never writes its answer over its input.
- `/spbot_create_db_docker` signs in to a new host with the SSH password typed in the chat; it looked the password up as a
  stored secret and failed. `sre create-db-docker --remote-password-env` reads the variable it names, as its help says.
- A restore onto a target whose record lacks what it runs with (`pg_data_dir`, `oracle_home`, the port ...) is refused by
  name before anything is copied, and a dry run says it. It was found out after the whole copy.
- On a Linux host a SQL Server database with a space in its name was never backed up; now it is. A list of databases that
  cannot be read fails the run, where it was *no database to back up*.
- A backup, restore or offload whose process died is closed in both its records, its entry still configured or not, and a
  restore started by hand is no longer refused by its own dead run. `backup` and `offload --dry-run` close nothing.
- `control rotate-passphrase` failed on a sealed worker at the worker's own secret store, with the runtime store and the
  master already on the new passphrase and the container stopped.

### Security

- **The lab playbooks and the MySQL recovery script show no password on a node**, where `ps` read them, and refuse the ones that
  ship (`ChangeMe_...`). The key of the SQL Server mirroring certificate no longer stays where Ansible runs: after an earlier run of
  `sqlserver-ag.yml`, remove `/tmp/db-sre-mssql-cert` on the bastion.
- **A password typed to the bot is kept nowhere.** It stayed in the state of the run, and `/spbot_list_my_commands` sent it
  back into the chat; one given in the command's own line was neither masked nor deleted. `telegram mask-stored-secrets` counts
  what a node's store still holds of them, and masks it with `--apply`. Change a password that was typed.
- **A lab made with `/spbot_create_db_docker` sees its own backup folder**, `<mount>/<lab>`, and no longer the host's, where other
  labs keep their backups and restores stage theirs. A lab made before keeps its mount until it is recreated.
- ***recreate* in a chat takes down only a lab this node has a record of on that host.** Any folder of that name was, with its data.
- **`copy-schema` no longer runs what the source's owner wrote as its own login.** A SQL Server type with a statement for a name
  was run on the destination; on PostgreSQL and Oracle a function or a package of the schema, named as one of the server's, was run at the
  source, by a plan too. Each made its author an administrator.
- **A function or an operator somebody made in `public` is no longer run by the tool's own SQL on PostgreSQL**: a metric,
  `object-source`, `table-info`, the question a restore asks the cluster it restored, a backup script. PostgreSQL 14 and before lets every
  login make one there. SQL of yours - `run-sql`, a SQL task, a query over MCP - reads by its login's path as before.
- **A copied routine does not run as the login of the copy.** `copy-schema` gives a SQL Server module with `EXECUTE AS`, a
  `SECURITY DEFINER` function of PostgreSQL and a view or routine of MySQL its caller's rights, names each in the plan, and keeps them with
  `keep_definer_rights: true`.
- **The MySQL, PostgreSQL and SQL Server lab playbooks hand their passwords on as text**: one with a quote in it had its rest run as
  SQL by the engine's administrator. The SQL no longer stands in the node's process list, nor PostgreSQL's passwords in the output.
- **Registering a host's login again (`remote-credential-add` with `replace`) keeps what the request does not name**: it dropped
  `cert_validation`, `winrm_auth`, `smb_min_protocol`, the time limits, the port and the address without a word. The answer lists
  each value it replaced, `replaced_fields`.
- **A lab's version and folders are held to their own form** (an image tag, an absolute folder): one with a line break in it added
  lines of its own to the lab's compose file, a privileged container among them.
- **A small workbook can no longer take the node's memory**: 100 KB sent to `/spbot_xlsx_to_table` unpacked to hundreds of MB, and
  1 KB with one cell far to the right took as much. What a file comes to is held to `max_unpacked_mb` before it is read.
- **A first full `deploy` to a host uploads into folders that are already closed** (`data/`, `runtime/`, `logs/`, 750). They were
  closed as its last step, and any login of the host could copy the SSH keys and the secret store until then.
- **`/spbot_create_db_docker` sends or replaces no stored password but the lab's own.** It put any login the node holds, or the
  passphrase of its secret store, on the machine the asker named. The node's own runtime store is refused to *recreate*.
- **The Always On lab tool and its playbook hand the sudo and SA passwords on as text**: one with a quote in it had its rest run as
  a command. Its last step signs in with the `mssql_sa_password` the lab was installed with, where it had a fixed one.
- **The passphrase of a sealed SSH key no longer stands in the evidence file of a host operation**, nor in the dry run of
  `run-cmd-adhoc` and `run-filled`. Look for `key_passphrase` in the evidence an earlier version wrote for a host reached with a sealed key.
- **A backup and a restore over WinRM check the host's certificate when its `cmd_access` says `cert_validation`**, and sign in as
  `winrm_auth` says: they carried `ssl` alone. Both fields are declared now, where a record that stated one was called wrong.
- **What a deploy carries, a new lab's `.env` and a backup's pid file are closed to the other logins of a Linux host** from the start.
  `backup-stop` ends no process out of a pid folder that is somebody else's, and says so.
- **`move-db-docker` keeps its bundle, the database and its password in it, from every other login of both hosts**, and removes it
  after a move that failed too. A `stage_dir` of your own must now be the SSH login's with mode 700; `/tmp`, the default, needs nothing.
- **A restore replays an instance's logins and jobs only from a bundle this node signed.** One read from a repository or a server
  that was carried before this version is refused, the databases restored all the same: run `export-instance-bundle --backup-id <id>` for
  each entry with `server_metadata.repository_path`, or let its next full backup carry a signed one.
- **An Oracle restore no longer puts the backup's passphrase, or the keystore's password, on a command line of the target, nor
  leaves it in `/tmp`.** Remove `/tmp/dbabrain_restore.rman` and `.sql` from targets an earlier version restored an encrypted backup onto.
- **The bot asks again whether a person may run a command once its last question is answered.** Somebody taken off the bot, or
  put on a lower level, could still finish a command they had begun before.
- **A SQL Server backup of all databases no longer runs what a database's name says.** Whoever may create a database
  could act as the login that takes the backup. A name that cannot be a folder is refused by name, the others are backed up.

## [2.7.0] - 2026-12-23

### Upgrading

- **`run-select` takes one statement that starts with SELECT**: DECLARE lines and WITH queries, which passed before, are
  refused, and its `define` and `prelude` fields are gone. Write a subquery in FROM and the value itself.
- `dbabrain common upgrade-config` adds `unsigned_tools` and `signed_call_seconds` to `mcp_tools.json`; until it has run
  the node refuses every MCP call.
- It writes `accepted_accounts`, `service_skid` and `tools_listed` into the same file, as shipped: no list of accounts, no one
  service named, and each user shown the tools they may call.
- It writes `notice_level` there too: the notify level whose Telegram chat hears a change of the MCP users. `critical` as
  shipped, where it was fixed until now; name another level to give them a group of their own.
- **An MCP `database_name` is one line, `secret_prefix` a name, `installer` an `.exe` on the host's own drive**, and below admin
  a metadata bundle goes to its own server's folder; anything else is refused by name.
- The same command (step `batch-workers`) writes `batch_workers`, `batch_worker_max_batches` and
  `batch_worker_leave_seconds` into `metric_definitions.json`; until it has run no metric batch runs, naming them.
- The same command (step `scheduler-lease`) writes `scheduler_lease` into `store_config.json` and `on_standby`,
  `beside_another_node` into `app_commands.json`; until it has run the daemon starts nothing, naming them.
- The same command (steps `backup-evidence`, `report-texts`) writes what a backup verdict rests on into
  `backup_policy.json` and takes the pages' own disk latency limits out of `reports_config.json`; until it has run the
  pages and the SLA stop, naming the field.

- **An MCP call is held to its request at every depth**: a misspelt key or a wrong type inside `source`, `files`,
  `time_window` ... is refused by its path, where it was ignored. `confirm` takes `"yes"` alone, and a field no code read
  is gone from 14 operations ([16](./docs/16_mcp_app.md)).
- **Four MCP tools are gone**: `run-metric-batch`, `fetch-file`, `pack-files`, `load-table`. A user or role whose grants name
  one, or a `data/mcp_tool_levels.json` that does, is refused with the whole set: take the name out before upgrading.
  Their commands stay (`dbabrain common metric-batch`, `fetch-file`, `pack-files`, `create-table-from-xlsx`).
- **Below the admin level an MCP call names a file of the node only under `runtime/output/` or
  `runtime/instance_bundles/`** (`sql_file`, `output_path`, `local_path` ...), and no caller names a secret file.
- **The console asks an admin and their password for more**: any change to the MCP's, the bot's, the chats', the
  assistant's and the SRE settings, a server's address or login, where a SQL task runs, a backup or restore entry's copy,
  target and retention; and for retiring a record of a permission file ([12](./docs/12_webhost_app.md)).
- The same command (step `backup-evidence`) writes `never_drilled_status` into `restore_drill_policy.json`, without which the
  SLA and the backup pages name it and stop, and takes `backup_exempt_databases` out of `reports_config.json`: which
  databases need no backup is `backup_policy.json`'s to say. A restore entry's `tier` no longer sets a deadline.

- **A SQL target runs with the login it names, and no other**: `upgrade-config` writes on each target the login it ran with.
  A target whose instance has no login, or is one of two on its server, is a conflict it names: set `credential_name` there.
  `sql-target-add` and `add-sql` refuse a request that names none.
- **A restore entry that replays SQL Server Agent jobs states `agent_jobs_enabled`** in its `server_metadata` (`false` for a
  drill). `upgrade-config` does not write it, and until it is there the restore is refused before anything is copied, naming it ([08](./docs/08_backup_restore_app.md)).
- **No MCP request names a login**: `credential_name` is refused by every tool but those that register one or say which one a
  record uses. A server is reached by its own `default_credential_name`; to keep people to reading, store a login that can only read.
- **A report page asks the console level of its reader** (`min_level_view`), and the sign-in form carries a token: a script that
  signs in opens the page first and sends `csrf` and the cookie back.
- **A point in time states its offset** (`YYYY-MM-DD HH:MM:SS +HH:MM`, `+00:00` for UTC), or the restore is refused, on every engine:
  without one a SQL Server restore took it as UTC, hours from what was meant ([08](./docs/08_backup_restore_app.md)).
- **A point in time later than the newest backup is refused**, where it restored to the end with a warning. To restore the
  newest, leave the moment out.
- **The AI assistant's tools run as the MCP user of the person who asks**: after `upgrade-config`, set `mcp_user_id` on each
  `users[]` entry of `ai_assist.json`, list console accounts in `web_users[]`, and set `local_user_id` in `mcp_tools.json` for
  `ai-ask`; until then they are answered without tools, told why ([07](./docs/07_telegram_app.md)). `store_admin_level` is gone.

### Added

- **A node belongs to one service of dbabrain.dev**: everything it is sent is read by the key and the address its link was
  signed with; `accepted_accounts` names the only accounts it answers, `service_skid` the one service it may be linked at, and
  `register` takes `replaces_admin` when it changes hands ([16](./docs/16_mcp_app.md)).
- `tools_listed` `all` in `mcp_tools.json`: a user of level 0 with no grant is shown every tool and runs none.
- **MCP calls signed by their person** (`security_level` `signed`): a call that changes something runs only with the
  person's own ed25519 key, which dbabrain.dev never holds ([16](./docs/16_mcp_app.md)). `account` stays the shipped level.
- **Two nodes on one store, one of them scheduling**: the daemon takes a lease in the store, a second node stands by and
  takes over when the first stops, and `deploy-code` moves the lease before it stops a node
  ([03](./docs/03_app_command_daemon.md)).
- **`control deploy-code --rolling` upgrades the two nodes of a host with no stop**: the standby first, checked before the
  lease moves to it, then the other. No run is cut; a check not met stops it, and run again it goes on. The node
  replaced takes the configuration in force from the other ([11](./docs/11_control_app.md)).
- **One address in front of two nodes**: `control proxy-compose` writes an HAProxy that follows the lease; the console
  answers `/health`, and counts a login behind the proxy by the person's own address (`web.proxy_address`,
  [12](./docs/12_webhost_app.md)).
- `dbabrain mcp invite --user ID --email EMAIL`: the link opens for that email only. Without `--email` whoever opens it
  first is tied to the user, as before.
- **A program that crashes is an alert** (`OS_EVENTLOG_CRITICAL` `signal:app_crash`, Windows and Linux): WARNING from one
  crash in the hour, CRITICAL from ten, with the program named - a service or not ([04](./docs/04_metrics_engine.md)).
- **A finding can be called a standing debt** (`page_rules.standing_debt` in `reports_config.json`): listed, scored, in one card,
  and no more than a warning to a server's verdict; an SLA policy says it with `report_only`. None is, as shipped.
- **A level report need not repeat what stands still**: `repeat_after_seconds` in its `reports_config.json` entry; a finding that
  got worse, or cleared and came back, is told at once. Not stated as shipped: every collection is told, as before.
- `sql_settings` `agent_not_automatic_is_down` of `DATABASE_STATUS`: 0 grades a stopped SQL Agent whose start type is Manual
  or Disabled OK, for the estate or for one server. Shipped at 1, CRITICAL as before.
- **File placement goes by the best copy of each kind of backup**: CRITICAL only where every copy of the FULL, DIFF or LOG is on
  the data's drive; WARNING *not read* where the other copy went to backup software, whose files SQL Server cannot place.
- **The pages count a finding once**: a row that sums up others is not one more (`report_policy.summary_items`, written by
  `upgrade-config` step `report-texts`), and the checks of a server that could not be read are one warning naming each.
- An AUTO_CLOSE database read while it opens is no longer CRITICAL; a volume of SQL Server on Linux is named by the folder of its
  files; `MEMORY_PRESSURE_HISTORY` says when a resource pool raised the events (`raised_by_pool`).

### Changed

- **A collect pass keeps a few `metric-batch` processes and hands them its batches**, instead of starting one for each
  ([04](./docs/04_metrics_engine.md)). What a batch answers, its deadline and its messages are the same.
- **The backup pages read a server's files, their copies and their chains once**, not once per file: a build takes less
  of the store's CPU and shows the same ([06](./docs/06_reports_app.md)).
- **The server pages read the store's history once for every server**, not once per server, and a page is replaced whole:
  a build is minutes shorter, and no reader meets half a page ([06](./docs/06_reports_app.md)).
- **A pass of the backups or the SQL tasks with nothing due costs a fraction of what it did**: it reads the configuration once,
  not once per notify rule, and scans its entries over one connection to a PostgreSQL store, not one per question.
- **A clean restart somebody asked for, on a dev, test or lab server, is one folded line on the inventory**, no longer the red
  block (`restart_notice_quiet_environments` in `reports_config.json`, written by `upgrade-config`); its alert is unchanged.
- **The reports' landing page has a card for each report** with what that report says of itself, and the SLA's says what moved
  since the run before.
- **The daily logging report names the servers and metrics that made the day's critical samples**, what is new and what is gone;
  the list of every metric's cadence is a line an engine.

### Fixed

- **A restore that worked is recorded done**: its answer named the last file of the chain, which its declaration did not take, and
  the run was recorded as an error ([08](./docs/08_backup_restore_app.md)).
- **An MCP user below the admin level no longer reaches the node's own files** through a request that names another
  server ([16](./docs/16_mcp_app.md)). Upgrade a node that has such users.
- **A console account below the admin level no longer changes where the bot's token or a stored login is sent**
  ([12](./docs/12_webhost_app.md)).
- `pack-files` as zip gives its `include` to `find` as one word, as tar did; before, the host's shell read it.
- **The console's *Retire this record* button retires**: it stood inside the record's own form, and a browser saved the
  record instead.
- **Every field of the MCP tools says what it holds**, inside every object and list too, and the schema a client is
  sent is the one its call is held to ([16](./docs/16_mcp_app.md)).
- **A `severity_map` lowers alerts again**: 2.6.0's warning / critical messages, backup health report and restart
  block ignored every map of `db_instances.json` and told each row at its grade.
- **A backup card says what is true of a server dbabrain backs up and offloads** ([06](./docs/06_reports_app.md)): judged
  by the backup catalog, in minutes, and a copy that failed is CRITICAL. The pages, the SLA and Telegram say the same.
- **A server or database `backup_policy.json` asks no backup of reads *not required*** on the pages, the SLA and the daily
  report, where it read as compliant and its raw age kept the server red ([06](./docs/06_reports_app.md)).
- **A damaged backup file is judged by the restore's own chain** on the server and fleet pages: a log that held no change
  was CRITICAL as *has no LSN in the catalog*. A damaged-file read that fails stops the page ([06](./docs/06_reports_app.md)).
- **A process one version behind the store no longer rebuilds its schema**, and an id sequence is never moved back: beside a
  newer tree on the same store, writes failed with *duplicate key value violates unique constraint* ([01](./docs/01_runtime_store.md)).
- **A backup recorded late from its receipt verifies, and reaches the repository**: its files read as *changed after it was
  signed*. A run carried on by a later pass knows the server's instance bundle ([08](./docs/08_backup_restore_app.md)).
- A database's size chart is one line in the order of time: the daily figure was drawn before the files' own.
- **File placement is OK when the copies are off the host**; one slow sample of a disk is a WARNING, two running are
  CRITICAL ([04](./docs/04_metrics_engine.md)).
- **`read-store` answers a query whose column is a time span** (an INTERVAL): it ran and its answer was refused.
  `run-select` says one as PostgreSQL prints it, `-03:00:00` and not `-1 day, 21:00:00`.
- **Oracle and PostgreSQL backups are judged by the backup catalog, as SQL Server's are**: an Oracle 8i exported every
  night read *unknown* and the SLA had no data. An export counts where it is the only backup. Run `upgrade-config` (step
  `backup-evidence`), and take `BACKUP_LAST_RESULT` off an 8i record's `metric_overrides` where it is switched off.
- **The backup page says which databases nobody backs up**, by name, on every server a backup is read or held of: it called
  its own entries *complete* and named no other. One verdict and one count - the backup policy's - on the server page,
  the fleet page, the backup page, the restore page and in the SLA.
- **Whether a restore is proven is one rule** ([09](./docs/09_sla_slo_compliance_app.md)): the server's SLA tier or
  `restore_drill_policy.json`, on the backup page, the restore page and in the SLA. Drills that all failed read *never restored*
  with the reason, no longer *not drilled yet*; a proof outlives the file it was made from; `backup_restore_history` is not read.
- **The daily backup report says the state now**, on every engine: a line per server outside its policy, the restores not
  proven, the backup jobs that failed. It showed the worst of seven days as today's and counted only backups that happened.
- **A server's verdict counts the databases outside the backup policy**, on its page and the fleet's, and a backup's age has
  one limit: the policy's, not the collector's 24 hours. Where every critical finding is silenced the pages say so.
- **The restore page's RTO**: a restore's time lies within the range printed beside it and counts its copy again, each server is
  held to its own tier's objective, and the servers dbabrain does not back up are one table, not empty cards.
- **The *Index usage* menu opens a list of the index reports** (`index-usage.html`), each with when it was read; it opened one
  server's, however old. Counters that reach back too short print no number of indexes to drop.
- **A restore uses one chain for the copy and for the restore**, on the three engines: a SQL Server point in time could copy the
  right files and leave a differential out. A restore whose process is gone is closed and said ([08](./docs/08_backup_restore_app.md)).
- **What an RMAN run wrote before it died is catalogued by the next run**, and only a file a restore applied carries its result.
- **A PostgreSQL restore waits for a busy host**, starts on a target with no data directory yet and leaves no plain WAL behind.
- **A node that runs only `dbabrain mcp connect` stays registered**: it asks for its confirmation itself.
- Whoever takes an invitation can call at once. Reading a restore's plan sends no alert.
- **`control rotate-passphrase` is refused where `config.json` names more than one worker node**: it re-keyed the shared store
  under a node that kept the old passphrase ([11](./docs/11_control_app.md)).
- **`add-sql` requires `credential_name`**, as `sql-target-add` does: it wrote a target that could never run ([05](./docs/05_sql_task_runner.md)).
- **`verify-backup-files` exits 1 for a damaged file too** ([08](./docs/08_backup_restore_app.md)). `build-image` asks for the worker's
  compose file before it builds, and `init` prints the registration's steps in the order that works.
- A backup job SLO no longer passes on a server that has no backup job: `not_applicable_values` in an SLA policy. The backup RPO
  and restore drill results store the share that is within policy, not 0. The *no LOG backup requirement* card gives the reason.

### Security

- **A name in a request is never a command** (an independent review): a database's name that became a line of sqlplus's script or
  another machine's connection string, a prefix that became T-SQL a restore ran, a private key copied under another name and
  read, a bundle's file list that wrote outside its folder.
- `run-select` and `read-store` read a statement by the quotes and comments of its engine: a write, or a closed table,
  hidden behind another engine's quoting is refused. On PostgreSQL each statement is sent by the protocol that takes
  one, so the server refuses a second.
- `read-query-plan` refuses a second statement on PostgreSQL and MySQL, after a GO line or behind quotes: it ran.
- An invitation to a node, opened by a person who reaches another one, warns and moves them only on their own yes.
- dbabrain.dev links a node by its dbabrain key only: `mcp connect` of 2.1.0 or earlier, which asked for a code, is
  answered with the upgrade to make.
- `read-file` refuses private SSH keys, password files and key files on any host. Below the admin level no secret file is hashed or
  listed, a restore's plan needs both its servers, and `check-config` signs in only to the servers the person reaches.
- A file's name on a Windows host is never a command, whatever quote it holds, in the archive and in the checksum.
- Every MCP answer that may carry a server's words says so (`untrusted`), a failure too. Reports are not shown in a frame, and a call
  sent again after a restart does not run twice.

## [2.6.0] - 2026-12-20

### Upgrading

- **The backup catalog's facts are now signed with the node's data key** (catalog schema 27). After the upgrade, run
  `dbabrain backup-restore catalog-sign-existing '{"by": "<admin>"}'`, read what it would refuse, then again with
  `"apply": true` - once per node. Until it has run, every backup and restore command is refused, naming it.
- On PostgreSQL the start stops for `db widen-catalog-check --name mcp_user_keys_ended_why_check --apply` (store
  schema 12); `db store-steps` lists it.
- `dbabrain common upgrade-config` (step `stated-ai-assist`) takes the Telegram assistant's retired tool fields out
  of the node's file.
- **MCP (ORD 568): a tie is held to its apps by client_id (store schema 13; `dbabrain mcp client-allow` adds one), and
  a key must be signed in through a host of `redirect_hosts` in `mcp_tools.json`. Deploy the Worker first; set
  `redirect_host_required` false until users sign in again, and add `localhost` for Claude Code ([16](./docs/16_mcp_app.md)).**
- **Reports, backup / restore, SRE and the assistant now need the node's registration certificate**, not the key.
  Get a key (`dbabrain key-request {"server": "https://mcp.dbabrain.dev", ...}`), then `dbabrain mcp connect
  --relink` and `dbabrain mcp register` with the node's first admin. Key and certificate each last 14 days: renew both.
- `key-request` states dbabrain.dev's address (`server`): there is no default, and the key must name that address.
- A local MCP call (`dbabrain mcp serve`) runs as `local_user_id` of `mcp_tools.json`, an admin user: set it.
- `dbabrain mcp contact-set` is gone: how long a node may go without reaching dbabrain.dev is signed into its
  certificate.
- The backup catalog moves to schema 21. On PostgreSQL the start stops and names two steps, each run once with
  `--apply`: `db widen-catalog-check --name catalog_corrections_column_name_check`, then
  `--name catalog_corrections_old_value_not_null`.
- The backup catalog moves to schema 23 by adding six tables, and the start writes the shipped step lists into
  them: no step to take. A newer version's lists are written over the store's, naming each edit they replace.
- Every backup job states its `level` (`full`, `diff` or `log`), which picks its list of steps. Run
  `dbabrain common upgrade-config` (step `backup-level`) before starting: it writes each level from the job's
  `BACKUP_LEVEL` or script and names a job it cannot tell. A job without a level is left out and backs up nothing.
- Which metric is on which health tile of the server page is now `health_areas` in `reports_config.json`. Run
  `dbabrain common upgrade-config` (step `report-texts`): it writes the shipped table; without one the page stops.
- The report pages' time windows, thresholds and row limits are now `page_rules` in `reports_config.json`. The same
  step writes the shipped ones; a page built without them stops and names the step.
- The store moves to schema 10 by adding columns only. A start that finds a table or constraint of an older shape
  stops and names the step to take; it no longer rebuilds or drops anything itself.
- Each `db_instances.json` field says, per engine, whether it is required (`describe-object db_instance`, `required_by`):
  `instance-add` refuses an active record with a gap and `check-objects` counts it. Fill the gaps it names; switch off
  (`active: false`) a machine that is gone. Oracle on the host states `oracle_home`, PostgreSQL `pg_data_dir`.
- Every backup entry states `late_hash_window_seconds` (`upgrade-config`, step `stated-integrity`, writes 1500; 0
  never hashes late): an entry without it is left out of its file.
- Every backup entry states `unrecorded_recover_window_seconds` (step `stated-integrity` writes 86400), never below
  `late_hash_window_seconds`: an entry without it is left out of its file.
- Run `dbabrain common upgrade-config` (step `instance-facts`): a restore entry's `env.ORACLE_HOME`, `ORACLE_SID`,
  `PGDATA`, `PG_BIN_DIR` and `PGPORT` move onto its target instance, where a restore now reads them; an entry
  still stating one is refused in its run.
- A restore reads only the backups the catalog gives a position: one catalogued before 2.1.0 is left out and named;
  fill it with `backup_restore catalog-chain-coordinates --backup-id <id> --apply` to restore from it. Every plan
  says the moments the valid backups restore to; a point in time outside them is refused, saying that range.
- An Oracle or PostgreSQL source installed on a Linux host itself (no `container_name`) is backed up; Oracle's RMAN
  runs with its instance's `oracle_home`, which that record must state.
- Every Oracle RMAN entry states `oracle_rman_compression` (`basic` or `none`); `upgrade-config` writes `none`.
  `basic` writes compressed backup sets; the first compressed runs may raise the size-anomaly warning once.
- A RAC database's archived logs are backed up one per set with their redo thread, and a restore walks every
  thread. An Oracle installed on its host has its RMAN chain recorded there.
- An SLA policy can be graded from the runs of SQL tasks (`sli_source: "sql_runs"`, `sql_codes`,
  `server_ids`): done is good, error bad, by runs or by minutes, with tiers and burn rate like any objective.
- No backup or restore verdict is read off text: an archivelog run is judged by RMAN first, a duplicate by the
  database it leaves, a failed stop `sqlcmd` says so; a check or a ransom-marker listing not run is said as such.
- Every backup and restore answer is its declared object, the items of its lists included: a backup file's
  `encrypted` is `true` / `false` (was `1` / `0`), a PostgreSQL restore's `port` a number, an Oracle dry run's
  `steps` objects like a run's (`{"step": ...}`).
- A field says one fact: `"active": "false"` is off; `target_held`, a dry run's moment (`point_in_time: null,
  latest: true`), a plan's `level: null`, `proven_at`, a cleanup's `ran` / `reason` and `with_recovery` are typed
  values, no longer a sentence, a label or `1` / `0`.
- A prune's answer is declared whole: `prune-backup-files`' `windows`, `level_cutoffs` and each judged file,
  `prune-backups`' summary and each entry's line; an entry whose engine only reports says `report_only: true`
  and its `reason` (`report_only` held the sentence).
- `prepare-staging`'s `chain` is declared key by key (`input_staging_chain`); a key no parser reads is named.
- A backup file whose run could not hash it (`hash_failed`) is hashed by the next scrub when it is still the
  file its run wrote, then offloaded and encrypted; it was never offloaded, and the scrub called it changed
  (CRITICAL). Catalog schema 18 adds `checksum_taken_late_at`. The scrub's answer is declared.
- A late hash is taken only within the entry's `late_hash_window_seconds`; the row keeps how late
  (`checksum_late_gap_seconds`, catalog schema 19). Past it the file is deleted at its source unproven, never
  offloaded or restored, and the run naming its stand-in is a WARNING (`metadata.scrub.discarded_count`).
- One backup entry that cannot be read stops only itself: it is kept out with its reason, the other entries
  load and run; a pass says it once per reason (`backup_restore.entry_refused.<backup_id>`) and again when it
  loads; `list-backups` names it. It was refused for the whole file, which stopped every backup.
- One restore entry that cannot be read stops only itself, active or not, the same way
  (`backup_restore.restore_entry_refused.<restore_id>`). `backup_restore check-entries` says which and why.
- Run `upgrade-config` first. Each configuration record is read through its strict model: one that breaks it (an older
  spelling, a count as text) is left out and named on stderr, the others load; `deploy` refuses a file that would lose an
  active record. A restore entry states `server_id`, `target_server_id`, `db_type`, `script` and `backup_dir`.
- A backup script's receipt is JSON lines: `{"backup_file": ...}` per file and a last `{"result": ...}`, each
  checked against its declaration (a broken line fails the run). Scripts copied out of the package before this
  version print the old `FILE` / `RESULT=ok` text, which is no longer read: use the shipped scripts.
- A backup stop says each step as a JSON line (`{"stop_step": ...}`) and `backup-stop` answers `problems`: a
  line that breaks its declaration leaves the run not stopped.
- A restore script says each phase and its end as JSON lines; a failed restore's error opens with the phase it
  stopped in, and the result carries what verify read, typed.
- `add-sql` and `sql-target-add` answer `output` as the block written (`{"format": ...}`), not the format word.
- `restore-by-id` names a copy-only run's copy `transferred`, as a restore does (it was `transfer`); a copy
  decrypted from the repository says `copy_mode`, no longer `transfer`, `files_decrypted` or `bytes`.
- `catalog-correct` holds its request to its declaration before the store is opened: a wrong field is refused
  by name (a `reason` or `by` left empty too), and nothing is written.
- A backup run's `adopted` and `chain_coordinates` keep one shape when they fail: the counts at 0 with an
  `error`, never a lone `error`.
- A backup run's `metadata.scrub` says its counts as `mismatch_count`, `missing_count`, `pruned_count`,
  `unreadable_count`, `unhashed_count` and `hashed_late_count` (the names of the scrub's own lists before).
- A scheduled restore's run row keeps the restore's answer as `outcome`, an object (`null` when it failed); its
  `stdout_tail`, that answer as text cut at an excerpt's length, is gone.
- A backup run records its retention in one form, `{default_seconds, uniform, by_type}`, each window seconds or
  `null` for keep; the pages read runs recorded before it as well.
- An Oracle run records its RMAN chain in one form, `{pieces, error, clock_offset_minutes, recorded_at}`, whether
  the source answered or not; a restore from the repository reads runs recorded before it as well.
- pydantic is a dependency: every object of the shared config is a strict model (`dbabrain.lib.models`), refusing
  a value of another type or an undeclared key by name.
- A `common.cli` request is held to its command's model: an undeclared key or an older spelling (`run-sql`'s `sql`,
  `database`) is refused by name, no longer read or only logged. A success that breaks its answer model fails.
- A backup or restore step whose answer breaks its declared object fails as `internal` in the run itself, naming
  the step and every field.
- The repository folder check allows the server's instance bundle from the jobs its pass loaded: a
  configuration reloaded mid-check, and refused, failed a clean folder on its own two bundle files.
- A PostgreSQL restore reads whether recovery ended from a JSON object the query builds (declared as
  `output_postgresql_recovery`), not a bare `f` / `t`: a WARNING on connecting (a collation version mismatch)
  made finished restores wait out their timeout.
- An Oracle backup's first pieces keep their SCNs when VALIDATE runs long: the SCN window was measured before
  VALIDATE and slid past them.
- An Oracle on its host has its RMAN chain recorded: the query reached `export` instead of RMAN and hung the
  run; every RMAN / sqlplus query on the source is now bounded.
- An Oracle level 0 / 1 rolls forward from its read-write datafiles: PDB$SEED and READ ONLY tablespaces no longer
  set its checkpoint, which left a CDB's level 0 with no archived-log chain.
- A backup run that died (`TIMEOUT`: a restart mid-run) has the files it wrote catalogued by its entry's next run,
  with their LSN / SCN / WAL position - its chain is no longer left with a hole.
- `sql-target-add` and `add-sql` write only the Telegram chats a request names: a run log or failure alert switched
  on with none is not sent, and the answer's `warnings` says so. Name `logging_chat` / `error_chat` to have them sent.
- `dbabrain mcp connect` links with the node's own dbabrain key - no browser, nothing more to approve after
  `key-request` - and answers only requests dbabrain.dev signed for this node and its account. Upgrade the node
  after dbabrain.dev serves the new connector; a node linked before keeps its link.
- A target without `major_version` no longer runs the metrics whose SQL differs by version - each says what to state.
  `list-targets` names a target's switch `active` (it said `enabled`).
- Run `dbabrain common upgrade-config` (step `reports-async`): the reports app becomes `async`, three passes at most,
  so building the inventory pages no longer holds the CRITICAL / WARNING alerts; each pass claims the report it builds.
- Over MCP a restore runs its configured entry, as the schedule does: `run-restore` `entry` (`restore_id`,
  `dry_run`, `point_in_time`); `check-instance` `restore` is that entry's plan. The restore steps one by one
  (full / diff / log / key / metadata) are no longer MCP operations; the CLI keeps them.
- An SMB restore entry (`source.backup_share`) is not run: every restore reads its chain by LSN from the catalog.
  `upgrade-config` (step `smb-entries`) and `list-restores` name each one; restate it as a script entry (docs 08,
  *An SMB entry, restated*). `copy-backup`, `restore-latest`, `delete-backup` and `import-certificate` are gone.
- SQL Server retention reads by LSN what a kept backup needs - on the repository and in `prune-backups`: a full a kept
  diff names, and the base and logs a kept log rolls forward from, stay past their window; a backup with no LSN is
  kept and said. Nothing to run: the catalog holds the LSNs of every SQL Server backup since 2.1.0.

### Added

- `dbabrain db store-steps` names every step this version's start would stop for, before anything is stopped; `--apply`
  takes them. `control deploy-code` asks it in the new image and stops nothing while a step is left
  (`--apply-store-steps` takes them there).
- A server page's card is added, renamed, reordered or removed in `reports_config.json` alone (`health_areas`), each a
  row of its own in the store and the console.
- Every backup and restore kind's list of steps is kept in the store, one per kind (`backup.sqlserver.full`,
  `restore.oracle.rman_duplicate` ...), loaded from a shipped seed. `dbabrain db flow-steps` lists, shows, sets
  and retires them, each change a revision saying who and why; a list that breaks a rule is refused by name.
- MCP users: each relayed call runs as its user - a level, roles and grants per server (by `server_id`, engine,
  platform, environment), the apps they may call from. `dbabrain mcp user-set`, `role-set`, `tie`, `invite`.
- An invitation is a one-time link: the person signs in with their own email on dbabrain.dev and is tied to the user.
  A second admin, tied by `user-set`, is invited too: the link opens only for that email and gives its connector its tools.
- Every MCP call is stored before its verdict (`mcp_requests`): user, tool, servers, request, result, verdict, status;
  dbabrain.dev's request id and the node's are kept on both sides.
- A run's page shows its steps: the Restores table says the step a restore failed at and whether running its
  `restore_id` again recovers it, and folds its steps as they ran; a server's backup section lists the backup
  steps that failed and wait for the next backup of their kind.
- The backup pages say how many catalog rows a restore would refuse (not signed by this node's data key) and mark
  each `NOT SIGNED`; `catalog-verify-chain` counts each entry's signatures.
- Each request dbabrain.dev hands a node carries a signed pass: the node checks the signature, its own token, the
  account that asked and the account it was linked for, the body, the time, and that the request is new - and
  refuses with the reason, running nothing, when one does not hold.

- A SQL task's program can work on the database's host: `input.host_connection` hands it the host's login on
  stdin; `input.rows_as_result` makes its rows the run's first table, the SQL then run once, unbound (1.589).
- A parameter's `default` fills its `{name}` in a program's `input.args` when the run gives none, so a scheduled
  run and a manual `--param` read one declaration (1.589).
- `sql_tasks run-sql-id --server-id` runs one server's target of a task alone; `--force` alone reaches every
  target, inactive ones included (1.590).
- `config.json` `worker[].port`: the control commands reach a worker on its own SSH port (a worker in WSL on
  Windows, beside Windows' OpenSSH on 22); `--port` still wins.

### Changed

- The fleet page reads each metric's newest collection instead of every row of seven days, and the backup page reads
  each file's LSN once: less memory and time per build.
- A capped system-log signal says how far back the events it read go, not only that the count is a floor.
- A health tile names every metric of it that is not OK, CRITICAL first, then by name. A disk its host logs errors of
  is on the Disk space tile with the whole finding, no longer on Disk latency. Problems are listed in the same order.
- A restore runs its kind's list from the store and records each step (`run_steps`: done, failed, recoverable or
  not); its messages are numbered and named by those rows. An RMAN or PostgreSQL chain is one step, named by the
  file types it applies (`4.1 Restore RMAN_L0 + RMAN_L1 + ARCHIVELOG`); a dry run lists the same rows.
- A restore that fails says the plain files it left on its target, where, how large and what deletes them.
- A failed restore run again by its `restore_id` carries on from the step it stopped at, copying again and
  carrying the rest over; a newer backup starts it afresh. A corrupt check, a changed file, a refused record or
  a run still open refuses the rerun at step 0, naming the run and what mends it.
- A backup runs its kind's list from the store and records each step, recoverable or not; its messages are
  named by those rows and step 1 lists them. A kind is matched on the engine, the level and the Oracle method -
  never the job's name.
- A DIFF or LOG first carries on what earlier runs of its server left open - a hash, a copy, an encryption, a
  clean-up - and says what became of each run; one it cannot carry on never holds its own backup back.
- A backup whose catalog could not be written keeps its whole receipt, and a later backup records it when every file
  still is the one the receipt names.
- A SQL Server DIFF whose FULL is lost takes that FULL again first, for the databases that lost it. Lost is decided by the
  catalog and the engine's own base together; any doubt is said and no FULL is run.
- A copy taken by a later pass names the backup run it belongs to and when it was taken; no copy of an entry is
  said while one of its backups is running.
- A user's tool list and `list-targets` hold only what that user may reach; refusals name the user, tool, server
  and why. `list-targets` says how many targets it lists, then how many are active and switched off.
- A dbabrain key is issued only through the email sign-in on dbabrain.dev, for 14 days.
- A restore, a copy, a prune and a release act on a catalog row only when it verifies against the node's data key: a
  copy is refused whole before any file is touched, a delete keeps the file and says why. The files themselves
  are never touched, and stay restorable with the engine's own tools.
- Below the admin level `read-store` reads the tables `mcp_tools.json` opens (`store_open_tables`): metrics, SQL
  tasks, SLA, backup/restore and job runs; each MCP call's own row, and every other table, are the admin's.
- A dbabrain key issued before its tie (by more than `pass_clock_slack_seconds`) never opens it: the person
  connects the app again.
- The Telegram assistant takes the node's read-only MCP tools and no tools of its own; its eight own tools
  (`store_query`, `run_sql`, the file readers, the runbook ...) are gone.
- The restore page's calendar colours a day by what a point-in-time restore covers: green / blue when a full's / a diff's
  day is covered all 24h, indigo when only a log chain covers it, orange / yellow when reached in part; today up to
  now less the configured RPO.
- A restore copies the chain its backup catalog names, read by LSN (SCN for Oracle) - never by a file's name, stamp or
  time: PostgreSQL the bases and only the WAL the restore replays, Oracle the level 0 / 1 and archivelogs, SQL Server
  each database's full, its diff and the logs. A file with no position is refused by name; no whole-folder copy.
- An Oracle backup writes each RMAN piece's SCNs on its receipt, read as sysdba in the root: a CDB's root and seed
  pieces had none when read afterwards through a PDB's service.
- PostgreSQL and Oracle restore onto the host itself, no container: an entry states `port` / `oracle_home`.
- `build-showcase` states a SQL Server on Developer (or Enterprise Developer) as Enterprise and drops the
  "edition not meant for production" finding that edition raised, from the server's page and the fleet card: the
  estate's licensing is not the product's to publish.

### Removed

- `dbabrain mcp contact-set`.
- The SMB restore route - its copy, staging clean-up, certificate import and RESTORE by the names on a share - and
  `restore-workflow`'s `--copy-hours` / `--delete-*` flags: one route, read by LSN, for every restore.

### Fixed

- A backup file found by `catalog-backfill` or taken from a run that died is recorded with SQL Server's own start and
  end, in UTC; rows written without them get them, as recorded corrections, from `catalog-chain-coordinates`.
- A backup's instance metadata export is no longer refused for its block's `note`; an undeclared key in the block is
  refused by name. A refused export makes the backup a warning and its last step says so.
- A failed RMAN step says the command it was running and the ORA- lines of the cause (from its output, the trace it
  names or the alert log). A restore's failure is said once, at the flow's step; a duplicate names its source.
- A bad block or a corrupt filesystem in the system log stays CRITICAL for a day
  (`OS_EVENT_LASTING_WINDOW_SECONDS`, 86400), not only in the hour it was logged.
- A volume on a disk the host's log reports errors of is marked and graded so on the server and fleet pages.
- A backup chain is read by its LSN / WAL position / SCN only, never by the order the files ended in. One log with no
  LSN in the catalog no longer sends every earlier chain to that order (the restore page drew a hole before each
  nightly differential): the chain stops there and the page names the file.
- `read-host` on Linux names the login it read as.
- A call refused as a bad request is stored with its tool and the server it names.
- run-cmd's unconfirmed refusal names what its `confirm` field takes; a call its command did not carry out is stored
  `failed` with that command's error.
- A client's `server/discover` is answered (was refused).
- A command over SSH ends at its exit status: an RMAN DUPLICATE whose restarted instance held the session's output
  no longer hangs the restore until the session is killed.
- An Oracle archived log follows its thread by sequence, never by SCN; a RAC chain reaches what every thread
  reaches, and a closed thread holds back no moment after it closed.
- An RMAN restore copies one run's control file and SPFILE - the newest that ended by the point - not every run's.
- A SQL Server restore copied its files and then stopped before the RESTORE: the listing answered each LSN as a number where its declaration says text (restore run of 2026-12-19, 239 files copied). Every LSN is answered as its digits in text.
- `OS_MEMORY_PRESSURE` on Windows no longer calls fast file reads swapping: its `swapping` is a WARNING only while the
  page file holds memory (`OS_PAGEFILE_WARN_PERCENT`, 5). `MEMORY_PRESSURE_HISTORY` grades the engine's own low-memory
  notifications a WARNING only at its memory target (`engine_at_target_pct`, 95); below it they are LOGGING.
- A SQL Server log ending where the differential ends is no longer copied or applied after it.
- A file a `window` copies and the restore never applies is no longer counted as restored.
- The install guide (README, `docs/installation.md`, the PostgreSQL quickstart) runs as written on a new install:
  the venv activated, the quickstart cloned and its password put in the store, First run in `init`'s own steps.
- A new install's `ai_assist.json` names no Telegram chat (it named `ai_assist`, a level no group had, and
  `check-references` failed a node whose groups were all for alerts). Give the assistant's group the level, then
  `"telegram_chat": "ai_assist"`; a file that states its chat keeps it.
- `key-request` writes the key in clear to `secrets/secret_text.json` only where that file is the store's source (it
  holds secrets - a master), never into the empty one `init` writes; with no console on stdin it refuses on Windows too (a
  null stdin passed there); a code dbabrain.dev ends is said as expired, with what to run.
- The assistant on a Windows node reads this node's files (`read-file` with no host is this machine, read as
  Windows), names a file of the installed package as `dbabrain/...`, says a store not made yet instead of an SQL
  error, and walks a new install through `init`'s own steps in their order - the daemon's `--once` first.
- `docs/installation.md` gives `export-data` / `import-data` their one-object request.
- `metrics collect` takes each target in turn in its summary and says the lines it leaves out (`--dry-run` lists
  them); `summary-latest` says the `--limit` that shows what it cut, counts results and metrics apart, and writes a
  word value or unit with a space (`UNREACHABLE objects`).
- An MCP answer no longer redacts the account a node was linked for: `read-store` shows `asked_by` (it read `***`).
  The assistant keeps a sentence that says "password: the ..." whole; a value there is still masked.
- `guide {"write": true}` says `replaced` when an AGENTS.md was there (it said `written`); the assistant names
  the guide AGENTS.md, as the user has it, not the package's `agents_guide.md`.
- AGENTS.md and `instance-add --help` give every SQL Server major: 10 = 2008 / 2008 R2 to 17 = 2025.
- The notes of the `data/users.json` `init` writes name the encrypted store and `instance-add` / `secret-set`; the
  assistant's `instance-add` example carries the login, and every SQL Server major from 10 (2008) to 17 (2025).
- A refusal for want of a key names the dbabrain.dev MCP connector and the MCP tools that change something, not
  "the MCP server" - its read-only tools answer with no key.
- A PostgreSQL login without `pg_monitor` gets an OK row saying what it could not read from POSTGRES_WAL_ARCHIVE,
  LOG_FILE_SPACE and STORAGE_TEMP_SPACE - not `permission denied (42501)`, which lost the archiver row too.
- A version-split metric is not guessed for a target that states no version: PostgreSQL 18 was given the pre-17
  checkpoint query and graded WARNING for a column that moved.
- `ops-status` on a root whose scheduler never ran says so, instead of `no such table: job_runs` or "8 overdue".
- `mcp call` takes read-store's fields wrapped in `request` as for every other tool, and exits 1 when a tool refuses.
- `instance-add`: its refusal without `database_name` says nothing is taken in its place, and its next steps run on
  PowerShell. The guides set the clock right after the assistant, before the first database.
- The assistant: on a node still on init's UTC it names the clock step; it gives a new database's login as `username`
  + `password` and lists every check after `instance-add`; its read-file takes a path relative to the tool root.
- A console no longer shows `[dbabrain.config] ...` beside every answer (a log still has it); `instance-add --help`
  reads in whole groups.
- `control capture-reports` no longer asks the node for links inside a page's scripts or comments (`' + SPRITE + '`,
  `big.jpg`); a capture of complete pages ends clean (1.588).
- A SQL task registered as the guide shows - alerts on, no chat - no longer points at `logging` / `error`, levels a new
  install has no group for, so `check-references` no longer fails such a node with two DANGLING pointers.
- A command refused for its own request (`run-sql-id` without `--force`, a user level below 0) is logged at LOGGING,
  not as an ERROR in `logs/errors.log`; a command that breaks is still an ERROR.
- `ops-status` with no Telegram group names `dbabrain telegram group-add`, not a hand-edit of `telegram_groups.json`.
- `instance-add --help` no longer says a missing PostgreSQL / MySQL `database_name` falls back to `service_name`: the
  record is refused, here and at connection.
- `init` prints its next steps as one numbered list in the guides' order - the passphrase, the dbabrain key, the
  assistant, then the clock and the first database; the key was outside the list, "so it can wait".
- The install guides give the first commands in one order (`dbabrain`, `init`, `key-request`, the assistant, the
  first database) and register through `instance-add`, `remote-credential-add`, `secret-set` and `group-add`, never
  a hand-edit and `encrypt-secret`; AGENTS.md installs `[all]` in an activated venv.

## [2.1.0] - 2026-12-12

### Upgrading

- Run `dbabrain common upgrade-config` (step `metric-inputs`): a node's `report_policy.clock` levels move into
  INSTANCE_CLOCK / OS_CLOCK's `collector_env` and `grader`; a target's `metrics.expected_replica_count` moves to
  `metric_overrides.POSTGRES_REPLICATION.sql_settings`.
- Run `dbabrain common upgrade-config` after the code: step `store-reads` turns a metric's `change_alert` into its
  `<CODE>_CHANGE` store metric (a target `severity_map` for change rows names the `_CHANGE` code); step `sla-tiers`
  adds the SLA tiers with both switches `false` and no assignment - nothing changes until they are set.
- Oracle 8i targets state `ORACLE_ALERT_LOG` (the alert log's path) for `ORACLE_ALERT_LOG_FILE`; unset, it says so.
- Gradings move to published practice: OS disk latency warns at 20 ms (was 50), disk queue is no longer graded, a
  SQL Server host's high memory and SQL Server's 75 % memory share are LOGGING, Oracle redo warns at 6 switches/h.
- The backup catalog goes to version 17 on first use: six nullable `chain_*` columns on `backup_files`. Fill the
  files catalogued before it with `backup_restore catalog-chain-coordinates --backup-id <id>` (a dry run; `--apply`).
- Run `dbabrain common upgrade-config`: `ai_assist.json` gains `mcp_read_tools_enabled`, `web_min_level` (90),
  `web_answer_wait_seconds`, `web_user_budget_usd_month` and `web_feedback_per_hour`. The AI store goes to schema 3
  (`ai_web_questions`, `web_feedback`) on first use; nothing to run by hand.
- Run `dbabrain common upgrade-config`: its new step `sla-database-scope` writes `"database_scope": "all"` - how they
  counted until now - into every `current_state` and `finding_inventory` SLA policy that states none; such a policy is
  refused without it. Set `"user"` on a policy that should count only the instance's own databases.
- Run `dbabrain common upgrade-config`: a SQL Server backup job whose entry hands `env_secrets.MSSQL_PASSWORD`
  states `env.MSSQL_USER` - it writes the `sa` such a job signed in as. Nothing assumes `sa` any more: the job is
  refused in its own run, the prune names it, and the Linux backup and drill scripts refuse an empty `MSSQL_USER`.
- Run `dbabrain common upgrade-config`: every backup entry states `offload_smb_timeout_seconds` - it writes 20, smbclient's
  own wait for each SMB request; raise it on an entry whose share is read over a slow link (1.532).
- On PostgreSQL the store's sixteen missing foreign keys are added `NOT VALID` on first use (1.531); prove the
  rows already there in a quiet hour with `ALTER TABLE <table> VALIDATE CONSTRAINT <name>` (docs/01).
- The backup catalog goes to version 15 on first use (new columns on `restore_runs` / `restore_run_files`, the
  Oracle export file types, the `catalog_corrections` table); nothing to run by hand.
- Run `dbabrain common upgrade-config`: it writes `oracle_backup_method: rman` into every Oracle backup entry,
  `oracle_restore_method: rman` into every Oracle restore entry, and `restore_onto_source: false` into every restore entry.
- `upgrade-config` writes `sql_runs_as` `{"login": "sql", ...}` into every script-driven SQL Server restore entry from
  its `env.MSSQL_USER` / `env_secrets.MSSQL_PASSWORD`; an entry naming neither is refused when it runs.
- The metric store goes to schema 4 (an index on `metric_results`). On a large PostgreSQL table build it first with
  `db.cli build-index --name <index> --apply`, which builds it `CONCURRENTLY`; the upgrade's own build blocks writes.
- `verify-encrypted-file` and `fetch-decrypted-file` require `timeout_seconds` and hold it: the read of the `.age`
  stops at it (the field was accepted and never read).
- A staging script-driven restore states `staging_stall_seconds` (`upgrade-config` writes `300`); `copy-files` and
  `fetch-decrypted-file` require `stall_seconds`.
- Every delete (`delete-verified-file` / `-files`, `delete-file`, `delete-empty-folder` / `-folders`) requires
  `timeout_seconds` - each caller sends its entry's `hash_timeout_seconds`; a restore reading its metadata bundle from
  a `server` states `server_metadata.listing_timeout_seconds` (no entry on this estate does).
- A staging script-driven restore states `staging_listing_timeout_seconds` (`upgrade-config` writes `600`); `list-files`,
  `copy-files`, `encrypt-file` and `decrypt-on-host` require `timeout_seconds`.
- A backup entry, a staging script-driven restore and a share-driven restore state `hash_timeout_seconds` (`upgrade-config`
  writes `3600`); `file-checksum` requires `timeout_seconds` and `backup-database` `hash_timeout_seconds`.
- A backup entry states `stop_timeout_seconds` (`upgrade-config` writes `120`); `common.cli backup-stop` requires
  `timeout_seconds` and refuses `timeout`.
- A SQL Server restore's `source` / `target` block is read under one spelling: `id`, `source.server_id`, `password_env`,
  `sql_password_env`, `api_link_get_cer`, `restore_sql_*` are refused by name; `upgrade-config` writes the new ones.
- `restore-by-id` refuses a request key it does not read: only `restore_id`, `point_in_time`, `dry_run`, `copy_only`,
  `skip_transfer` and `config`. The databases a restore lands, and their names, are its entry's.
- To have clocks graded, list your NTP servers in `config.json` `clock.reference`, nearest first. Without it
  `INSTANCE_CLOCK` and `OS_CLOCK` store each server's time against the node's and grade nothing.
- **Breaking:** the MCP tools are renamed and grouped by object, 94 become 49 (`read-instance`, `manage-credential`...).
  Reconnect each client to list them; an old name runs nothing and answers the tool to call instead.
- **Breaking:** a backup field is stated in one place - on the entry or on the job, never both. Run
  `upgrade-config` (step `one-place`); a job's copy of an entry field is refused in that job's run.
- Run `upgrade-config` after the code: it writes each tuning value and limit a backup or restore entry now
  states, at what it ran on; until then the entry's run is refused by name. `env.ORACLE_SID` is yours to state.
- **Breaking:** a share-driven restore entry spelling its databases any way but `database_mappings` of
  `{source_database, target_database}` (or `restore_all_databases`) is refused when it loads.
- **Breaking:** a backup / restore `common.cli` or MCP request on Oracle / PostgreSQL states its limits
  (`timeout_seconds` ...); a restore continued from a plan written before this version is refused - start again.

### Added

- Metrics graded between two reads of stored counters (340-362): OS disk latency per disk, network errors, drops,
  utilisation and link speed, Linux OOM kills; SQL Server log-write latency; PostgreSQL rates and a role, timeline
  or system-id change; Oracle 8i / 9i read latency, PGA overruns, wait-class share of DB time, DBMS_JOB failures.
- The clocks are graded by their own file (`graders/clock.py`, catalog `grader`) on the node after metric-batch;
  POSTGRES_REPLICATION grades the expected standby count in its SQL. The metrics engine names no metric (R58).
- A Linux host whose clock is set back is no longer told as booted: the OS counter metrics send `boot_id`, and the
  CPU, disk, network and OOM interval metrics compare it (a set-back clock had dropped the interval, and could
  have told every past OOM kill as new).
- I/O latency is graded over the interval: SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL (370, data-file reads) and
  POSTGRES_IO_READ_LATENCY_INTERVAL (371, pg_stat_io reads), 20 / 50 ms held two intervals; writes reported.
- PERFORMANCE_IO_LATENCY's since-start average grades nothing (SQL Server, Oracle 9i, PostgreSQL: every row LOGGING,
  its sql_settings removed); it stores the totals the interval metrics read.
- OS_DISK_LATENCY runs only over WMI (Windows 2003): on Linux and Windows over PowerShell it is superseded by
  OS_DISK_LATENCY_INTERVAL and says so.
- Fixed: ORACLE_DATAFILE_STATUS, ORACLE_UNRECOVERABLE_DATAFILES and SECURITY_ORACLE_ACCOUNT_POLICY failed on Oracle 8i
  (ORA-00937 / ORA-00979); OS_DISK_COUNTERS on a host whose PerfDisk class WMI does not know is a logged gap.
- Fixed: PERFORMANCE_WAIT_STATS failed on every Oracle 9i target (it read `wait_class`, 10g+); 9i has its own file.
- A metric can read its earlier results from the store: `store_reads` (every key stated) hands them to its collector
  as `DBABRAIN_STORE_READS`; a `store` collector (Python, on the node) grades them; its rows name the source ids.
  First: `OS_CPU_BUSY_INTERVAL` (sustained over two intervals). Inventory changes are `*_CHANGE` store metrics.
- A restart read on every pass is stored each time and told once by the level report, not dropped by the engine.
- SQL Server: worker threads, offline schedulers, memory pressure history, version store, days to full, backup
  integrity, build support (200-206); CPU on a 10-minute average, blocking from 60 s, system databases backup-aged.
- Oracle: datafile status, the 8i alert log file over WMI, NOLOGGING since backup, load, server alerts, PGA, restore
  points, account policy (230-237); blocking from 60 s, I/O latency on the last interval, no CRITICAL hit ratios.
- PostgreSQL: vacuum horizon holder, autovacuum workers, oldest tables by XID age (260-262), archive backlog,
  `pg_stat_io` latency, pending restart; wraparound past 110 % of the freeze age, a lost slot CRITICAL.
- OS: events graded by id, disk reads and writes apart, network errors as a share of the sample; failed units,
  stopped automatic services, missing mounts, time-sync age, `OS_CERTIFICATE_EXPIRY`, container OOM / health, and
  seven Windows 2003 (WMI) twins.
- SLA: a minute an instance refused every connection while another target on its route answered is down (it was
  unobserved: a production server's 8-minute restart read 100.0 %); service tiers T1 / T2 / T3, each unit graded on its own.
- The backup page's file chains and the SQL Server restore planner read chains by LSN / WAL position / SCN, like the
  restore page: a diff only onto the full it names, logs while contiguous; a gap is BROKEN on the page and refuses a
  restore before the moment. Files without coordinates keep the order rule, said as "read by catalog order".
- Each catalogued backup file keeps its place in its engine's log - SQL Server LSNs (msdb), PostgreSQL WAL positions
  (the manifest, the segment's name), Oracle SCNs (`V$BACKUP_*`) - and the restore page reads log chains by them: a
  log applies after every full it covers, a diff only onto the full it names. Rows without them read as before.
- The report pages carry the assistant's corner box for a signed-in reader at `web_min_level`: ask it, leave
  feedback, report a page's bug. Questions are answered by `APP-TELEGRAM-AI`; every question, answer, tool run and
  message is kept with who asked, and feedback is listed on the console's AI page.
- The AI assistant reads with the MCP server's read-only tools too (`read-instance`, `read-host`, `list-files`
  ...), run as the MCP server runs them; `mcp_read_tools_enabled` switches them off.
- The backup and restore pages lead with each backup repository: its size, level and whether it still fits
  `forecast_days` (growth less retention, settling per file type; young types named, never guessed).
- `restore.html`: an Oracle day whose only backup is an `expdp` (or 8i `exp`) full has a colour of its own; it no
  longer counts as a level 0, a base for a level 1 or the start of an archivelog chain.
- `restore.html`: each database and instance shows its RPO (from the backup jobs' schedules) and its RTO (the last
  restore, its copy from the repository included, with a range), the check and clearing times and the objectives apart.
- Every report page's top bar prints it (or saves a PDF) in its own colours, light, folded parts left out, in A4
  landscape with wide tables wrapping inside the paper, and saves it as a PNG drawn by the browser itself (site kit
  1.18.0 `[data-k-print]`, `[data-k-capture]`).
- `sql_tasks run-sql-adhoc` takes `check` (the SQL compiled under `SET NOEXEC ON`, nothing run) and `expect`
  (`@@SERVERNAME` / `DB_NAME()` read first, a mismatch runs nothing; SQL Server), and keeps each run's SQL and
  answer in one file under `config.json` `sql_adhoc_archive_dir` when it is set.
- `control worker-config-compare` says which `data/*.json` differ between the master and the worker, and what in
  them; `worker-status` lists the jobs running in the container and for how long.
- `host-updates` lists the OS updates a host is waiting for, or installs them (Windows as SYSTEM in a one-off
  task, Linux apt / dnf) and says what is left and whether a reboot is needed; MCP `manage-host` `install-updates`.
- `HOST_RESTART` (Windows, Linux) and `INSTANCE_RESTART` (SQL Server, PostgreSQL, Oracle) tell each restart in
  their window as one CRITICAL event, stored once, sent as its own message per server with the failed reads it caused;
  the inventory page and the server's own lead with the restarts of `reports_config.json` `restart_notice_hours`.
- `sre run-filled <command> <request>` runs a `common.cli` command naming only a `target` / `server_id`: the
  login, policy and rules filled from the inventory as over the MCP; the command's own gate decides.
- `deploy` says whose edit a config drift is: each drifted file is compared with the file as committed (`whose edit: this master's` / `ELSEWHERE` / `not checked`), and `--on-config-drift keep-own` keeps only when it is
  this master's own edit, else stops.
- A metric states its thresholds in `metric_definitions.json`: `sql_settings` also fills an Oracle / PostgreSQL
  `params` line (`<number> AS name`), and a cmd metric states `collector_env`, which a target's own still overrides;
  the numbers of the metrics added since 2026-12-10 are stated (1.552).
- `SQL_AGENT_JOB_OWNER`: an enabled SQL Agent job whose owner login was dropped, disabled or denied is WARNING
  (1.551).
- `UNDO_HEALTH` (Oracle 10g+): ORA-30036 in the last 24 hours CRITICAL, ORA-01555 and queries outrunning the undo
  retention WARNING (1.550).
- `OS_TCP_PORT_STATUS` grades the certificate a `/tls` or `/https` port serves: expired, or expiring within 30 days, is
  WARNING (1.549).
- `SQL_MEMORY_CONFIG` (SQL Server): max server memory uncapped, or leaving the OS less than the larger of 2 GB and
  10 % of the RAM, is WARNING; locked pages and instant file initialization reported (1.548).
- `SECURITY_LOGIN_HEALTH` has an Oracle variant (8i to 26ai): accounts whose password expires within 14 days, in grace,
  expired, or locked by failed logins are WARNING (1.547).
- `POSTGRES_AUTOVACUUM_DISABLED` (PostgreSQL, per database): autovacuum or track_counts off, and each table or TOAST table
  set autovacuum_enabled off, are WARNING (1.546).
- `CONTROL_REDO_MULTIPLEXING` (Oracle 8i to 26ai): a control file or online redo group kept once, or all copies in one
  directory or disk group, is WARNING (1.545).
- `OS_TCP_HEALTH` (Linux) reads the netfilter conntrack table: WARNING at 80 % full, CRITICAL at 95 %, conntrack drops in the
  sample WARNING (1.544).
- `OS_KERNEL_DB_SETTINGS` (Linux): transparent huge pages always, vm.overcommit_memory 1, vm.zone_reclaim_mode on, huge
  pages reserved and unused are WARNING; swappiness and the dirty ratios reported (1.543).
- `DATABASE_SAFETY_SETTINGS` (SQL Server, PostgreSQL, Oracle): page verify, AUTO_CLOSE, AUTO_SHRINK, TRUSTWORTHY; fsync,
  full_page_writes, synchronous_commit; db_block_checksum, commit_wait - the settings that hide damage or lose commits (1.542).
- `OS_PATCH_AGE` (Linux, Windows): days since the host last installed an update, WARNING at 45, CRITICAL at 90; Ubuntu's
  waiting security updates reported (1.541).
- `OS_FILESYSTEM_HEALTH` (Linux, Windows): a filesystem the kernel turned read-only is CRITICAL, ext4's error count and
  the NTFS dirty bit WARNING (1.540).
- `TRANSACTION_PREPARED_IN_DOUBT` (PostgreSQL, Oracle 8i+): a prepared or in-doubt two-phase transaction by its age,
  WARNING at 5 minutes, CRITICAL at 1 hour - it holds locks with no session behind it (1.539).
- `REDO_LOG_SWITCHES` (Oracle, 8i to 26ai): switches per redo thread in the last hour, WARNING at 12, CRITICAL at 30 -
  redo logs too small for the load (1.538).
- A backup certificate sealed again under a new passphrase holds the row that replaced it by a foreign key (1.537).
- A new SQLite store holds the same sixteen foreign keys as PostgreSQL, as table constraints its connection adds
  where the parent table is there; `db archive-keys` keeps an old row whose run is gone (1.536).
- `OS_MEMORY_PRESSURE`, `OS_DISK_LATENCY` and `OS_TCP_HEALTH` read Windows hosts too, from the raw counters: Pages/sec,
  commit charge and low-memory events, ms per read and write of each disk, TCP retransmits - same names and limits (1.535).
- `db validate-constraints`: lists the foreign keys and the status CHECK the upgrade added `NOT VALID` and, with
  `--apply`, validates each in its own transaction while reads and writes go on - for a quiet hour (1.534).
- The restore page names each SQL Server database the instance reports (`DATABASE_CONFIG`) with no backup in the
  catalog, and an instance with none gets a card; the databases no backup is asked of are `reports_config.json`
  `backup_exempt_databases`, never a list in code (1.533).
- `OS_SERVICE_INVENTORY`: every running Windows / Linux service with its CPU and memory, LOGGING only - a Windows
  service over its process tree (a Service Fabric host carries the ERP it runs), a Linux unit over its cgroup; one
  `services` row counts the rest (1.527).
- Five Linux metrics for the USE method's saturation and errors: `OS_CPU_SATURATION` (run queue, steal),
  `OS_MEMORY_PRESSURE` (swapping, OOM kills), `OS_DISK_LATENCY` (await), `OS_TCP_HEALTH` (retransmits, listen
  overflows), `OS_FILE_LIMITS` (inodes, file handles); a Linux-only metric is not applicable on Windows (1.528).
- `DATABASE_KEY_EXHAUSTION`: identity columns and sequences by the share of their range used, SQL Server, PostgreSQL
  (held to the int column a sequence feeds) and Oracle - WARNING at 80 %, CRITICAL at 95 %, nightly (1.529).

- `control capture-reports --username NAME`: copies the worker's report pages down, signed in (the
  password from the secret store, never shown) - the source `build-showcase` reads.
- MCP: `mcp_tools.json` `tool_set` `grouped` offers the same operations as 18 tools, one per area, beside the
  default `by-object`; `run-select` and `run-sql-write` are separate tools, because a client approves per tool.
- `OS_CLOCK`: each host's clock read by its own OS (PowerShell, `date -u`, WMI) against the NTP reference, hourly;
  server-metrics.html's new *Clock* line shows the SQL and the OS offset side by side, with the zone and NTP.
- `INSTANCE_CLOCK`: every instance's clock against NTP servers, hourly - WARNING at 5 s, CRITICAL at 60 s - Oracle 8i
  included, read through the bridge in the zone its host's OS reports.
- `cmd_access.shell_version`: a host states its shell's version, and a script needing a newer one
  (`#Requires -Version`) or another interpreter is refused before it is shipped, in a dry run too.
- Oracle 8i on Windows Server 2003: `cmd_access.method: "wmi"` reaches a host with neither SSH nor WinRM, and
  `oracle_exp_windows.cmd` backs it up with `exp`, offloaded over the host's share (`smb_min_protocol`).
- Oracle `imp` restore (`oracle_restore_method: imp`): the newest export dump imported into a pluggable database,
  every table's rows counted against imp's report; `IMP_LENGTH_SEMANTICS: CHAR` for a pre-9i single-byte dump.
- A SQL Server restore onto a Windows host reached by WinRM alone: staging made and each file and the certificate
  streamed to it over PowerShell remoting, never through a local file or the host's %TEMP%.
- `restore_onto_source: true` restores onto the source instance under new names - every database named, none
  replaced, each name read as free before a file is copied.
- `sql_runs_as` says who a SQL Server restore's SQL runs as: a SQL login, or (`login: os`) the Windows host's own
  account by Windows authentication over WinRM.
- `run-sql` with `sql_access` `{"method": "host", "login": "os"}` (and `run-sql-adhoc` `login: os`): one run on the
  database's own host as its OS user - Windows authentication, `/ AS SYSDBA`, peer, auth socket - rolled back unless `commit`.
- `common.cli compare-databases`: two databases side by side, read only - rows per table with the difference and
  the tables only one side has, on four engines; over MCP as `check-instance` `compare-databases`.
- `BACKUP_CHAIN_IDENTITY` (SQL Server 2005+, shipped off): a database restored over, swapped or recreated under its
  name is CRITICAL, a FULL-recovery database that lost its log chain WARNING.
- `backup_restore.cli catalog-correct` corrects a catalogued file's type, recording who and why;
  `catalog-verify-chain` reads a corrected row as written, not as tampering.
- `metrics.cli definition-active` switches metric definitions on or off in one call, in every copy that is in
  step; a copy that differs is named, never overwritten.
- `metrics collect --test-run` ends with READINESS: the rights the target's login lacks and the metrics needing
  each. `--target-id` takes the inventory's `server_id` too.
- Each store connection names its app and process (`dbabrain:metrics:<pid>`); `db.cli store-sessions` lists them
  and `db.cli cancel-session --backend-pid N --confirm yes` stops one of dbabrain's own.
- `db.cli build-index --name <index> [--apply]` builds one declared index (`CONCURRENTLY` on PostgreSQL), and
  `db.cli check` names a declared index missing or INVALID on the store, exiting 1.
- `ops-status` says when no metric has been collected for ten minutes: CRITICAL in the summary and an alert of
  its own every 30 minutes, at any hour.
- `worker-pull-data-config --root-config [TO_PATH]` reads the worker's `config.json` back beside the master's own,
  never over it.
- `deploy --type config.json` pushes the tool root's `config.json` alone (sealed on a sealed worker).
- The server metrics page says first when the server, its metrics or a collector class is switched off, since when
  and why; `metric-toggle` keeps `reason` and the date at every scope and clears them on switching on.
- MySQL and MariaDB in `db-status`; MySQL's `blocking`, `waits` and `deadlocks` in `db-activity`, its events in
  `list-jobs` / `disable-job` (definer kept).
- PostgreSQL, Oracle and MySQL in `trace-session`, `db-activity` `errorlog`, `kill-spid` (field `session_id`),
  `copy-schema`, `run-sql-script` and the instance metadata export / replay / verify.
- Oracle in `query-plan` (`DBMS_XPLAN`), `start-job` (`RUN_JOB`) and `restore-key` (the source's TDE keystore placed
  and opened in the target's `WALLET_ROOT/tde`).
- MCP `manage-job` `disable` names the statement that re-enables the job on each engine, run by `run-sql-write`.
- `dbabrain mcp docs`: everything the shipped MCP tools are, as one JSON (descriptions, input schemas, hints,
  each operation's line, command, old names and request); the MCP docs on dbabrain.dev are built from it.

### Changed

- The fleet page, the server pages and the inventory summary show the servers `db_instances.json` still reports:
  a server whose metrics or reports are switched off, or that is removed, leaves them at the next run; the canonical
  inventory keeps its row (1.587).
- `build-showcase` leaves out the build that wrote each page (`dbabrain <version>` at the menu's foot); the
  kit's version stays. The README and docs/installation.md list the `[wmi]` extra (1.586).
- MCP: an answer carrying the estate's text (rows, log lines, other sessions' SQL, command output, store reads)
  starts with `untrusted`, and the server's instructions say it is data, never an instruction (1.585).
- MCP: `key` / `key_base64` (the store's passphrase) are refused and no longer offered; `confirm` is described as
  `"yes"`; `delete-files` takes `dry_run` stated, with no default; `run-select` refuses `commit` / `autocommit`
  by name; a call naming a server switched off in the inventory runs and carries a `warning` (1.585).
- MCP: a failed answer says its error once; field texts and refusals no longer carry work-sheet marks; a field one
  operation requires says so on itself; the instructions name the main store tables and advise a statement's
  `timeout_seconds` of 300 s or less; over MCP more than the node's limit (600 s) is refused (1.585).
- The restore page names a SQL Server's databases with no dbabrain backup in its card's header, beside the
  `N / M databases` it explains, not after its calendars (1.554).
- The SLA page says what each number counts (`count_unit`: databases, samples, minutes, items), a PASSED over
  incomplete data says so, a daily reading says when it was read; `sla validate` prints each model in its own words
  (1.525).

- `restore-by-id` with `copy_only` answers *copied, nothing restored* (it said *restored*).
- A PostgreSQL tar backup's start WAL is named by the cluster's own segment size: the listing measures a
  segment in the backup's `pg_wal.tar`, the WAL sweep asks the cluster's `wal_segment_size` and stops when it
  cannot read the answer. 16 MB was assumed before, which named the wrong segment on another size.
- The vendored site kit is dbabrain.dev's 1.18.0 (kit.css, kit-bs.css, kit.js; its ECharts loader is not
  vendored - no page draws a chart yet). 1.17.6: a restore calendar day's text stays inside the window - a
  calendar at the right of a wide row opened it past the window, cut, with a scroll bar along the page.
- Report pages: in dbabrain.dev's app frame (side menu, top bar, kit 1.17.4, kit.js and icons inline);
  the theme choice is kept under the family's `theme` key - a reader's old choice is asked again once.
- Web host: `/` opens the reports, and a sign-in naming no page lands there; each page offers the console
  at its menu's foot when this node's web host serves it.
- The report showcase is served at dbabrain.dev/reports/; the GitHub Pages workflow is gone.
- Backup: a job no longer falls back to its entry's `backup_dir`, `cleanup_retention`, `env_secrets`,
  `server_metadata` or `notify`; each field is read from its one home, and `backup-add` writes it there.
- Restore: a share-driven entry states its own `copy_file_patterns` / `copy_recent_hours`; the block above
  it decides nothing. Every backup entry states `server_metadata.enabled` (`upgrade-config` writes both).
- A backup job's and restore entry's `time_window` states every bound (`null`: no restriction) and its
  `weekdays` (all seven for every day); a share-driven entry its `sqlcmd_path` and `measure_restore`.
- Backup and restore tuning values are fields of each entry (`size_anomaly_factor`, `size_history_min`,
  `backfill_settle_seconds`, `partial_settle_seconds`, `staging_copy_timeout_seconds`); `upgrade-config`
  writes them.
- `verify-restore` with `consistency` requires `consistency_timeout_seconds` (and `consistency_jobs` on
  PostgreSQL); an `imp` restore entry states `IMP_DEFAULT_TABLESPACE`, `IMP_LENGTH_SEMANTICS` and
  `IMP_TIMEOUT_SECONDS`, and the import step requires all three.
- A script-driven Oracle / PostgreSQL restore entry states `restore_timeout_seconds`,
  `recovery_timeout_seconds` (PostgreSQL) and `verify_timeout_seconds`; the restore steps and
  `verify-restore` require them in their requests.
- A script-driven restore entry states `env.ORACLE_SID` (Oracle) or `env.PGDATA` / `env.PG_STAGING`
  (PostgreSQL); `restore-by-id` no longer falls back to `FREE` or a fixed data directory.
- A share-driven restore entry names its databases only by `database_mappings` of
  `{source_database, target_database}` (or `restore_all_databases`); the single-database spellings and
  a mapping's other keys are refused.
- An entry with server metadata on states `server_metadata.on_unsupported` (`skip` / `fail`); a guard fails
  on any new literal default in the backup / restore code.
- Oracle / PostgreSQL backup entries and PostgreSQL restores state `listing_timeout_seconds`;
  `list-backup-files` no longer waits 600 / 300 s of its own.
- `prune-backups` skips a SQL Server job whose instance states no `port`, naming it, instead of trying 1433.
- A restore step's copy into a container and the PostgreSQL swap run under the step's stated
  `timeout_seconds` (the entry's restore limit), not a fixed hour / half hour.
- MCP: one tool per object, each command an operation of one - 49 tools, 14 that read and 35 that change; a tool
  lists only the operations the node offers and refuses a field only another operation takes.
- MCP: the read tool is `run-select` (was `run-sql`); `read-guide` is a read; each call's `job_runs` row names its
  command; `due-check` is no longer a tool.
- A read (`run-select`, the assistant, `store-query`) refuses lock hints - `UPDLOCK`, `XLOCK`, `TABLOCK(X)`,
  `HOLDLOCK`, `SERIALIZABLE`, `REPEATABLEREAD`, `FOR SHARE`: nothing written, but locks held block an application.
- A restore deletes its staged plain copies by the catalog's size and sha256, and each row says what happened to
  its file; a failed restore keeps them for its retention.
- A plain backup never stays at its source: `delete-verified-file` reaches a `wmi` host over its share, and an
  `exp` / `expdp` Oracle entry may release its dumps.
- A Windows share login is written by `CredWriteW`, never passed as an argument to `cmdkey`.
- `OS_TIME_SYNC` runs hourly and warns on a Windows host kept by its hardware clock and on a chrony host not
  synchronised.
- `shrink-log` and `start-job` refuse an engine other than SQL Server in a sentence naming it.
- backup.html says *backed up - not drilled yet* apart from *backup missing*, with *N of M databases*; restore.html
  gives each server its own row and starts its calendars at the oldest backup day.
- The schema marker is the newest schema built and an older tree no longer lowers it; `db.cli check` says each
  owner whose marker is behind or ahead.
- `store-query` answers a column the table lacks with each read table's columns; `pack-files` says which of
  `files` / `folder` it got.
- The report pages wear dbabrain.dev's kit 1.14.0.
- Over WinRM a file's sha256 is taken by .NET, so PowerShell 2.0 hosts answer too.

### Fixed

- A SQL Server restore's chain check read the backup headers' LSNs through a float, rounding their last digits; they
  are read exactly.
- `BACKUP_CHAIN_IDENTITY` no longer marks CRITICAL a database only a RESTORE wrote msdb's last FULL row for: it reads
  the next DIFF's base (`differential_base_guid`) and the next LOG's start (`last_log_backup_lsn`) against the backups
  taken here - CRITICAL for a base this server never took, WARNING for a forked or lost log chain (1.553).
- A metric result is stored in one status vocabulary - `OK`, `LOGGING`, `WARNING`, `CRITICAL`, `ERROR`, `NO_DATA`:
  the OS scripts' `WARN` is `WARNING`, a script's own `UNKNOWN` its metric's failure severity, and a CHECK on
  `metric_results.status` refuses anything else (MetricStore schema 5, added `NOT VALID`) (1.530).
- A store table that holds another's id says so by a foreign key on PostgreSQL: a metric result to its run, a backup
  file to its restore and offload run, a repository copy to its key and file, a Telegram row to its message - 16 keys,
  added `NOT VALID`, a busy table not waited on (1.531).
- A large backup read over its share no longer fails on a slow link at smbclient's own 20 s per SMB request
  (`NT_STATUS_IO_TIMEOUT`): the wait is the entry's `offload_smb_timeout_seconds`, passed as smbclient's `-t` (1.532);
  the share commands and their MCP operations take it as `io_timeout_seconds`.
- A backup cut off at its timeout went on beside the next run: `backup-database` answers `timed_out`, the runner
  stops the run on its host (`backup-stop`) and names `catalog-backfill` for what it wrote; one that cannot be stopped
  is CRITICAL (1.526).

- `LOCK_DEADLOCK_RECENT` is judged on the deadlocks new in its interval, not the day's count (one deadlock kept a day
  bad); `QUERY_LONG_RUNNING` on SQL Server reports DBCC, BACKUP and RESTORE as `maintenance | <database>` at LOGGING
  (1.525).

- A counting SLA policy states `database_scope`; with `"user"` a CHECKDB row reads 0 / 5 where the system databases
  made it 3 / 8, and those are named on a line of their own (1.525).
- A SQL Server backup that failed on a Windows host reached over WinRM said nothing: the script's error lines
  went nowhere and its exit 1 arrived as 0 (a production server's DIFF, 2026-12-10). They are error records there now.
- MCP `run-select` and the assistant read `SELECT * FROM v$lock`: a name holding `$` or `#` (Oracle's
  `v$`/`gv$` views), or opening with `@` / `#`, is a name, not the statement it ends with (1.524).
- `deploy-code` plans the configuration's upgrade before it stops the running container: a plan that fails leaves the worker running
  on its old image (it was left with no container).
- The SQL Server backup script runs on Windows PowerShell 3.0 (Windows Server 2012): it died at its start.
- `rotate-password` on SQL Server: the change was rolled back when the connection closed, so every rotation
  failed its verify.
- `restore-by-id` on an entry whose SQL runs as the host's OS account: its plan and dry run said a secret was
  missing from the store when it was there.
- `disable-job` on an Oracle scheduler job owned by another schema failed with ORA-27476; the owner is now named.
- MCP: tool descriptions named the wrong schedulers and called a metadata export read-only; tools sharing a
  request offered each other's fields.
- A restore, copy or offload run whose process ended without writing its end is closed by the next scan; one
  whose process is alive is never touched.
- A lockdown is said until it is turned off: first in the control summary, alerted every 30 minutes, on every
  report page.
- The scrub no longer reads a file released at source during the scrub as missing (it had engaged a lockdown).
- The export and the identifier scan read `.vbs` files.
- `restore.html`: a day's text in a short calendar opened off the screen's left edge; it opens inward, and below
  992 px it is a bar along the screen's foot (site kit 1.17.2). Each SQL Server says `N / M databases`, M being
  the user databases the instance reported.
- An Oracle 8i target behind its bridge answered only `run-sql`: every other command that runs SQL on it (MCP
  `read-instance`, `read-object`, `list-objects`...) said the bridge's secret was not stated. `read-instance` reads 8i's
  own views there, and its `errorlog` names the alert log's file.
- `server-metrics.html`: the clock is a small fact in the verdict's card (offsets by SQL and by the OS, zone, NTP;
  the detail on hover) instead of a full-width block.

[Unreleased]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.8.0...HEAD
[2.8.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.7.0...v2.8.0
[2.7.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.6.0...v2.7.0
[2.6.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.1.0...v2.6.0
[2.1.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.0.0...v2.1.0
