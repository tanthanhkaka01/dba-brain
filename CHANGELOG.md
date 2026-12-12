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

## [2.0.0] - 2026-12-04

### Upgrading

- A PostgreSQL store with a big `metric_results_archive`: run `dbabrain db archive-index --apply` before the
  upgrade - it builds the archive's new index without holding writes; the upgrade's own DDL then finds it.
- A PostgreSQL store made before 2.0.0 is refused until it is typed and keyed: stop every writer, run
  `dbabrain db migrate-types` (reads only), then `--apply` - every changed table is rewritten, so try a copy first.
  A SQLite store needs nothing.
- Or `dbabrain db migrate-types --into <schema> --apply`: a typed copy beside the old schema, left as the way
  back; then point `store_config.json`'s `schema` at it.

### Added

- `metric_results_all`: every metric sample, live and archived, as one view for `store-query`; the archive is
  indexed by server, metric and time. The agent guide and the MCP instructions point a past-day question there,
  and to `db-activity`'s `errorlog` view before calling a vanished session finished.

- The container image is published with an SPDX SBOM and a SLSA build provenance (`docker buildx imagetools inspect
  <tag> --format '{{ json .SBOM }}'`); each GitHub Release carries the SBOM as `dbabrain-<version>-image.spdx.json`.
- A license check on every push, weekly and at each release: every installed library is named in
  `THIRD_PARTY_NOTICES.md`, and none is under the GPL, AGPL, SSPL or an unreviewed copyleft license.
- `restore.html`: a calendar of the last year per instance (SQL Server per database), each day coloured by what a
  restore from that day's backups can do now - full or diff, with or without a valid log chain; hovering a day
  names it.

### Changed

- The backup & restore report is two pages, `backup.html` and `restore.html`, grouped by instance (press an
  instance's count for its databases or drills); `backup-restore.html` points to both.
- The report pages wear dbabrain.dev's site kit 1.12.0 around Tabler, its fonts inlined (latin subset).
- Every report page is in the configured `timezone` throughout: the Restores table's run times, index usage's
  *fragmentation read* and the inventory's *sampled* were UTC. README: *Which clock a time is in*.

- Every store column has its type and limit: on PostgreSQL a moment is `timestamptz`, a flag `boolean`, a
  document `json`, money and durations `numeric(p, s)`, names `varchar(4000)`; SQLite keeps its storage
  classes, and both read back as before. Rule R55.
- Every store table has a primary key: `app_command_requests_history` takes `request_id`; an older SQLite
  store keys its archives when it starts, a PostgreSQL one in `db migrate-types`; an id held twice by the same
  row is kept once, one held by rows that differ is named and left.
- A restore's asked moment is UTC, `latest` says when the newest was asked for (it was the word `LATEST`); the
  chain's backup ends and STOPAT are UTC, moved by the source's offset. Telegram's message date is a moment.
- `DBABRAIN_NODE_ROLE`: unset still means `master`, now in the Telegram processor too (it assumed `worker`);
  a word other than `master` / `worker` is refused instead of read as `master`.
- SQL answers to an agent are smaller: MCP answers are one line of text (no structured wrapper), and `run-sql` /
  `run-sql-adhoc` give the rows once without the connection details (`"verbose": true` keeps them).
- `dbabrain --help` shows how to run SQL first; `run-sql-adhoc --help` shows an inline `sql_text` example.
- `run-sql-adhoc` takes the SQL on stdin with `"sql_file": "-"`: no JSON escaping, no file path.
- A `run-sql` statement past its time names `timeout_seconds`, says whether anything stayed committed, and how to
  give it longer, instead of the driver's bare *Query timeout expired*.
- MCP `run-sql` takes a SQL Server read that declares its variables first (`DECLARE @x ...;`, `SET @x = ...;`,
  `SET NOCOUNT ON;`), each held to the same check as the SELECT.
- MCP `query-plan` answers the plan's summary; `"plan_xml": true` adds the plan document itself.
- MCP `run-sql` reads a `sql_file` and checks its text as it checks `sql_text`, on a node that offers `read-file`.
- `trace-session` lists a session that blocks another whatever its age; `min_tran_seconds` filters only the rest.
- `db-activity` has a `deadlocks` view on SQL Server: the last deadlocks system_health kept, a row per process with
  its statement, the locks it held and the one it waited for.
- `dbabrain db store-query` and `db store-schema`: the runtime store's read-only SELECT and its tables on the command
  line, as MCP has them - same limits (`data/mcp_tools.json`), same refusals (a write, a blocked table).
- `db-activity` has an `errorlog` view on SQL Server: the error log newest line first, `log_number` 0 (current) to
  99 and an optional `search`; a login without the right is told the grant it needs (`VIEW ANY ERROR LOG`).

### Fixed

- The daemon measures a run by the monotonic clock: a wall clock set back (a VM's time sync) made a negative
  `duration_ms`, which the typed store refuses - that error stopped the daemon. A length below 0 is written as 0.
- SQL Server instance metadata replay: a login already on the target is left as it is - the bundle's DISABLE,
  server role memberships and server permissions no longer land on it; `replay.logins` says created apart from
  already there, and no longer counts such a login as *created with default database master*.
- SQL Server: a `sql_variant` column holding an integer (`SERVERPROPERTY('EngineEdition')`, `DATABASEPROPERTYEX`)
  no longer fails the whole read with *ODBC SQL type -16 is not yet supported*; it reads as the integer.
- A warning or critical report lists a server's metric once, at its newest reading with how many it had, not once
  per collection: a state that held printed the same line up to six times in one report.
- SQL Server `LOCK_DEADLOCK_RECENT` counts the deadlocks in system_health's files, not its ring buffer only: the
  ring buffer had dropped them, and a busy server read 0 at every collection while its files held dozens a day.

### Security

- Scripts run over SSH or locally no longer hold a secret: the worker's passphrase (`worker-run`, `worker-status`,
  `unlock-worker`, `deploy-code`) and a script's environment values (a backup's database password) go on the
  script's stdin, never into the script file on the host. `run-cmd` takes a `"stdin"`.
- On a worker the daemon holds the passphrase alone: its children, the web console and the MCP connector ask
  its secret broker (`DBABRAIN_SECRET_SOCKET`, which `deploy-code` writes into the compose file) and hold none.
- `dbabrain common sealed-file` seals a tool root's files one by one with age (`sealed/<path>.age`) for the
  node's own identity and an offline recovery key, and opens them; the worker's files at rest move to it next.
- A worker can keep its files sealed at rest: with `DBABRAIN_SEALED_TREE` set, `data/`, `assets/` and `runtime/`
  are tmpfs, opened from the sealed tree at unlock, and every write is sealed back at once.
- `dbabrain control seal-worker` seals a clear worker's files at rest once (a plan unless `--apply`); afterwards
  every deploy, push, merge and pull seals on the master what it sends and opens there what it reads.
- On Linux the daemon dumps no core and its memory is unreadable to its own user; it names a swap device in use and
  sweeps the unlock file at stop. A secret written to a file for a moment goes to `/dev/shm`, never the disk.

## [1.5.0] - 2026-12-02

### Upgrading

- Run `dbabrain common upgrade-config`: it updates the configuration reference file.
- A SQL Server restore entry's `server_metadata.artifacts` now limits what is replayed: list what an entry
  needs if it relied on the whole bundle.

### Changed

- `dbabrain init`: its next steps are AGENTS.md's path - the passphrase, the key (and what runs without one),
  the clock, `instance-add`, the checks, the daemon - no longer a hand edit ended by `encrypt-secret`.
- `dbabrain key-status` with no key also says what runs without one: metrics, alerts, SLA, SQL tasks.
- Container image: `sqlcmd` is Microsoft's MIT-licensed go-sqlcmd, not `mssql-tools18` (its license allows
  Windows only). The image carries LICENSE, NOTICE, `THIRD_PARTY_NOTICES.md` and Microsoft's license texts.
- Metrics: a server that does not connect is one row - `INSTANCE_STATUS` CRITICAL - not a WARNING per metric;
  its other SQL metrics wait for the next pass, and a batch asks a refused target once (1 s, was over a minute).
- AI assistant through dbabrain.dev: one question makes at most 20 model calls, the relay's limit per 10
  minutes; when the relay stops a question, the answer ends with its sentence (when the next call is allowed).
- Backup: step 3 always says the instance's metadata - exported (and where it goes), failed, off for the entry,
  or inside the backup for PostgreSQL and Oracle. Step 5 warns when a bundle is kept on the node only.
- `dbabrain control bump-version`: MINOR and PATCH never pass 99 - one more carries into the part before it
  (2.87.99 -> 2.88.00).
- `export-instance-bundle` also carries the bundle, sealed, to the entry's `server_metadata.repository_path`, so
  a restore from the repository need not wait for the next FULL (`--no-carry` keeps it on the node).

### Fixed

- `encrypt-secret` refuses to replace a store holding secrets the plaintext file does not (`"force": true`
  to do it anyway); the Telegram "no bot token" answer and init's notes name `secret-set` instead.
- `list-backups` and the other backup-restore reads no longer print a CRITICAL key line on a node with no key.
- `ops-status` answers whether the apps ran on time when no Telegram group is configured; nothing is sent.
  An app held back for a dbabrain key is "waiting for a dbabrain key", not overdue.
- Telegram: README step 6 and the "no bot token" answer include `use-bot`, without which a stored token is
  never used. `dbabrain mcp call`'s help says the arguments are `{"request": {...}}`.
- `instance-add`: its next step names `dbabrain common check-secret` for the login just stored; it named
  `dbabrain common.cli run-sql`, which does not exist.
- A restore asked for with no dbabrain key says the run goes on; it said the run had already happened.
- With no dbabrain key the metric alerts reach Telegram again: `reports run-scheduled` runs the two alert
  reports alone (the other reports still need a key); until now nothing was sent.
- `ops-status` (APP-CONTROL) answers when Telegram groups exist but none carries `control`; it failed every
  minute on a node set up as the Telegram guide says.
- `remote-credential-add`'s next steps name `dbabrain common check-secret` / `host-facts`, which exist.
- `backup-add` / `restore-add` with no request print their help on a node with no key.
- `restore-add`: a PostgreSQL / Oracle drill takes `db_type`, the engine's restore script and `target_container`
  from the inventory; its help shows that shape. A drill registered without the container restored on the host.
- `check-secret {}` no longer fails on the node's dbabrain key or the assistant's Anthropic key: not logins.
- `backup-add`: its help names `databases` / `all_databases`, required on every job; a job without them is told
  the two fields instead of "Run upgrade-config".
- The AI assistant's and the MCP server's masking no longer takes the next line for a password's value: an
  answer lost `Remove-Item instance.json` after "it holds the password:".
- The AI assistant: a question that failed before any model saw it (a wrong own key) is no longer carried
  into the next question, which answered both.
- SQL Server: the instance export of a SQL Server 2008 source carries its server role memberships; it read
  two columns that came in 2012 and exported no server roles at all.
- SQL Server restore: the metadata replay applies only the entry's `server_metadata.artifacts`; it applied
  every artifact of the source's bundle (`sp_configure`, credentials ...) and names what it left out.
- SQL Server restore: a login whose default database is not on the target is created with `master` and named;
  it failed, orphaning its users. A login already there with another SID is named, no longer silent.
- SQL Server restore: step 3 / 9 say what was replayed, each failure with its error and logins, and the
  evidence file; it said only "blocked by replay.logins". A dry run lists the metadata steps. A Windows login
  local to the source machine is said as skipped for that reason, not as "unsupported on this edition".

## [1.4.0] - 2026-11-30

### Upgrading

- A restore entry stating `integrity.engine_verify_before_restore: true` is refused: state `false`.

### Changed

- Restore: an entry stating `integrity.engine_verify_before_restore: true` is refused - no restore ran that check.
  State `false`; each staged file is already held to its backup-time SHA-256 and restored `WITH CHECKSUM`.
- Restore: a SQL Server backup onto an older major version is refused before the copy, by the inventory's
  `major_version` of the source and the target.

### Fixed

- MCP: a call by a tool's former name (`store_query`, `list-databases` ...) answers which tool to call over the
  protocol too, as 1.3.0 said; a client opened before the upgrade was answered `Unknown tool`.
- Restore: SQL Server's `DBCC CHECKDB` keeps to `checkdb_timeout_seconds`; it ran with no limit.
- Restore: `restore-by-id` started by hand takes its run claim - it could run beside the scheduled restore of
  the same entry, and the entry's `time_window.timeout` did not apply to it.
- `dbabrain --help` lists `key-request`, `key-renew` and `key-status`; `key-request --help` says which MCP
  tools need a key.

[Unreleased]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.1.0...HEAD
[2.1.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.5.0...v2.0.0
[1.5.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.3.0...v1.4.0
