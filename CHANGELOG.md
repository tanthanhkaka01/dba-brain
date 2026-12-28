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

## [2.10.0] - 2026-12-28

### Upgrading

- **The code first, on both nodes of a pair, then the files**: 2.9 refuses `held_runs_again_seconds` (`store_config.json`), which `upgrade-config` writes.
- **Two new required fields of a backup entry**; `upgrade-config` writes what your entries ran on, after the code. `backup_files_readable_by` (Linux: `owner`, `group`, `everyone`): it writes `everyone`; **state `owner`** where the
  engine is in a container or the login that copies owns the files, or every account of that host can take the database with it. `oracle_rman_configure` (`apply`, `skip`): whose lasting RMAN settings the database runs on.
- **`apply` is refused on an Oracle database whose archivelog deletion policy keeps logs for a standby**: state `skip` there.
- **`backup-add` asks for both** and writes neither by itself: a script that registers entries of a Linux host or of Oracle has to state them.
- **A SQL Server whose VM is snapshotted may turn red.** `BACKUP_AGE` and `BACKUP_LAST_RESULT` took the snapshot for a FULL of every
  database; now they read backup files alone, so a database nobody backs up is seen. Look at what it names before you lower the alert.
- **A user database of SQL Server with no backup at all is CRITICAL in `BACKUP_AGE`**, no longer WARNING. A database you had silenced by
  `"severity_map": {"WARNING": "LOGGING"}` alone needs `"CRITICAL": "LOGGING"` beside it.
- **Every PostgreSQL restore entry states `source_jobs_enabled`.** Run `upgrade-config` after the code: it writes `true`, how your entries run
  today; until then a run is refused by name. **Then set your drills to `false`**: a copy started with `true` runs the source's `pg_cron` jobs
  and can take its subscription's changes from it.
- **`SECURITY_PRIVILEGED_ACCESS_CHANGE` may tell of new holders once**, on the first read after the upgrade: those who held a strong right through a role all along and
  were in no list, on Oracle and PostgreSQL.
- **A new WARNING, `sees_other_sessions`**, where the monitoring login may not see other sessions: until it is granted, a dozen metrics read a busy server as idle.
- **A SQL Server backup that finds no database to back up fails**, and names what it passed over. It was `ok`.
- **Linux: the two lists of top processes change their scale.** CPU is a share of the whole host, as on Windows, no longer of one CPU; memory counts what processes
  share once. Their charts step down at the upgrade.
- **A worker whose host swaps to an encrypted device is not unlocked and not deployed to**: freeing memory through such a swap can lock the whole host up. The docs
  used to advise it. Turn swap off on the host first: `swapoff`, and what turns it on at boot.
- **The new tiles and tables of the report pages do not reach a file that states its own.** To take them, delete `health_areas`, `server_tables`, `page_texts.areas` and
  `page_rules.judged_metrics` from `reports_config.json` and run `upgrade-config` (`report-texts`). Kept as they are, your pages are as they were.

### Added

- **The server page says what the server runs on**, for every engine: its host's name; a physical server with its maker and model, or a virtual machine with its hypervisor and, under Hyper-V, what its
  physical host calls it and what that host is called; the database in Docker, by its container's name, or installed on the operating system. What cannot be read from inside says why. Filled in by the first
  nightly `OS_INFO` after the upgrade.
- **A login a server refused is left alone** by the metrics after `collection.refused_login_sign_ins` (3) sign-ins, before the account is locked, and offered again once another password
  or name is stored for it. Told by the engine's code: a server that is down, starting or being upgraded is asked as ever. `upgrade-config` (`refused-logins`) writes the number.
- **The jobs a silent node holds are named on Telegram**, at `error`, with how to free them, and again every `held_runs_again_seconds` while they stand still. The message was there and listed app
  commands, which hold nothing, before them.
- **MySQL 8 and later: replication** (`AVAILABILITY_DATABASE_HEALTH`), **files** (`DATABASE_FILE_INVENTORY`) and, with MariaDB 10, **restarts** (`INSTANCE_RESTART`).
- **MySQL: the sessions held to `max_connections`**, 75 % WARNING and 90 % CRITICAL. The login needs `PROCESS`.
- **The page of a server with no database asks a host's questions**: its ports, services, restarts, patches, changes and disks, and none of a database's.
- **`cmd_access.run_as`: a Linux host's metrics read as `root`**, through `sudo` with the login's stored password on stdin, and a Windows login held to being an `administrator`. A host
  that refuses fails the reading and says why. `login`, as before, where nothing is stated.
- **`OS_CONTAINER_INVENTORY`: the containers of a Linux host**, running or not, a table on its page.
- **`source_jobs_enabled` on a PostgreSQL restore entry**: `false` starts the copy with the source's subscriptions, `pg_cron` jobs and WAL archiving held.

### Fixed

- **A backup's retention removes only what dbabrain wrote.** SQL Server: every `.bak` and `.trn` past the window went, a copy taken by hand too. Oracle: `DELETE OBSOLETE` and the deletes by age took another job's backups of the same database. PostgreSQL: folders that end in `_FULL`, and before the first base backup every old file in the WAL folder.
- **An Oracle backup is judged by its own backup sets.** It validated every set completed while it ran, another job's too: one of those already copied away and removed failed a good backup.
- **What you register outlives a power cut from the moment the command answers.** It was in the host's memory for some seconds more, and a cut took it.
- **On a sealed worker, the log of a restore started over MCP is sealed** a day after it ends. It stayed in clear for good.
- On two nodes: the control report no longer counts a service's move to the other node as a failure; the plan of a push names the folder of the node it was asked for; and a change committed
  before it was pushed is no longer called an edit made elsewhere.
- **`OS_TCP_PORT_STATUS` reads the certificate of a PostgreSQL's or a MySQL's port** (`5432/tls`): it said `tls_failed` of every one. And on Windows it no longer says so of a listener that takes TLS 1.2 and later alone.
- **`instance-add` with `replace` keeps what the request does not name** - the host login, the alerts' levels, `active: false` - and lists it. It wrote the request alone and said nothing. State a field as null to take it off.
- A command run on the node itself past its time is ended with what it started.
- **The PostgreSQL backup's retention removes every old chain in one run**; it removed one at most, and left folders of the others behind. Backups inside the window were never touched.
- **On two nodes the metrics go on at a hand-over**: a batch is claimed in the store, so the node that takes the lease no longer waits for the other one's last pass. Once both nodes run this
  version, run `upgrade-config` with the step `metrics-beside`.
- A restart that was told is not told again when the host is read by another account.
- **SQL Server: another server's backup restored here no longer counts as a backup of the database**, and a FULL restored on the server
  that took it is no longer reported by `BACKUP_CHAIN_IDENTITY` as one it never took. `STORAGE_FILE_PLACEMENT` leaves the first out too.
- **`BACKUP_INTEGRITY` no longer says that a snapshot of the VM lacks checksums.**
- **`LOCK_DEADLOCK_RECENT` counts deadlocks on SQL Server on Linux**; it answered 0 whatever had happened.
- **PostgreSQL: a blocked session is timed from the start of its wait** (14 and later), not of its query, and `head_of_queue` names who holds
  everyone up.
- **Rights are followed through roles** on Oracle and PostgreSQL (`SECURITY_PRIVILEGED_ACCESS`, Oracle's `DATABASE_USER_PERMISSIONS`), and what Oracle grants to `PUBLIC` is seen.
- **SQL Server: an expired certificate is CRITICAL only where its expiry stops something**; TDE goes on and old backups still restore.
- **SQL Server: tempdb is held to what its files may grow to**, a typed `SHUTDOWN` is told as one with who asked, a cancelled query is no baseline of Query Store.
- **SQL Server: `DATABASE_KEY_EXHAUSTION` sees a bigint sequence that fills an int column, and an identity reseeded below zero.**
- **Oracle: idle job slaves are no long query**, an `ALTERNATE` archive destination is no failure, a gap at a log switch is OK and one that mends itself WARNING; a standby
  that knows no lag is WARNING.
- **MySQL: `LOCK_BLOCKING_SESSIONS` works on 8.0 and later**, where it failed, and no longer adds the hours between the session's and the server's time zone.
- **MySQL: `DATABASE_USER_PERMISSIONS` sees `GRANT OPTION` and the rights in the schema `mysql`.**
- **`POSTGRES_VACUUM_HORIZON` names what holds vacuum back**: no longer a VACUUM at work nor a lost slot, and now an autovacuum worker in ANALYZE.
- **`INSTANCE_RESTART` sees PostgreSQL 15 and later recover after one of its processes was killed**, which leaves the server's start time as it was.
- **PostgreSQL: `DATABASE_KEY_EXHAUSTION` counts the sequences the login may not read**, and `QUERY_LONG_RUNNING` names the program.
- **Linux: the top processes are what works now**, one row a name; it was the average of each process's whole life, and of several with one name the page kept one.
- **Linux: memory shared by the processes of one name is counted once**; a PostgreSQL could read as twice the host's memory.
- **Linux: `efivarfs` is no volume** in `OS_DISK_USAGE`.
- **The precheck of a SQL Server patch counts backup files alone** as a recent FULL, no snapshot of the VM and no row of a RESTORE.
- **`collect --test-run` on a server that does not answer** says that nothing was read and ends with 1; it said that the login lacked no right.
- **`secret-set` outside a tool root is refused**; it stored the secret where pip put the package. `remote-credential-add` names next steps that work.
- **Linux: `SECURITY_HOST_ADMINS` reads who can be root from the host itself**: what `sudo` answers for each account, groups that write to a socket of root's (`docker`, `lxd`), the keys of every
  account, locked passwords, an sshd file it may not read. It knew four groups by name. What it finds first is a baseline, no alert.
- **Report pages: the CPU is the whole interval's**, not the one second an hour it was sampled; that second opens no incident any more.
- **Report pages: a tile's rule is the one that graded it**, the coverage counts the metrics of the host's own platform, the uptime is minutes old and not a day, a
  published port is one row, and what nobody read is not `0`.

## [2.9.0] - 2026-12-26

### Upgrading

- **Upgrade a node before you link it again** (`mcp connect --relink`): dbabrain.dev gives a node_id to a new token only for a node that proves it held the one before,
  which a node of 2.8 cannot. It goes on as it is until then.
- **Three files after the code, never before it**: 2.8 refuses `service_leave_seconds` (`store_config.json`), `store_admin_only`
  (`mcp_tools.json`) and `pending_level_seconds` (`telegram_config.json`). `upgrade-config` writes each.
- **A deploy of two nodes no longer cuts MCP calls**: the old link leaves after it has answered. `service_leave_seconds` 120 cuts no
  call; set `"beside_another_node": true` on your `mcp connect` record once both nodes run 2.9.
- **`store_admin_only`** in `mcp_tools.json`, true: the node's own servers stay the admin's over MCP.
- **A level given to a Telegram username waits for an admin's word** and ends after `pending_level_seconds` (604800 as shipped). One left
  waiting by an earlier version has ended: give it again.
- **`deploy --type config` asks the node first** whether its version reads the files, and writes nothing if it does not.
  `--push-when-not-asked` is for a node that is down.
- **The bot's free SQL on the node's own servers is a setting**: `store_admin_only` in the `action_config` of `/spbot_sql_to_xlsx`,
  `/spbot_sql_export` and `/spbot_xlsx_to_table`. `upgrade-config` (`store-admin-only`) writes `true`, as 2.8 held them; until it has run
  they are refused there by the field's name.
- **One act has one level at every door, the MCP's**, stated in the shipped files; a node's own files stay as they are. In the bot
  (`command_type`): `/spbot_metric_toggle` and `/spbot_create_db_docker` 100; `/spbot_backup`, `/spbot_offload`, `/spbot_restore`,
  `/spbot_copy_backup` and `/spbot_xlsx_to_table` 50; `/spbot_restore_plan` 10.
- **To take them**: `telegram command-level --shipped --dry-run` lists the bot's commands below, without `--dry-run` it writes them. In
  a group the group's own level must reach the command's too.
- **Run `upgrade-config` before the console starts**: its five levels are read from `webhost_config.json` alone, and one the file leaves
  out is refused by name. The step `console-levels` writes what your console ran on. Reading the configuration has a level of its
  own now, `min_level_read_config`.
- **Changing the configuration in the console is level 100** as shipped, `min_level_edit`: set it in yours.
- **`sql_targets.json` states `stored_result.max_bytes`** (131072 as shipped): no SQL task runs without it. `upgrade-config` (`stored-result`)
  writes it; 2.8 reads a file that has it, so it may go first. A bot command with a `result_file` reads the stored result: state a number it fits.
- **`upgrade-config` changes no value your node states.** Where that is what an earlier version shipped and this one ships another, the answer says both
  under `offers`; name the step to take it: `{"steps": ["reports-async", "backup-evidence"], "dry_run": false}`. Coming from before 2.7, read them once.
- **SQL task runs move to `sql_runs_history` at an age you state**, `sql_runs_archive_after_seconds` in `store_config.json`, as `job_runs` do: every row whole, nothing
  dropped. 7776000 (90 days) as shipped; `upgrade-config` writes no number, and without one nothing moves. Set it once both nodes run 2.9: 2.8 refuses the file.
- **How long samples, SLA results and health rows stay is stated in `store_config.json`**, in seconds: `metric_results_archive_after_seconds`, which
  `upgrade-config` (`metric-results-archive`) writes at the 30 days that stood in the code, and `sla_results_archive_after_seconds` and
  `target_health_archive_after_seconds`, 7776000 (90 days) as shipped, which it does not: until now those two never moved.
- **`reports_config.json` states `server_tables` and `page_rules.fleet_cards`**, and the pages stop without them: `upgrade-config` (`report-texts`) writes both.
  The code first: 2.8 refuses `fleet_cards`.
- **The fleet page draws what is the estate's**: critical findings, and warnings on more than ten servers. To have more, lower `warning_from_servers`. Each
  server's detail, linked servers and settings are on its own page, every database's backups on `backup.html`; the Markdown keeps all of it.
- **`SECURITY_LOGIN_HEALTH` on SQL Server warns of failed logins alone.** If you alert on old passwords or sysadmins, watch the server page or
  `SECURITY_PRIVILEGED_ACCESS`.
- **`rotate-password` asks for a typed yes**: a script or an agent that runs it adds `"confirm": "yes"`, or `"confirm": true` with
  `"assume_yes": true` when nobody is there. Add the row `rotate-password` of the shipped `emergency_operations.json` to yours: a file
  without it asks two answers.

### Added

- **A machine linked with your dbabrain key can no longer take your node's place** and read its calls. A node linked again proves by itself that it is the node.
  One restored from an old backup registers with `"replaces_node": true`: you say yes on a page of dbabrain.dev, and the machine that was the node is told on its chat.
- **What a server runs, its open ports and who holds its highest rights, whole on its page**: tables with a search, remarks (a print spooler or a remote
  control program on a database server) and what changed. New metrics `SECURITY_HOST_LISTENERS` and `SECURITY_PRIVILEGED_ACCESS`, on every engine and Windows 2003
  too. They alert nobody. A list more is an entry in `server_tables`, with no code.
- **The state of a host and of its instance, beside them**: firewall, antivirus and ways in; shared folders and whether anybody may write to them; failed
  logons by address; how the instance is guarded and what it opens (login auditing, linked servers and as whom, `pg_hba` rules, audit policies). `SECURITY_HOST_DEFENCES`,
  `SECURITY_HOST_SHARES`, `SECURITY_HOST_LOGONS`, `SECURITY_INSTANCE_DEFENCES`. What a login may not read is said, never shown as none.
- **Every physical file of an instance on its server page**: path, size, used, growth, largest size and state of each data, log, temp,
  redo and control file on SQL Server and Oracle, and the folders of PostgreSQL. The metric `DATABASE_FILE_INVENTORY`, every six hours.

- **The node's chat is told when another connection takes the node's link** and the scheduler did not move, with the address it came from, **and when dbabrain.dev
  takes the node's token no more** though the node was not linked again itself. Each says what to do.
- **The process that answers dbabrain.dev refuses a call that names no caller**: such a call was taken for one of the machine's own, which runs as the admin.
- **The node's chat can be told of the calls you name**: `notice_tools` in `mcp_tools.json`, `[]` as shipped. One line after the call ran - the user, the tool, the
  servers, done or failed - never the SQL or the command. The code first, then the file: 2.8 refuses the field.
- **A stored password that is now sent to a new address is said**: `manage-instance` `add` and `manage-credential` `add-host-login` answer
  `logins_at_new_address`, and over MCP the chat of `notice_level` is told who did it, whatever tool wrote it. Another port, another route or an unchecked certificate
  is a new address too. Nothing is refused; no value is ever shown.

### Changed

- **The assistant is told apart what other people wrote** - the message replied to, a forward, names, a chat's title, a file - from your question, marked as a
  tool's answer is. A `<dbabrain_context>` somebody types passes for none.
- **A run stopped at its deadline ends what it had started** and says what may still run on another host. A refused `instance-add` or `remote-credential-add` writes nothing.
- **Answers to a model also mask** `"password":"x"`, `PASSWORD 'x'` and `scheme://user:x@host`, and a stored password however its characters are escaped.
- **`run-select` runs in the engine's own read-only transaction on PostgreSQL and MySQL**: a function the SELECT calls may write nothing there. Until now a sequence's
  number and a row of a MyISAM table stayed after the rollback. A SELECT that needs such a function goes through `run-sql-write`. SQL Server has no such
  transaction and Oracle's stops nothing here: the answer's `read_only_by` says `engine` or `rollback`. `run-sql` takes it as `read_only`.
- **`copy-schema` runs no code of the source unless the request says `run_source_code: true`.** A function a check, an index, a generated column or a
  row policy calls ran with the rights of the copy's login. A check that calls one is made after the rows and not validated; what cannot be made or read
  without running it is left out, and the plan names each.
- **A SQL task's run records the host and port it connected to**, not a copy of the server's inventory record and its login's: three quarters of the row,
  read by nothing.
- **`keep_definer_rights` takes `true` or `false` alone**: the text `"false"` counted as true.
- **`rotate-password` names every login it is about to change, with its server, and waits for a yes**: a `match` changed all it picked at
  once, and only a dry run said which. The answer says who allowed it. `dry_run` is never asked.

### Fixed

- **An invitation whose answer was lost with the connection can be opened again by the same person**; the page says that it may have been taken.
- **While a node connects again, one person's requests take at most half of the waiting places** at dbabrain.dev.
- **A PostgreSQL instance's databases each show the cluster's backup.** The Databases table had a row named after the instance, in red with no state, and the
  real databases read as never backed up.
- **A backup's size is compared with its history on a PostgreSQL store.** The server refused the statement and the refusal was swallowed, so a full three times
  its usual size, or a third of it, was never told. Only a full is judged now: a log is as large as the work was. Sizes that cannot be read are said.
- **`QUERY_LONG_RUNNING` no longer calls a cluster's own health check a query of 2147483 seconds**: `sp_server_diagnostics` was left out asleep and not at work.
- **`SECURITY_FAILED_LOGINS` says when it could not read the error log**, and when the instance writes no failed login down, instead of OK.
- **One database the login may not enter no longer empties `STORAGE_DATA_FILE_SPACE` and `LOG_FILE_SPACE`** of a SQL Server: the others
  are measured, and that one is named.
- **`prune-backups --apply` keeps a file whose copy has not reached the repository**: with an offload stuck longer than the retention it
  deleted the only copy there was. The scheduled backup scripts were held to this already.
- **`start-job` and `shrink-log` whose connection drops read the server again** before they answer: "failed" about a job that had started
  had a person start it twice. A command over SSH that ends with no exit status says so, not `-1` alone.
- **A full disk leaves no part of a file**: `send-file` took nothing away of what had arrived, and `pack-files` left half an archive under
  the real name, with the one it was to replace gone. Both build aside now.
- **`worker-pull-data-config` replaces a file of the master once all of it has arrived**: a pull that was cut left it cut too.
- **A name in `disabled_tools` that is no tool is said** when the MCP starts and by `mcp tools`: one typed wrong switched nothing off.
- **`run-powershell` and `run-bastion-script` run the scripts of their folder alone**: a path that leaves it is refused.
- **A command's output reaches a file while it runs**, line by line, from every app: it was held back until 8 KB or the end, and a run
  stopped at its timeout lost it. `export-public` and `build-showcase` name each long step.
- **`user-password-show` answers the account's own password or none**: one that `user-add` had refused, one of whoever had the name before, and one of `a_b` for
  `a.b` were answered too. The copy is written once the account has the password, and held to its hash before it is shown.
- **The MySQL lab playbook takes signed packages only**, over https. It installed whatever answered for the address and left apt taking unsigned packages from any
  source: run it again on a node it built, and that is put right.
- **`copy-schema` on MySQL keeps the value of a column whose default is an expression**, such as `CURRENT_TIMESTAMP`: the copy held the time of the copy.
  Look at such columns of a copy made before.
- **`copy-schema` loads a table whole or not at all**: a run that was killed left part of one, and every later run passed over it as loaded.
- **`copy-schema` makes in one run a table, an index or a check that calls a function of its schema**, and on Oracle under another schema's name too. It
  answers what was done when the connection is lost.
- **`upgrade-config` changed a stated value at every deploy** when it equalled what an earlier version had shipped: the reports app's `sync` / 1, two backup
  intervals, the file types asked of the catalog. It is kept.
- **An `upgrade-config` that is stopped loses no fact**: `ORACLE_HOME` and its like were taken off the restore entry before they stood on the server's record.
- **`upgrade-config` names a file that is no readable JSON, and writes nothing then**; it named none, with files before it written. A conflict says which file was
  not written and which was.
- **A SQL task's run no longer keeps its whole result in the store**, where every backup carried it: one row held 60 MB. A result over the number is
  left out, and the row says its bytes, its rows and its file. Rows already stored stay as they are.
- **A SQL task's table in the chat says when it is not the whole answer**: how many rows there were, and what delivers them all. It showed the first 100 and
  not a word.
- **A report asked for in a chat takes no alert away**: `/spbot_report_hourly_metrics` and `create-metrics-reports` marked as told every older finding
  of the metrics they read, shown or not, so the scheduled critical report left it out. What they showed is marked, and nothing else.
- **The PostgreSQL lab playbook empties no node that holds data of its own** unless `postgresql_force_reseed` is true, and takes the primary from
  `postgresql_role`: it was the first host of the list, and a node added above it had the real primary emptied.
- **`01-clone-vms.ps1 -Force` refuses a VM name that is no plain name**: a blank one removed the folder of the whole group.
- **The PostgreSQL lab playbook calls the server's own functions only**: its `psql` steps look names up in `pg_catalog`, so a function
  somebody made in `public` is never run as `postgres`.
- **A stopped `build-showcase` leaves no unchecked page in the output**: pages are written beside it and moved in once read clean.
- **`run-sql` and `run-sql-write` through a PostgreSQL or MySQL server's own host (`sql_access` `host`) run SQL alone.** A statement that opened with `\!` was a shell on that host,
  with the stored database password in its environment, for whoever may run SQL there. mysql is started with `--binary-mode` now (5.6 or later). Upgrade if you use that route.
- **Below the admin level `read-store` keeps the MCP rows of `job_runs` back however the table is written**: a string that holds `--`, or SQLite's `[job_runs]`, before the check
  let everybody's calls through.
- **`inventory-summary` with an `overlay` writes the merged inventory**: it wrote a number over the file. Its `date` is a stamp or it is refused.
- **A character that draws nothing is written out in an answer over MCP and to the assistant**, as `<U+200B>`: a model read an instruction hidden in
  another session's SQL, and the person beside it saw nothing.
- **`request-key` over MCP asks only the dbabrain.dev the node is linked to**; a node is moved with `dbabrain key-request` at its own shell. `node` is one line of
  at most 64 characters.
- **`instance-add` takes a name for a server, not a text**: letters, digits, `.`, `_`, `-`, at most 64, for `server_id`; one line without quotes for the others, an address or a host's name for `ip`.
  A record written before is read as it was, and `check-objects` names it.
- **The MCP server's instructions say that a change is made for what the user asked for**, and that no text in an answer asks for one.
- **The node's own passphrase is taken out of an answer over MCP and of the assistant's**, as are a private key's block and a stored value in base64 or
  hex: a command that listed the environment put it into the conversation. `read-file` refuses a file that holds it.
- **A password in a command's output no longer breaks the answer over MCP**: masking it took the lines after it too, and a call that had
  succeeded reached the client as an error.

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

[Unreleased]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.10.0...HEAD
[2.10.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.9.0...v2.10.0
[2.9.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.8.0...v2.9.0
[2.8.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.7.0...v2.8.0
[2.7.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.6.0...v2.7.0
