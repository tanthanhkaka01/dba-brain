# Changelog - older versions

The versions [`CHANGELOG.md`](../../CHANGELOG.md) no longer carries: it keeps the last 4 released
versions, and at each release the oldest of them moves here, unchanged. Newest first, as there.
Each version's evidence is in its notes beside this file, `vX.Y.Z.md`.

From 0.40.0 a version is written short: what to do on upgrade first, then a line or two per
change. Versions up to 0.39.0 keep the longer form they were released with.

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

## [1.3.0] - 2026-11-27

### Upgrading

- An MCP client that names tools - an allow list, a prompt, a `disabled_tools` entry - uses the new names:
  `restore`, `list-objects`, `check-config`, `sqlserver-cu-check`, `store-schema`, `store-query`. An old name
  in `disabled_tools` still switches its tool off; a call by an old name answers the new one.

### Changed

- MCP: `delete-verified-file`, `delete-empty-folder` and `key-renew` are no longer tools of their own - their
  plurals take a one-item list and `key-request` renews; a call names the tool that does it. `prune-backup-files`
  is marked read-only: it only answers a plan.
- MCP: commands too alike are one tool with one field choosing - `restore` (`step`), `list-objects` (`kind`),
  `check-config` (`check`), `sqlserver-cu-check` (`check`), `list-backup-files` (`action`). A call by a
  command's own name answers the tool and the value; an old name in `disabled_tools` still switches it off.
- MCP: `store_schema` / `store_query` are `store-schema` / `store-query`. `add-sql` is not a tool (use
  `sql-command-add` + `sql-target-add`), nor are `ask` and `authorize`, which need a person at a terminal.
- MCP: each tool's description is its own text - what it does, then which sibling to use instead; the
  `dbabrain common.cli` prefix is gone. 94 tools, down from 108.

### Fixed

- Offload: the repository check no longer fails on files another offload of the same server wrote while the
  folder was being listed - it waits for the next pass, as it does when that offload was already running.

## [1.2.0] - 2026-11-27

### Changed

- MCP: each tool's description opens with what that tool alone does - tools that share a request, such as
  `table-info` and `query-plan` or the `smb-*` tools, no longer open with the same sentence.
- MCP: a tool's input schema states its request's fields - type, allowed values, bounds, what each is for,
  which are required - and `server_id` leads; the description no longer lists them.
- MCP: a tool's description is its own sentence only; how a server is named and what an emergency operation
  takes are said once, in the server's instructions.
- An unknown `server_id` names `list-targets` beside `/spbot_list_server_id`, so an MCP client is pointed at a
  tool it has.

### Fixed

- Telegram: a 5xx, a timeout, a reset or a TLS failure no longer marks a queued message failed - the row
  goes back to the queue and the next pass sends it; the bot's run says Telegram was not reached.
- `dbabrain mcp call` and `mcp tools` print any character on Windows: a redirected answer is UTF-8.

## [1.1.0] - 2026-11-25

### Upgrading

- An Oracle bridge's secret (`sql_access.secret_ref`) is read from the secret store only, no longer from an
  environment variable of that name: store it with `secret-set` if it was there.
- `LOCK_TRANSACTION_HOLDERS`: the item `lock_scan_skipped` is now `lock_scan_sampled`, graded by its holders;
  four new `sql_settings`, and `lock_scan_skip_above` 1,000,000. Upgrade the code before a `metric_definitions.json` that states them.

### Added

- `table-info`, `object-source`, `db-activity` and `query-plan`: a table's columns and indexes, an object's text,
  what a server runs now, and a statement's estimated plan - compiled, never run. Each is an MCP tool too.

### Changed

- MCP: every command stays a tool; a request can no longer state how a server is reached (`sql_access`),
  put unread text into `run-sql`'s statement, or write a file outside the node's output folders.
- MCP: `metric-batch` takes a `server_id`; it runs no command where `run-cmd` is switched off and only
  reads where `run-sql-write` is. `metric-batch`, `guide` and `inventory-summary` say they change something.
- MCP: `read-file` reads no secret file of a node and answers no file holding a stored secret.
- A login a node fills in goes only where its inventory's `sql_access` sends it.
- MCP: `run-sql` is no longer marked read-only. It runs with the rights of the login the node stores for the server,
  DML and DDL included; its SELECT check guards against a mistake. A login with read rights keeps it to reading.
- MCP: `dbabrain mcp serve` and `call` start without a dbabrain key. Tools that only read answer; a tool marked
  destructive says how to get a key. `connect` still needs one.
- `LOCK_TRANSACTION_HOLDERS` above its limit samples the locks instead of skipping them, so the holders are
  named at any number of locks; CRITICAL is a holder's age or who waits on it, no longer the count.

### Fixed

- `seal-ssh-key` without the `[ssh]` extra names the extra to install instead of `Need bcrypt module`.
- A new install's `check-references` says the assistant's chat is not configured yet, instead of dangling.
- `LOCK_TRANSACTION_HOLDERS` no longer writes a row per lock into tempdb while it reads them, which held up other
  sessions when a server held more than a million write locks: they are grouped as they are read.
- A path on a Windows share that holds a quote is refused instead of ending the `smbclient` command it is in.

## [1.0.0] - 2026-11-22

### Upgrading

- **Reports, backup / restore, SRE, the MCP server and the assistant now need a dbabrain key** - free,
  from dbabrain.dev after an email sign-in: run `dbabrain key-request` before upgrading a node that
  makes backups. Without one, metrics, instant alerts, SLA and SQL tasks keep running.
- `ai_assist.json` gains `provider`: `upgrade-config` writes `anthropic` (your own key, as before); a new
  install ships `dbabrain` - the assistant on, answering through dbabrain.dev once the node has a key.
- The runtime store's `repository_keys` and `backup_certificates` move to schema 2 (three retire columns;
  one active row per key) on their first open.
- The worker's daemon now starts locked and runs nothing until the master hands it the passphrase:
  run `control unlock-worker` after every restart or reboot of the worker. The first `deploy-code`
  rewrites the compose file's `DBABRAIN_SECRET_KEY` entry into `DBABRAIN_UNLOCK_FILE`.

### Added

- `dbabrain key-request` / `key-renew` / `key-status`: a signed key from dbabrain.dev for 14 days, read
  offline; warnings 7, 3 and 1 day(s) before its end (14 too for a longer key), then 3 days of grace; a restore you ask for
  always runs.
- The assistant can answer with no Anthropic key of yours: `"provider": "dbabrain"` in `ai_assist.json`
  uses the AI through dbabrain.dev - free, $1 a month, Claude Haiku 5.5 at effort medium.
- `seal-ssh-key` encrypts an SSH private key in OpenSSH's format, its random passphrase in the secret
  store and named in `data/ssh_keys/passphrases.json`; every SSH login finds it by the key.
- `control rotate-passphrase` changes the secret store's passphrase on the master and the worker in one
  run: the runtime store's age keys and backup certificates are re-sealed as new rows, the old ones kept
  as retired.
- `worker-status` ends with the worker's secret hygiene; a worker node's `key_file` in `config.json`
  makes the control commands log in with that key.

### Changed

- `control worker-status` reads the worker through `db.cli node-status`; `python -m dbabrain.jobs.status`
  still answers, the same report.
- The pages and docs say what dbabrain sends: no telemetry; with a key, a daily check of it with
  dbabrain.dev; the AI through dbabrain.dev only when used.
- The passphrase is no longer in the worker container's environment, where `docker inspect` showed it
  and the container's configuration kept it in clear on the host's disk. `worker-status` and `worker-run`
  pass it on stdin, not on the host's command line.
- A deploy leaves one dbabrain on the worker: every other image, the image tar and the pre-deploy copy
  of `data/` are removed once the new container runs (`control worker-prune` does it by hand). A
  rollback is a rebuild of the previous version.

### Fixed

- An offload pass reads which copies are sealed in one query, not one per file ever encrypted: on a
  15-minute LOG entry with ~10,000 encrypted files a pass took 13 minutes and the source files waited
  about two hours to be deleted, longer each day.

## [0.41.0] - 2026-11-18

### Upgrading

- Run `dbabrain upgrade-config`: it writes `server_metadata.enabled: false` into every restore entry that
  states none, `source: "node"` where one replays metadata, and `repository_path: ""` on backup entries.
  It also writes `record_chain` on Oracle backup entries: `true` where they offload, `false` elsewhere.
- The backup catalog moves to schema 10 (a column on `backup_runs`) on its first open.
- State `oracle_sid` on every Oracle backup entry: `upgrade-config` cannot know it, and an entry without one is refused.

### Added

- A restore reads its instance metadata from the node, a server's folder, or the repository
  (`server_metadata.source`, `server_id`, `path`).
- A backup carries its instance metadata to the repository, sealed with age
  (`server_metadata.repository_path`).
- An Oracle restore reads from the repository, newest or to a point in time, by the RMAN chain recorded
  after each backup (`record_chain`).
- `entry-remove`, `credential-remove`, `instance-remove`, `report-server-remove` retire a server one record at a
  time, the deepest first: each removes one record and is refused while anything in `data/` still names it.

### Changed

- A backup says ten steps, one message each: the process started, the backup on the server started
  and done, the copy, the encryption, its plain files cleared, the repository's upkeep, the process done.
- FULL, DIFF and LOG send the same messages; which reach a chat is each job's `notify`
  (`logging_on_run.enabled: false` keeps a job to its errors).
- A backup's files are copied right after it, in the same workflow pass; the `offload` pass takes only
  what a backup left (a retry, files past `offload_files_per_pass`, an encryption still running).
- A restore says eleven steps: started, copy, metadata before, certificate, each full and diff a start and
  a done per database, each log its own message, check, metadata after, plain files cleared, done.
- A step that does not apply to a restore (no certificate, no diff, in place, PostgreSQL / Oracle) is
  still said, with why; a failed restore names the step it stopped at.

### Fixed

- `restore-by-id` with `dry_run` plans an entry that restores from the repository; it refused it for want of
  the backup catalog, which the real run had.
- A restore's last message says the plain files' size as step 10 does, not in raw bytes.
- An Oracle restore's dry run names its steps.
- An Oracle backup catalogues only the pieces it wrote: a second level 0 in a folder no longer fails on the
  pieces RMAN's crosscheck listed, and a deleted piece is no longer catalogued.
- A restore's metadata steps say each warning of the replay, not only `WARN`.
- An offload is claimed across every node: a run by hand and the worker's pass no longer offload one backup twice.
- A sealed instance bundle at a backup entry's `repository_path` no longer fails its server's repository check.
- An Oracle backup states its SID (`oracle_sid`) and is held to the instance that answers before RMAN runs.
- The Docker image carries the MCP SDK (`mcp`, `websockets`), so a container node can run `dbabrain mcp connect`.
- `common secret-remove` removes one secret from the encrypted store (and the plaintext source), only when the
  request states the value it holds; stdin only, as `secret-set`.
- An MCP node reads its secret store again when the file changes: a secret pushed to a running node is usable at once.
- `dbabrain mcp connect --wait-for-link` runs a node as a service: it waits for a token linked by hand and never asks
  for a code; a link that expires ends in a sentence instead of a traceback.
- A PostgreSQL base backup is catalogued file by file, each its own row; the WAL job records the backup-history
  file too, so a restore from the server finds every file it copies.
- An Oracle or PostgreSQL point in time is read in the source database's clock, asked of it; a moment that
  needs an unknown clock is refused instead of taken as UTC.
- An Oracle restore from the repository reads the folder that holds the chain it chose: an entry offloaded
  before its SID was stated has copies under `database/` and under the SID, and every restore was refused.
- `secret-remove` is refused while a login or an entry still names the ref.
- `run-sql-adhoc` and `run-cmd-adhoc` take `confirm_target`, the second answer where a node's ladder prices
  the operation at two; without it such a write or command could never be answered off a terminal.
- The backup & restore page keeps every full: its logs are a closed block of their own, read per server from
  a file beside the page; the page went from 11.8 MB to 1.7 MB and fits a 1366 px screen.
- A copy restored from the repository is shown on its backup's row, not as a file of the repository's own.
- The Restores table says one line per outcome (*12 databases: stopped at ...*), the names folded under it.
- Recoverability folds drills no longer configured and servers no longer registered away as history, draws Tier
  and State only once a drill states a tier, and asks a database in SIMPLE recovery for no log backup.

## [0.39.0] - 2026-11-16

### Changed

- **`overwrite_existing` is required on every restore entry, and off unless set.** An entry that states
  none (or something that is not true or false) is refused inside its own run, by name. **To do on
  upgrade:** run `upgrade-config` - it writes `false` into every entry that states none, never `true`; an
  entry meant to replace a database on its target states `true` itself.
- **Without `overwrite_existing: true` a restore now replaces nothing - on every engine.** SQL Server:
  a database of the name it lands under, **in any state** (it was ONLINE only), stops the restore
  before anything is copied, and the RESTORE carries no `REPLACE`. PostgreSQL and Oracle read the
  field for the first time: a target data directory holding a cluster with databases or relations of
  its own, or an Oracle database holding segments of its own schemas - or one that cannot be read -
  stops the restore before the target is touched. `true` replaces, as before. **To do on upgrade:**
  a drill that runs again over its own last restore (any PostgreSQL or Oracle drill, and a SQL Server
  one that leaves its database behind) must state `overwrite_existing: true`, or its next run is
  refused with the reason.
- **A script-driven SQL Server restore entry states which databases it restores and the name each
  lands under**: `database_mappings` (`source_database` -> `target_database`) or
  `restore_all_databases: true`, as a share-driven entry does. Another `target_database` restores the
  database under that name, beside whatever the target holds. An entry stating neither is refused
  inside its own run; `env.MSSQL_DATABASES` is no longer read. The copy takes only the named
  databases' chains. **To do on upgrade:** run `upgrade-config` - it moves `env.MSSQL_DATABASES` into
  `database_mappings` (each name mapped to itself), or states `restore_all_databases: true` where the
  entry named none.
- **A SQL Server restore is held to where it was asked to stop.** After the consistency check the
  target's own record (`msdb.dbo.restorehistory`) is read and compared with the plan - the STOPAT, or
  the end of the chain; a difference fails the restore by name. The END message says where each
  database stopped (`landed=`), and `verify-restore` answers it per database (`restored_to`).
- **The words a report page shows are data, worded for the server's operating system and engine.**
  A Linux host with errors in its journal was told to read the Windows event log, on its own page
  and on the fleet page; a PostgreSQL host's Memory tile explained page life expectancy. A metric's
  label and *What to do* sentences are in `metric_definitions.json` (`report_policy.label`,
  `action`, `action_by_platform`, `action_by_db_type`); each health area's label, threshold and note
  and each fleet card's text are in `reports_config.json` (`page_texts`), sayable per engine. A
  fleet card holding several platforms says each sentence, named. **To do on upgrade:** run
  `upgrade-config` (`report-texts`) - it writes the shipped texts into a node's own two files where
  they state none; until then a page shows a metric by its code in words, and reads the areas' and
  cards' words from the shipped file.
- **A restore's messages follow its flow, like a backup's.** A script-driven restore now sends
  flow messages (`<restore_id> · 1. Copy done`, one line per step) and **one message for each step
  of its chain - the full, the differential, the logs** - as it finishes; a step that fails is
  named with its number and its backup in the error.
- **A successful restore deletes the plain files it decrypted.** A restore from an encrypted
  repository left its decrypted chain in the target's staging for the entry's whole
  `cleanup_retention`; each file is now deleted, by its recorded bytes and sha256, as soon as the
  restored databases are checked. A failed restore keeps them.
- **A failed restore is continued.** A SQL Server database the entry's own failed run left
  RESTORING is taken up after the last backup the target applied, instead of being refused as *a
  database that exists* or started over; a database that run had finished is kept; a plain file
  already decrypted and proven in the staging is not decrypted again. With
  `overwrite_existing: true` a restore still starts from the full.
- **The backup & restore page lists each restore.** A *Restores* section: the newest restores, how
  each ended, the moment asked, where the target says each database stopped, and the files it
  applied in the order they went in.
- **On the repository, an incremental that needs its whole chain expires with it.** PostgreSQL
  `INCR_BASE` and Oracle `RMAN_L1` copies expired one by one, each by its own age - the oldest link
  first, leaving the later incrementals of that chain listed and unrestorable until they went too.
  They now go together, when the newest of the chain is past its window. No copy was old enough for
  this to have happened anywhere yet.
- **A share-driven restore started by hand takes its run claim.** `restore-workflow` on such an
  entry (what `/spbot_restore` runs) could run beside the scheduled restore of the same entry; it
  now claims the entry first, is not started - and says so - when a restore of it is already
  running, and is held to the same refusals as a scheduled run.
- **A restore entry states four more fields**: `allow_production_target`, `checkdb`,
  `copy_selection` and `space_check` decided a run from a default and are now required; an entry
  that leaves one out is refused inside its own run, by name. `restore-add` writes them, and
  `overwrite_existing: false`, into a new entry. **To do on upgrade:** run `upgrade-config` - it
  writes into each entry the value it had been running on (`false`, `true`, `chain`, on at factor 2).
- **Every field that decides a backup or restore run is stated** - nothing falls back to a default in
  code: `active`, the `time_window`'s `repeat_interval` / `retry_interval` / `timeout`, `notify`, the
  consistency check's timeout and connections, the drill's tier, a script restore's `env`,
  `env_secrets`, copy mode and staging marker, a share-driven restore's copy and target settings, a
  backup entry's `env_secrets` and scrub size (the full list and what stays optional: docs/08). A record
  that leaves one out loads and is refused inside its own run, by name. **To do on upgrade:**
  `upgrade-config` (`stated-integrity`) writes the value each record has been running on.
- **A restore onto a target the inventory does not mark is refused.** A target that is not in
  `db_instances.json`, or whose record states no `environment`, was not judged as production - unknown
  was read as *not production*. It is refused now, naming what to state, unless the entry says
  `"allow_production_target": true`. `instance-add` requires `site` and `environment`. **To do on
  upgrade:** nothing is written for you - give every restore target its `environment` first (a
  restore whose target lacks it stops with the reason).
- **`telegram set-menu` reads the menu from `telegram_support_commands.json`**: each command's own
  line, `menu_description`, in `sort_order` - no longer the md document's block. **To do on upgrade:**
  `upgrade-config` (`menu-descriptions`) writes the shipped line into each command that states none.
- **A backup's timeout is stated, never 3600 s by default.** A backup script ran under its job's
  `timeout` or an hour, so a job whose window stated 0 was cut at an hour written nowhere, and
  `backup-database` took 3600 when its request stated none. `backup-database` now requires `timeout`
  (0 = no limit; absent or negative is refused) and the job hands its own. **To do on upgrade:**
  `upgrade-config` writes 3600 into a backup job that states none - the bound it ran under.
- **`overwrite_existing: true` under a lockdown is refused before the copy, as the lockdown.** The
  lockdown holds every replace, so the restore ran as if the entry said `false` - and said so after
  the whole copy, in the words of `false`. SQL Server is asked when a name it lands as exists;
  PostgreSQL and Oracle always (their restore replaces the instance).
- **The README says what dbabrain is with a model**: the harness a model works through - better with
  an AI, complete without one. It said *nothing here talks to a model*, which the assistant made untrue.
- **A backup file's restore column says what happened to that file, and how many restores were done
  and failed.** It printed the last run's bare phase: a log whose run stopped at its first file (a
  lockdown's refusal) and never reached it read `error`. Now `restore done`; `restore fail` with its
  reason - the file failed itself, went in before the restore failed, or was never reached (its line of
  the run's chain and the run's error); `skipped` with the engine's reason; and `used N× · restore
  done D · fail F`. On the server pages and the backup page.
- **Each SQL Server log file of a restore is a step of its own**: its own message (*log <file> (k of n
  logs)*), its own chain row. The statements are the ones a single command sent.
- **The share-driven SQL Server restore speaks in the flow format** - its start and end, the copy,
  each file of each database as it goes in (done, skipped with SQL Server's reason, or failed), the
  check and the clean-up.

### Added

- **`dbabrain ai-key` - the AI assistant on, in one command, as the first step of a new install.** It
  asks for the Anthropic API key (not echoed; a script pipes `{"value": ...}` to `dbabrain common
  ai-key -`), stores it encrypted and sets `enabled` and `api_key_ref` in `data/ai_assist.json`. It
  was `secret-set` plus a hand edit, written nowhere together. `init`'s next steps and `AGENTS.md`
  give it first; `README.md`, `docs/installation.md` and `docs/first_run.md` too.
- **The assistant asked for real, on demand** - `tests/test_the_ai_assistant_guides_a_new_install_live.py`,
  skipped unless `DBABRAIN_LIVE_AI=1` (and the key in `DBABRAIN_LIVE_AI_KEY`): a fresh install, the
  key by `ai-key`, then eleven English questions at the command line and through the bot's job - the
  setup, Telegram, an instance, a schedule, backups, restores, the repository, a point in time - each
  answer held to English, to the commands its question needs, and to commands this version has.
- **No secret enters through MCP** (rule R52): a request a model sends that carries a password, a key
  or a token - anywhere in it - is refused before it runs, says where to type the secret instead (on the
  node: `secret-set`, `ai-key`) and to name it by its reference (`password_ref`); `secret-set`, `ai-key`
  and the commands that need an age identity are no longer offered as MCP tools. A login the node fills
  from its own store is unchanged.
- **How a model reaches the estate, said plainly**: no public IP, no inbound port and no server -
  the assistant calls `api.anthropic.com:443` outward and runs the tools the model asks for on the
  node; Telegram is polled outward; MCP is a local child process or one WebSocket the node opens to
  `mcp.dbabrain.dev`. `README.md`, `docs/security.md`, `docs/07_telegram_app.md`.
- **Every backup file a restore applied is recorded, in order**: table `restore_chain_files` - the
  full, the differential, each log, with the database it holds, the name it was restored as, the
  backup file it is and what came of it; written before the first step runs, so a restore that dies
  leaves the chain it meant to apply. A file decrypted from the repository is tied to its backup
  file, so a backup's row says which restore last used it. `restore_runs.landed_json` keeps what the
  target recorded of where each database stopped.
- **A restore's dry run says where each database lands** and what the target holds under that name
  now - *created*, *REPLACES the database there now*, or *REFUSED*.
- **The server page's host line starts with the operating system** as the OS collector read it on
  the host (*Ubuntu 26.04.1 LTS · ...*), marked when it is the inventory's word, and *OS not read*
  when neither says.
- **`/spbot_offload <backup_id> [run|dry-run]`** - a backup entry's repository pass from a chat:
  copy to the repository, verify, encrypt, verify the encryption, release at the source and the
  repository check, as the entry states them. With `/spbot_backup` a chat now runs a backup's whole
  flow; until now the pass ran only on the scheduled workflow or at a node's command line. Level 10,
  like `/spbot_backup`. The chat gets one sentence - what was done, the dry run's counts, or that
  there was nothing to do - and each step goes to the entry's backup group as before. The AI
  assistant's runbook offers it beside the CLI line and holds the repository pass to its level.
  **To do on upgrade:** a node's own `data/telegram_support_commands.json` gets the command from the
  example (`spbot_offload`, command_id 35), then `telegram set-menu`.
- **A restore's dry run plans on a fresh target, and a chat can ask for it**: `restore-workflow
  --restore-id <id> --dry-run` (and `restore-by-id` with `dry_run`) reads the chain where the copy would read
  it - the repository for `restore_from: repository` - with each file's bytes on the target, asks the
  target read only whether the staging folder is usable and the files fit, and lists the steps after the
  copy and anything that would refuse the restore, in one sentence. `/spbot_restore_plan <restore_id>
  <LATEST|moment>` asks it from Telegram (level 2). Before, the dry run planned from what was already
  staged and failed on a target nothing had been restored to. `prepare-staging` takes `dry_run` with
  `incoming`. **To do on upgrade:** a node's own `telegram_support_commands.json` gets
  `spbot_restore_plan` (command_id 36) from the example, then `telegram set-menu`.
- **The AI assistant tells the restore half of the new flow**: for a restore entry reading the repository,
  every hop - the copy decrypted through this node with the store's key, the room and the staging, the
  certificate imported from the vault (`take-certificate` first), every file moved to the target's own
  folders - the plan from a chat (`/spbot_restore_plan`) before the restore, and an entry the workflow
  refuses (share-driven, Oracle, in place) said refused before its line. Asked to back up X and restore it
  onto Y, it gives the backup entry's runbook and then the restore entry's.
- **`telegram set-menu [--dry-run]`** - sets the bot's "/" menu from the block in
  `data/telegram_support_commands.md`, limited to the commands the node has and may run, and only
  when it differs from the live one.
- **`skipped`**, a chain file's fourth result (catalog schema 9): a log SQL Server refused that the
  restore passed over and still reached its end - Msg 4326 (it ends before the restore point), or Msg
  4305 when a later log then went in. The reason is kept. **To do on upgrade:** nothing - the catalog
  step replaces the result's CHECK on PostgreSQL the first time the new version opens the store.
- **The share-driven restore records the chain it applied**, on the copy's run row, database by
  database, and is held to where the target says each database stopped - a database that opened
  clean somewhere else fails the run before the clean-up.
- **The server page lists the restores** that read its backups or landed on it, each opening to the
  files it applied, in order.
- **A restore from the repository onto SQL Server running natively on Windows**, over the host's
  OpenSSH: the target's record states `platform: windows` and the entry names no container. The free
  space is read by PowerShell, files are written over SFTP to a staging folder that is a drive path
  (`C:/...`), SQL Server gets the path with backslashes, and the clean-up's verified deletes run there
  too. Refused before any copy: PostgreSQL or Oracle onto Windows, a container on Windows, a host
  reached by WinRM alone, a staging folder that is not a drive path.

### Fixed

- **A backup released by its repository copy could also be deleted by its script's age window** - a
  copy stuck for longer than the window, and the file was gone with no copy anywhere. An entry with
  `offload_delete_source` now hands SQL Server's script `RETENTION_ONLY_BEFORE` (its
  `offload_files_since`): the window cuts only the files from before the repository. One that cannot
  be bounded so states `keep` for every type, or is refused by name. **To do on upgrade:** an entry
  that releases and states neither `offload_files_since` (SQL Server) nor `keep` is refused until it
  does.
- **A share-driven SQL Server restore could open a database at a gap in its logs and say done.** A log
  refused as too recent (Msg 4305) was passed over whatever followed it; behind a missing log every
  later one is refused the same way, so the database was recovered at the gap. Now a 4305 after which
  no later log goes in fails that database, naming the log a log is missing before.
- **A share-driven point-in-time restore from a server not on UTC stopped hours early** - STOPAT went
  to SQL Server in UTC, and the log's own times are the source's. It is handed in the source's clock
  when a file named by its UTC start gives the offset (dbabrain's own backups); otherwise as before.
- **A restore that worked deletes every copy its entry staged** - the plain files an earlier failed
  run left, and the copies from a source that was never encrypted (they waited for the retention) -
  each held to the bytes and sha256 its copy recorded.

- **A restore no longer leaves sudo errors in its source host's journal.** Before every copy the
  staging step ran `sudo chmod -R a+rX` on the source folder; on a host whose sudo wants a password
  each restore left two `pam_unix(sudo:auth)` errors there - which the event-log metric then
  reported as the host's own. The folder is asked first and `sudo -n` is used only when something
  is unreadable; a restore from the repository never changes the repository's modes.
- **A SQL Server point-in-time restore from a server not on UTC landed hours early, and said done.**
  The backup's header times, its log records and STOPAT are in the SOURCE instance's clock; the restore
  handed them the moment in the target's (UTC). From a +07 Windows server a restore to *now* stopped
  seven hours back, and a moment soon after the first full found no full before it. The source's
  offset is now read off its own files (each named by its UTC start) and the moment converted. Found by
  restoring random moments of the last 14 days.
- **A restore to a moment at or after the newest log** is replayed to that log's end and says so - a
  STOPAT past it left SQL Server RESTORING, and PostgreSQL 13+ stops such a recovery. A SQL Server moment
  before a database's first full is refused with where its restorable time begins.
- **`restore-candidates` read every chain of the new flow as unusable**: a server's FULL, DIFF and LOG
  are three entries (one entry held only fulls), and a file released to the repository counted as gone.
  It reads the server's entries together, counts a proven repository copy as sound, and groups a chain
  by time.
- **A point-in-time restore copied the whole backup directory** - from the repository every file of
  every chain, and one newest log not yet encrypted there refused the run. SQL Server and PostgreSQL now
  copy the chain that reaches the moment; Oracle still copies the directory (RMAN decides). A killed
  encryption's `<file>.age.<pid>.partial` is never taken for part of a chain.
- `restore-by-id` ran a repository entry `restore-workflow` refuses - in place, or an engine the
  repository does not hold; it refuses it now with the workflow's sentence. A copy from the repository is
  announced as one (`copy started from the repository (<server>'s copies) -> <target>`).
- The assistant's runbook gave a restore's point-in-time and `restore-by-id` steps without the refusal
  their entry would meet (a production target): the refusal was attached after those two were made.
- **A restore from an encrypted repository copy prepares its staging as a plain copy does**: the free
  space is checked before the first file is decrypted, the folder is marked as the tool's (its cleanup
  kept an unmarked one), and the engine's access is opened after the last (`finish-staging`). New:
  `prepare-staging` takes `incoming` - the files the caller already knows - for the target half alone.
- **`/spbot_restore` and `/spbot_copy_backup` were stopped at 2 hours** and their process tree killed;
  a large restore and its consistency check take longer. Their ceiling is a day; a restore is held to
  its entry's own `time_window.timeout`.
- **A SQL Server restore from the repository onto another server kept the source's file paths**
  (a Windows server's `D:\` on a Linux target), so it would have failed before writing a page. The
  script restore now asks `restore-full` for `relocate`: every file the backup names - not only the
  first data and log file - goes to the target's default data / log folder as
  `<database>_<file name>`. `restore-full` takes `relocate: true` or `{"data_dir", "log_dir"}`.
- **The scrub engaged the lockdown over files a script had removed on its window's last seconds.** A
  stored file found gone was held to its age at the END of its backup, while the script cuts by the
  file's write time - between the backup's start and end. Five LOG files cut at 14 days read as six
  seconds inside the window: gone, and a lockdown (2026-11-13). A gone file is now held to its
  backup's start (its own, else its run's); one gone well inside its window is still the signal.
- **A restore's staging kept files a run had just copied.** The clean-up read a staged file's facts
  only from rows that said `match` (found already there); a file the run copied fresh says `copied` -
  as proven - so a plain copy from a server that never encrypts (an Oracle restore from its source's
  RMAN folder: 11 files, 2.5 GB) stayed in the clear after a restore that worked, and the retention
  sweep kept such a file as *not in the catalog*. Every proven verdict is read now, and the newest row
  of a path decides, so a file deleted once is not listed again from an older run's row.
- **A PostgreSQL point-in-time restore from the encrypted repository found no base backup.** A file
  decrypted into the staging was dated by the decryption, and a base backup is dated by its manifest,
  so every full read as finished after any moment before the restore. Each decrypted file now takes
  its backup's finish from the catalog, as a plain copy keeps its source's time. SQL Server dates its
  backups by their names and was not affected.
- `dbabrain mcp serve` without the `mcp` extra told you to `pip install "dba-brain[mcp]"`, a name
  PyPI does not have; it says `dbabrain[mcp]`.
- `offload` started by hand answers a sentence (`said`) beside its counts; the assistant's runbook no
  longer says a hand run takes 100 files - it takes the entry's `offload_files_per_pass`.

## [0.38.0] - 2026-11-13

### Changed

- **A backup file is deleted one at a time, and only when its name, path, bytes and sha256 are all
  true on the host** (0.37.0). New `common.cli delete-verified-file`: one file per command (a list,
  or any unknown field, is refused), every fact stated, fenced by a required `must_be_under`; on the
  host one script refuses a link, a folder or a device, holds the size and the sha256 to the request,
  reads size and time again, then removes that one file non-recursively and looks again. New
  `delete-empty-folder`: one folder, refused when it holds even one entry (hidden ones included),
  removed non-recursively. Windows (PowerShell 2.0+) and Ubuntu (POSIX sh), over SSH and WinRM. The
  offload's release at the source now uses it, one call per file, with the facts its backup recorded.
- **`copy-files` takes a file only with its facts, and `overwrite` is required.** Each line states
  `file_name`, `size_bytes` and `sha256`; the bytes are hashed as they stream and a file lands
  only when they match. `overwrite: false` leaves a file already at the name as it is; the offload
  passes the new entry field `offload_copy_overwrite` (written `false` in every entry).
- **The repository tells server_id and database apart.** A copy goes to
  `<offload_folder>/<server_id>/<db_name>/<the engine's own folders>/<file>` (PostgreSQL's base and
  WAL under `cluster`, the name its receipts give). A certificate or key is never copied to the repository.
- **The old delete commands refuse to run; a stray file is deleted by force, one at a time**
  (0.38.0). `delete-files` and `prune-staged-backups` read their request and refuse it, naming what
  replaces them; `prune-backup-files` answers its plan and refuses `delete`. `delete-file` is now
  the forced delete of ONE file nobody recorded (`"force": true`; a list, a folder or a pattern is
  refused; its bytes and sha256 are measured by the script that deletes it, and answered), and
  `smb-delete` is forced and one path. Every cleanup dbabrain does itself - `prune-backups
  --apply`, a restore's staging, `delete-backup` - deletes by `delete-verified-files` with each
  file's recorded facts, and `delete-empty-folders` for an emptied folder; **a file the catalog does
  not know is kept and named**, never swept. **To do on upgrade:** a script of your own that calls
  `delete-files`, or `delete-file` without `force`, is now refused - call `delete-verified-file`
  with the file's facts, or `delete-file` with `"force": true`, once per file.
- **A restore's staging copy travels by `copy-files`, each file held to its sha256** (0.38.0).
  `copy-backup-dir` and `backup-chain` read their request and refuse it; a staging is
  `prepare-staging` (the chain read at the source, the folder made and proven writable, the room
  checked) -> one `copy-files` per round -> `finish-staging`. The one `tar` stream and the copy it
  fell back to are gone, and nothing steps down from one way to another: an entry's `copy_mode` is
  `auto` | `cat` | `sftp` (`auto` is `cat`). The staging no longer mirrors by deleting: a staged
  file its source no longer has is deleted by `delete-verified-files` with the facts its copy
  recorded, and one left behind stops the restore by name. A file written at the source after the
  plan (a WAL archived meanwhile) stays there and is named (`written_after_the_plan`). A plain
  PostgreSQL base backup - thousands of small files - stages slower than it did through one stream;
  the TAR base backup below is a few files. **To do on upgrade:** a restore entry stating
  `copy_mode: "tar"` is refused by name - state `auto`, `cat` or `sftp`.

### Added

- **`dbabrain mcp` - Claude works on your estate through a local MCP server** (0.38.0).
  `pip install "dbabrain[mcp]"`, then `dbabrain mcp serve` (stdio) added to Claude Code
  (`claude mcp add dbabrain --env DBABRAIN_HOME=<root> -- dbabrain mcp serve`) or to Claude
  Desktop's config; the secret key comes from the environment (`DBABRAIN_SECRET_KEY`), never from
  Claude's config file. One tool per `common.cli` command (`dbabrain mcp tools` lists them) plus
  `store_schema` / `store_query` on the runtime store; a request is completed from a `server_id`,
  so Claude never sees or writes a password. Each command keeps its own gate - a destructive one
  still refuses without its `confirm` / `reason` - and every tool carries MCP's read-only or
  destructive hint; the `run-sql` tool only reads and never commits, `run-sql-write` keeps a change
  only when the request says `commit`. Every answer is redacted of every value in the secret store
  and capped (`max_chars`); every call is a `job_runs` row `mcp.<tool>`. Settings in
  `data/mcp_tools.json` (`enabled`, `disabled_tools`, the caps): written by `init`, and by
  `upgrade-config` (step `stated-mcp-tools`) on a node that lacks it. **Limits:** Claude Code and
  Claude Desktop only - claude.ai on the web cannot start a local process - and what a tool answers
  passes through Anthropic like the rest of the conversation. `docs/16_mcp_app.md`.
- **`dbabrain mcp connect` and `serve --http`** (0.38.0) - the same tools reached from claude.ai
  through a connector: `connect` links this machine as your own node (a code approved after signing
  in, then one outbound connection - nothing listens), `serve --http` is Streamable HTTP on `/mcp`
  behind a bearer token of 32 characters or more read from the environment. `docs/16_mcp_app.md`,
  *Way 2*.
- **Who can take a database's files - read and shown, nothing changed on a host** (0.38.0). Two
  hourly metrics in the `security` category: `SECURITY_DATA_ENCRYPTION` (SQL Server 2008+ TDE per
  database, with the certificate protecting it held against dbabrain's vault; Oracle 11g+ keystore
  and tablespaces; PostgreSQL `pg_tde` or `provider=none`) and `SECURITY_HOST_ADMINS` (Linux:
  members of `sudo` / `wheel` / `admin` / `docker`, uid 0 accounts, sshd's root and password
  logins, root's keys; Windows: local Administrators and Remote Desktop Users, whether Domain
  Admins is among them). Their rows are OK by design - the server page and the fleet page name the
  findings in a Protection block, and **a change is the alert**: an account added to an admin group
  or a database's encryption changed is one event to the target's notify group (added / changed
  ERROR, removed WARNING; the first read is the baseline). A production instance on a Developer,
  Express or Evaluation edition is named as a finding. A section that cannot be read says why.
- **A backup is encrypted while it is copied to the repository** (0.38.0). With `offload_encrypt`,
  the copy itself encrypts: the bytes are read at the source, held to the backup's size and sha256
  as they stream, and land only as `<file>.age` - the plain file never reaches the repository. The
  copy counts as verified only once the `.age` decrypts back to the backup, and only then is the
  source released. A large FULL is read four times on its way to release instead of about eight. A
  key that cannot be had at copy time leaves the copy plain, encrypted afterwards as before.
- **An offload cut midway picks itself up** (0.38.0). An `.age` left by a killed encryption is
  adopted once it decrypts back to the catalog's file (before, every later pass answered `EXISTS`
  until a hand fix); a file an earlier pass is still encrypting makes its row wait (`⏳ 3. Encrypt:
  waiting`) instead of being encrypted a second time; a partial of a dead run is named by the
  repository check and left for the operator.

- **The AI assistant has a name, and the name is a field** (0.38.0). `data/ai_assist.json` states
  `assistant_name` (required; shipped `Phanes`): the model is told it, every reply the job writes
  carries it (*`<name>` is working on it*, the footer, `/help`, `/usage`, a failure), the console's
  page and link are titled by it, and a message that starts with the name - or carries `@<name>` -
  is addressed to the assistant, beside the bot's `@mention`. Rename it by editing the field.
  **To do on upgrade:** run `upgrade-config` (step `stated-ai-assist` writes `assistant_name` and
  `backup_runbook_enabled`); until then a 0.37 file is refused by the name of the missing field and
  the assistant's job does not answer.
- **The assistant answers how to run a backup or a restore by hand** (0.38.0). Asked for a
  `backup_id`, a `restore_id` or a `server_id`, its new read-only tool `backup_runbook`
  (`backup_runbook_enabled`, shipped on) gives the entry's jobs, schedule and repository, what each
  step of its flow does for that entry (backup, copy to the repository, verify, encrypt, verify,
  delete at the source), and the exact lines - the dry run first: `backup_restore` on this node, the
  master's `control worker-run -- ...`, and the Telegram command - built from the entry's own
  configuration, with what a run touches and where to watch it. Everything it answered before is
  unchanged. **A line that changes something is given only to a user whose Telegram level may run
  the bot command that does the same** (`/spbot_backup`, `/spbot_restore`, `/spbot_copy_backup` -
  their `command_type` on that node); anyone below it is told the level it takes and keeps the dry
  runs. At the node's own command line (`telegram ai-ask`) every line is given.
- **The certificate vault** - `backup_restore take-certificate --backup-id ID [--apply]
  [--delete-at-source]` and `backup_restore certificates`. A SQL Server backup certificate pair is
  read twice (hashed on its server, read by the new `common.cli read-file` and proven on arrival),
  kept ENCRYPTED in the runtime store (`backup_certificates`, never deleted or rewritten), proven by
  reading it back, and only then - when asked, never during a lockdown - deleted on its server one
  file per command. The backup scripts stop exporting a certificate the vault holds
  (`BACKUP_CERT_HELD_THUMBPRINTS`).
- **The vault also stands as files a recovery key opens.** Each proven certificate row is written as
  one age file (`.cer`, `.pvk`, the `.pvk` password, every fact) sealed for dbabrain AND an offline
  recovery key - `backup_restore vault-key --recovery|--dbabrain`, `certificate-files [--apply]`,
  configured in `store_config.json` `certificate_vault`. Never rewritten; `take-certificate
  --delete-at-source` refuses until the file stands and proves. New core dependency: `pyrage`.
- **PostgreSQL base backups are TAR, compressed on the server** (`pg_basebackup -Ft
  --compress=server-zstd`, PostgreSQL 15+): a few files instead of the whole data directory, about
  a sixth of the bytes. The start WAL comes from `backup_manifest`; `pg_verifybackup` (18+) checks a
  tar backup; a restore unpacks tar members before laying them down or combining them, and still
  reads a plain one.
- **Encrypted at the repository** (`offload_encrypt`, `offload_encrypt_key_days`, both required,
  written `false` / `90`). Each proven copy is encrypted with age on the repository for a key's
  public half (`common.cli encrypt-file`), proven by decrypting it back (`verify-encrypted-file`),
  and only then is the plain file deleted there, one verified file per command. One key ring per
  server_id; a key encrypts for its lifetime only and decrypts for ever; each key is also sealed as a
  file for the recovery key. Once a row's copy is wholly encrypted and proven, its source is released
  like a plain copy's (with `offload_delete_source`), each `.age` file hashed again first; a row
  encrypted only in part stays at its source. An encrypted copy expires on the repository by its
  `.age` files.
- **The repository's retention is seconds per file type** - `offload_retention`, required:
  `{"FULL": 4320000, "LOG": 8640000, "default": "keep"}`; a type not named takes `default`, and
  without one is kept for good (`{}`, the value written, deletes nothing). It replaces
  `offload_retention_full` / `_diff` / `_log`: an entry still on them is refused, and
  `upgrade-config` writes the same windows per type and drops them. A type the engine never writes,
  `CERT` / `MANIFEST` / `CONTROLFILE` / `SPFILE`, `0`, and an incremental that needs its chain kept
  other than its base are refused by name.
- **The source is released file by file, a base backup folder only once empty.** With
  `offload_delete_source`, a PostgreSQL base backup directory is deleted at the server by each of its
  files (the path, bytes and sha256 its offload measured), then its empty folder; before, it was
  never released and the script swept whole chains with `rm -rf`. An entry that releases states
  `cleanup_retention: {"default": "keep"}` so its scripts delete nothing.
- **`offload_source_keeps_newest_chain`** (required, written `true`): `false` releases the newest chain
  too, once verified (and encrypted) on the repository - the server keeps only the newest base
  backup's `backup_manifest`, which the next incremental chains onto.
- **The backup page shows each backup's repository copy.** `backup-restore.html` (and a server page's
  files) has Repository and On-the-server columns - verified, encrypted n of n with which age key and
  until when, deleted at the source or manifest only - and a row opens to each of its files: bytes
  and SHA-256 on the server, on the repository, and of its `.age`, proven and the plain copy removed.
  Fits 1366 px without a sideways scroll; drawn with Tabler's datagrid, card table and badges. A
  file deleted as meant is no longer counted missing; a drill no longer configured says so; Coverage
  counts a backup released at its source while its repository copy is verified.
- **The backup page says where a backup has been, and what it needs** (0.38.0). The coverage table
  has a *Newest diff / incr.* column beside the newest full and log. A backup's opened row has a
  **timeline** - written on its server, copied to the repository, verified, encrypted, proven, no
  plain copy left there, deleted on its server - each with the moment the catalog recorded, a step
  not reached saying so; *On the server now* is a fact of its own and a column of the file table
  (it said only that the plain copy was gone from the repository); the repository copy is shown
  under the name it has there (`<file>.age`). A differential's or a log's row lists its **restore
  chain**: the newest full before it, the differential or incrementals after that full, the logs
  since, where each is, and whether every one can still be had - *complete*, *INCOMPLETE* with the
  files that are nowhere, or *no longer restorable* for a file its retention already swept.
- **A Windows server reached over SSH is offloaded over SFTP** - hashed in PowerShell, copied over SFTP
  (a drive path served as `/D:/...`), deleted there; no share needed on the host. Such an entry
  states `offload_transfer: sftp`.
- **`offload_files_since`** (required, written `""`): no file of the entry written before this UTC
  moment is copied - the new flow starts at a FULL, the older backups keep their old retention.
- **A backup's messages follow its flow** (1.306): named by the `backup_id`, step 1 the backup and
  steps 2-5 the repository (copy, encrypt, delete at the source, check) in one pass and one message,
  each step a line; a long step (a FULL, a large copy) a start and a done; a failed step named with
  why and the steps it stopped *not run*; no JSON in the message. An offload no longer reads
  `restore_id=<unknown>`; a file already found missing is not re-reported on every later run.
- **Fixed: a WAL or LOG entry beside its full entry released nothing.** The newest chain was read per
  entry, and a log stream's entry has no full; it is now the database's on its server.
- **An expired repository copy is deleted one verified file per item** (`delete-verified-files`,
  one list per copy): a plain copy by its backup's facts, a base backup directory by its offload's
  proofs and then its emptied folder, an encrypted copy by its `.age` files' facts. `delete-files`
  is no longer used by the offload.
- **A certificate is never copied with the backups.** A restore's staging copy (chain or whole
  directory) drops `_cert/`, `.cer` and `.pvk`; a restore reads the certificate from the vault only, places it on
  the target for the import and deletes it there one verified file at a time. The share and the
  source host are no longer read for it.
- **A restore from an encrypted repository copy.** A script restore whose files are proven `.age`
  copies decrypts them on the way: on the repository host itself when the target is that host
  (`common.cli decrypt-on-host`, the identity on stdin), otherwise streamed through dbabrain to the
  target (`fetch-decrypted-file`); both the encrypted and the plain facts are held. Proven on the
  db_ops store's 60 GB cluster restored on the repository VM (2026-11-10).
- **Copies are faster, still through dbabrain**: `offload_transfer` (`cat` | `sftp`, required) and a
  reader in its own process; a backup inside a container's volume is read from inside the container.
- **A list delete** - `common.cli delete-verified-files` and `delete-empty-folders` (the operator,
  2026-11-10: "by an array of files"). Each item states its own facts and is checked and removed by
  its own script, over one connection; one bad item refuses the whole list before the host is
  reached, and the first item not deleted stops it.
- **The repository check** (`offload_repository_check`, required, written `true`): each offload pass
  lists `<offload_folder>/<server_id>/` without hashing (new `common.cli list-files`) and fails the run
  - to the entry's backup/restore group - when it holds a file the catalog does not know, lacks a
  proven copy, holds one of other bytes, or holds a link.
- **The consistency check's limits are the entry's** - `checkdb_timeout_seconds` (default 3600) and
  `checkdb_jobs` (default 1, `pg_amcheck --jobs`). The limit is kept on the host, so a check never
  outlives its call. `create-db-docker` takes `data_host_dir` and `run_as` (PostgreSQL single).

### Fixed

- `db-status` said UNKNOWN for every Oracle instance, and at database depth for every PDB: Oracle
  upper-cases unquoted column names and names a PDB's state `open_mode`. Both are read now.
- `trace-session` on a target that is not SQL Server failed with a syntax error; it now answers a
  sentence naming the engine and what to read there instead (`pg_stat_activity`, `v$session`).
- A restore's copy that could not start said the wrong thing: "will not fit" was retried
  `copy_max_retry` times and then reported as *is not on the target after the copy*. A refused
  round now ends the run with its own sentence, and a round that failed gives its error to each
  file's attempt.
- **The read-only SQL check let four kinds of call through** (the assistant's and MCP's `run-sql`,
  `store_query`): a function named inside quotes (`"pg_sleep"(600)`, `` `sleep`(600) ``), a statement
  handed over as text (`query_to_xml('...')`, `ts_stat`), an Oracle package's function
  (`utl_http.request(...)`, `dbms_xmlgen.getxml(...)`, `httpuritype(...)` - the list named `dbms_*(`,
  and a real call is `dbms_x.y(`), and MySQL's `sleep`, `benchmark`, `load_file`, `get_lock`. Each is
  refused now. The Oracle packages that only read - `dbms_metadata`, `dbms_lob`, `dbms_xplan`,
  `utl_raw` and their like - still go. What such a call could do was always the database login's to
  decide; give the assistant's login no more than it needs.
- A differential or a log written after its full had been released to the repository was linked in
  the catalog (`chain_parent_file_id`) to an older full still on the server, or to none: the link
  asked for a full still *present* there. New rows link to the newest full whatever its state; the
  rows already written keep their link (it is under their `row_hash`), and the page reads a chain
  by time, not by the link.
- **A SQL Server Express instance could not be backed up**: both SQL Server backup scripts wrote
  `WITH COMPRESSION`, which Express refuses (error 1844). They now ask the instance its edition and
  leave compression out for Express alone.
- `restore-on-demand --dry-run` of a script restore ran the restore - it now restores nothing.
- `restore-by-id` with `"dry_run": true` announced *started* and *finished: done* to the entry's
  group, as a real restore does. A dry run now says it is one, at its start and at its end.
- `backup_restore offload` started by hand took 100 files per entry whatever the entry's
  `offload_files_per_pass` said (the flag's default replaced it). Without `--limit` a hand run now
  takes the entry's own number; `--limit N` still overrides it for that run, and below 1 is refused.
- A PostgreSQL restore of a cluster with no WAL archive no longer fails copying one; recovery replays
  the WAL inside the base backup.
- `pg_amcheck` and `pg_verifybackup` are found in `/usr/lib/postgresql/<major>/bin`, not only on PATH:
  the check read "not installed" for a program that was there.
- Every lab database container runs under Docker's init (`init: true`): a command left behind in it
  is no longer re-parented to the database, whose end made postgres restart the instance.

## [0.36.0] - 2026-11-09

### Added

- **`dbabrain db create-app-login`: another tool gets its own login and schema in the store's
  database** (2026-11-04). The command creates the role (no superuser, no CREATEDB/CREATEROLE) and
  a schema owned by it, grants CONNECT, and points the role's search_path at the schema. It grants
  nothing on the store's own schema. It is idempotent and has `--dry-run`. The password comes from a
  JSON file and is printed as `***`. An existing role's password is left alone unless
  `--reset-password` is given. A superuser role, the store's schema, or `public` is refused. First
  use: `another_app` for another app.
- **The SLA's backup results say how far back a restore reaches.** Each `backup_rpo` result
  carries `recovery_reach`: the server's backup entries and their point-in-time reach, as each
  entry's newest run recorded it in the backup catalog. The SLA page prints it after the reason and
  in the matrix cell's title. It does not change the verdict; with no catalog it is empty.
- **The share-driven SQL Server restore checks its backup chain before restoring.** It reads every
  chain file's `RESTORE HEADERONLY` through the target's `sqlcmd` in one batch, and refuses a broken
  chain by naming the file: a DIFF of another FULL, or a missing log. `restore-by-id` has done this
  since 0.35.0. Before, the gap showed only at `RESTORE LOG`, with the database left in RESTORING. A
  header it cannot read is logged as not judged, and the restore runs as before.
- **`dbabrain telegram ai-ask "<question>"`: the AI assistant at the command line.** A new install
  can ask what to set up next as soon as the AI key is added. Telegram, a chat level and a `users[]`
  row are not needed; the limits still hold and every call is kept. `init`'s next steps now say so.

### Changed

- **A SQL Server database switched to SIMPLE recovery is a WARNING** (`LOG_RECENT_CRITICAL`, type
  `RECOVERY_SET_SIMPLE`, from the error log's message 5084). LOG backups are required for FULL
  recovery only, so such a database left the backup policy's LOG check silently, and its
  point-in-time restore was gone.
- **SQL Server error 18056 no longer pages** (`LOG_RECENT_CRITICAL`). Severity 20, but a pooled
  session the engine could not reset for its next user - the client had gone. It is counted under
  its own type, `ERROR_18056_SESSION_RESET`, and is a WARNING within the day like severities 17 and
  18; any other severity 19 - 25 error still pages. One server's every CRITICAL for two weeks was
  this line.

### Fixed

- **One hourly CPU reading of two no longer makes a host CRITICAL on the report pages.** The pages
  keep the severity at least half of the last hour's samples reached. CPU is read once an hour, so
  its hour held two readings, and one 90 % reading from an hour ago beside a newest 74 % turned the
  fleet card CRITICAL. A severity now needs two samples whenever the window has more than one.
- **The AI assistant can read the guide on a pip install.** A wheel puts the package in site-packages,
  so the `dbabrain` readable root pointed at nothing and the assistant said it could not find the
  setup commands. A search of a missing path now says the path does not exist, not "no match".
- **The Markdown inventory summaries count a low disk by its collector's verdict**, as the fleet
  page does, not by a 15 % rule of their own.

- **The fleet inventory page grades a volume from this cycle's figures, by the collector's verdict.**
  A free figure with no size (SQL Server 2008) was divided by the size in the canonical inventory
  file, which may be months old - a resized volume read nearly full; it now takes the OS metric's
  size. The page no longer grades drives again on its own 10 / 15 %: a drive's status is the
  collector's, before any `severity_map`, and the server's status and the disk cards follow it. A
  drive known only from that file prints *not collected*. (Named under *Known not to work* in 0.35.0.)
- **Both database tables colour a backup age by the backup policy and a log's fullness by
  `LOG_FILE_SPACE`.** They used hours and percentages of their own (26 / 48 h for a FULL, 4 / 24 h for
  a LOG; 95 / 85 % on one page and 90 / 75 % on the other): a weekly FULL five days old read red
  while the policy called it in time. A type the policy does not require reads `n/r`.
- **A server nothing current was read from is shown as such on the fleet page**: graded *idle*, kept
  out of every card, and named in one *show last known values* card - not counted critical on
  values from days or months ago.
- **SLA: a backup's age is read as of the window's end**, not frozen at collection - a log one hour
  old in a row collected 20 hours earlier passed `ALL_BACKUP_RPO_24H`. A current-state check with
  nothing measured reads *no data*, not *ok / compliant*; freshness is the newest measurement's age,
  not the newest failed attempt's; and an age taken from a finish date is on the operator's clock.
- **Backup & restore: *last restored* is a restore that succeeded**, not any run that used a file
  (a copy-only or failed run made a database read *complete*); the coverage table prints each
  database's newest full and log; the drill table reads back far enough that a monthly drill 31
  days old is OK, not NEVER. The SLA's restore-drill policy reads the catalog's drills too - it
  said *never drilled* for every script-driven drill.
- **The fleet page stops grading on rules of its own**: an Oracle database open READ WRITE is no
  longer badged red; page life expectancy is graded by the rule both pages share (CRITICAL under
  300 s, WARNING under 2000 s); the failed-login and password-age cards follow the collectors'
  verdict - a principal the collector flags at 500 attempts gets its card, one it does not flag at
  1,200 gets none.
- **A volume read by two collectors shows the newer reading** when one of them has stopped, on both
  pages; the server page's volume status is the collector's before any remap, as on the fleet page;
  the capacity forecast lists each volume once and only those the newest collection reports.
- **What the pages take from the canonical inventory file is marked**: curated findings, and host
  RAM, OS, HA / DR and a Config row that no metric read, say *static* / *documented*; a TempDB file
  count from the file says so. OS-only CPU and memory follow the collectors' verdicts; the Workload,
  Databases and *Fragmented* headings say when they were read; an index page older than the window
  is no longer linked; a Linux root volume keeps its name `/`.
- **A tiered restore drill with no run is listed OVERDUE** on the backup & restore page (it was
  absent), and the SLA's restore-drill policy tells two servers' databases of one name apart - one
  server's success no longer covers another's failure.
- **An empty backup reading stays empty on the fleet page.** When the newest collection found no
  finished backup, the page printed the canonical file's static last backups - and their old ages -
  as current.

## [0.35.0] - 2026-11-05

### Added

- **The AI assistant answers in several groups and in private chats** (2026-11-04).
  `ai_assist.json` `telegram_chat` takes one level or a list of them; a level no group carries is
  named in the run's answer and the others still answer. The new mandatory `private_chat_enabled`
  (shipped `false`; `upgrade-config` writes it) also answers the active users of `users[]` in their
  own private chat with the bot, with no @mention; nobody else's private chat is read. A message that
  answers a bot command asking for a value (a password, often) is left to the bot and never sent to
  the model, in any chat. Code first, then the file: an older node refuses a list in `telegram_chat`.
- **The console's *AI assistant* page** (1.266), under Administration, for admins: the assistant's
  usage over the last N days by day, user or model; every request newest first, refusals with their
  reason; one request in full - its messages as the model took them, every API call, every tool run.
  Read-only. `telegram ai-usage` and the page add the rows up with the same store call.
- **The AI assistant writes command lines for the node it runs on** (1.267): it is told the node's OS,
  shell, install (pip, source tree, container) and tool root, and names every command it proposes by
  kind and place - a CLI line for that shell, a Telegram command and its chat, a console page, what
  another machine needs. On a new install it guides the setup in order; `dbabrain init` says the
  assistant exists and what it needs.
- **Each backup file's own start time** (1.254): the backup scripts print `start=` on every file's
  receipt line and the catalog keeps it in `backup_files.backup_started_at` - the run's start is the
  first database's. Unknown (null) for a WAL segment and for a script that does not say.
- **`catalog-backfill` reads PostgreSQL and Oracle backups** (1.215): a base backup by its
  `backup_manifest`, WAL segments under `wal/`, RMAN pieces by the names the scripts give them. One
  reading of the layout, shared with the restore (`lib.integrity.script_file_type`).
- **A broken SQL Server backup chain is named before anything is restored** (1.250): `restore-by-id`
  checks the pieces' LSNs - a DIFF of another FULL, a missing log - and refuses the drill naming the
  file, instead of failing at `RESTORE LOG` with the target half-restored. `list-backup-files`
  answers each SQL Server piece's `checkpoint_lsn` and `differential_base_lsn` too.
- **A script-driven drill checks the restored data's consistency** (1.251): `DBCC CHECKDB` on a
  SQL Server container, `pg_amcheck --all` on PostgreSQL, RMAN `VALIDATE CHECK LOGICAL` on Oracle -
  `verify-restore`'s new `consistency`, set from the entry's `checkdb` (default true).
- **A hole in a PostgreSQL restore's WAL is named before anything is restored** (1.250): the base
  backup's start segment must be archived and, to latest, every segment after it - recovery would
  otherwise stop at the hole and open on an older state. `list-backup-files` answers `start_wal`
  and, asked with `wal_segments`, the segment names.

- **Recoverability on the backup & restore page** (1.248, 1.252, 1.253): a restore entry states its
  `tier` (daily, weekly, monthly) and every run records it; each drill is OK or OVERDUE against its
  tier's deadline, with its 7- and 30-day success rate, and each database's coverage names what a
  restore of it lacks - a full, log or WAL backups, a copy off the host, a drill. The catalog's
  schema 4 adds `restore_runs.tier` in place.

### Changed

- **Fixed: a file a sibling entry's retention removed read as gone.** A gone file is held to the
  windows of every job writing its folder: FULL, DIFF and LOG entries share one directory, and the
  shortest window prunes them all.
- **`lockdown off` answers the lockdown as it now stands**, not the row read before it ended.
- **Fixed: WAL cut by `pg_archivecleanup` read as gone.** The cleanup cuts at the oldest kept base's
  START WAL, not by age; a gone segment before the oldest present full base is now pruned.
  Twenty of them engaged a false lockdown on the worker (2026-11-03).
- **Fixed: a scrub that could read nothing looked clean.** Files in a docker volume (the runtime
  store's own backups) were unreadable from the host, and every scrub there said `checked 0`. They
  are now hashed inside the container, the ransom-marker listing falls back the same way, and an
  unreadable scrub is a WARNING.
- **Fixed: `metrics collect --test-run` refused a host** for a `major_version` a machine without a
  database cannot have.
- **The pages print each backup entry's retention and point-in-time reach** (1.233): a table on the
  backup & restore page and a line on each server page. Each backup run records both (catalog
  schema version 7).
- **Fixed before it shipped: a file its retention removed read as "gone"** (1.233). The scrub
  now marks a stored file gone past its type's window as `pruned` (`pruned_by` names the window).
  Until then, three ordinary retention removals would have engaged the lockdown. `list-backups`
  prints each job's retention and its point-in-time reach. Catalog schema version 6.
- **A backup entry states `cleanup_retention` once** (1.232): the entry's value applies to its jobs
  that state none; a job and its entry that disagree are a check-objects violation;
  `upgrade-config` step `retention-per-type` folds the jobs' values onto the entry and names every
  entry whose behaviour that changes.
- **`prune-backup-files` / `prune-backups` judge each level by its own window** (1.231) when the
  retention names types; the newest chain stays the floor.
- **Oracle's pieces keep their own windows** (1.230): the level 0 sets RMAN's recovery window,
  ARCHIVELOG how long a log stays on disk (its backups follow the level 0, which needs them),
  CONTROLFILE and SPFILE backups their own.
- **PostgreSQL keeps its base chains and its WAL archive by their own windows** (1.229): WAL may be
  kept shorter than the bases, cut at the oldest full base inside the WAL window.
- **SQL Server backups prune FULL, DIFF and LOG each by its own window** (1.228), when the job's
  `cleanup_retention` names types: the LOG job no longer cuts the FULLs by its shorter window.
- **Fixed: the Linux SQL Server script could delete a database's last FULL** - `find ! -newer`
  matched the newest full itself, so a database whose backups stopped for longer than the window
  lost it. It is excluded by path now.
- **`cleanup_retention` may state a window per file type** (1.227): `{"FULL": ..., "LOG": ...,
  "CERT": "keep", "default": ...}` beside the integer. Refused by the registrars: a type the
  engine never writes, a log kept past its base, a chain incremental with a window of its own.
  The engines still prune with one number, the longest stated, until 1.228 - 1.231.
- **SSH host keys can be pinned** (1.223): with `DBABRAIN_SSH_KNOWN_HOSTS` naming a file, a host's
  key is pinned the first time it is seen and a changed one refuses before anything is sent.
  Unset, nothing changes.
- **A restore into a production instance needs `allow_production_target: true`** (1.223): a target
  the inventory calls `prod` / `production` is refused otherwise, on both restore paths.
- **The rebuild runbook** (1.226, `docs/security.md` §5b): what must be kept off the worker
  (the `export-data` bundle, the store's backup, the passphrase offline) and the rebuild in
  order: lockdown, a new host, `import-data`, the store, `catalog-verify-chain`,
  `restore-candidates`, rotate every credential.
- **`/spbot_lockdown`** (1.220): see, turn on or turn off the lockdown from Telegram - private,
  clearance 50; on and off ask why and one yes, and record who typed it.
- **The backup catalog is hash-chained** (1.224): every `backup_files` row carries `row_hash` over
  what the backup wrote and the row before it; `backup_restore catalog-verify-chain` names the first
  row that was edited or removed. Catalog schema version 5.
- **`backup_restore restore-candidates --backup-id`** (1.244): each backup chain, newest first,
  verified or not, and whether it ended before the first sign of an attack - the clean points to
  restore from when the newest chain may already be the attacker's.
- **Ransomware's marks in a backup folder are looked for after every backup** (1.219): a ransom
  note or an encrypted file's name (`read-me3.txt`, `*.L0CK3D`, `*.locked`, ...) is CRITICAL and
  engages the lockdown; a new file three times bigger or a third the size of its history is a WARNING.
- **Lockdown** (1.220): `control.cli lockdown on|off|status`. While on: no prune, no delete, no
  restore over an ONLINE SQL Server database, no ad-hoc SQL that writes, no delete after an offload;
  backups, the scrub and alerts keep running. The scrub turns it on by itself on three or more
  stored backups changed or gone; only a person turns it off, with a note. A new store table,
  `lockdowns`.
- **Every backup run re-hashes older files of its entry** (1.218, a rolling scrub): the entry's
  `scrub_files_per_run` files checked longest ago (default 20, 0 off); one changed or gone makes
  the run's alert CRITICAL and names it.
- **`prune-backups --apply` refuses to delete most of a folder at once** (1.221): more than half of
  an entry's files (of ten or more) in one run deletes nothing and records an ERROR;
  `--allow-mass-delete` goes past it when it is meant.
- **Backups kept beside the data are alerted** (1.239): `STORAGE_FILE_PLACEMENT` grades each SQL
  Server database with a recent backup - CRITICAL when a backup shares a drive with its data or log
  files, WARNING when every backup stays on the database host. It was logging only; expect these
  alerts on the first collection, and they stay until the backups leave the host.
- **A new restore entry refuses a backup file no backup catalogued** (1.249): `restore-add` writes
  `integrity.uncatalogued: refuse` unless told otherwise. Existing entries keep `compare_copy` -
  `upgrade-config` states what they did; move one by backfilling its backups and setting it.

### Fixed

- **A PostgreSQL base backup already on a restore's target is confirmed instead of copied again.**
  It is hashed through its `backup_manifest`, and the gate held that file to the size recorded for
  the whole directory (1.245), so it never matched. The manifest's checksum decides.
- An Oracle `ctl_` or `autobackup_` piece staged without a catalog row is typed CONTROLFILE, no
  longer RMAN_L0.
- **`build-showcase` no longer rewrites a measurement as a machine** (1.271): a two-octet number
  with a short unit after it (`3d 0.2x`, `17.1s`) is not an address's shorthand, and a fake whose
  shorthand is a real machine's is written whole. `check-identifiers` reads the shorthand the same way.
- **`check-identifiers` runs in about a minute instead of over ten** (1.269): its word lists, and
  the showcase scrub's, are matched as one trie instead of a plain alternation - the same matches.
- **An instance joined to its database in a backup file's name** (`$INSTANCE_DB_LOG_...`) is found
  by `check-identifiers` and rewritten by `build-showcase` (1.268).

## [0.34.0] - 2026-11-02

0.31.0, 0.32.0 and 0.33.0 were built and run on a worker and never released (the operator, 2026-10-26, 2026-10-29 and 2026-10-31); everything they carried is here, in the version that is.

### Security

- **Ransomware on a database host takes the backups kept on that host with it.** Recorded during a
  ransomware wave on 2026-10-30: C3RB3R hit Synology / Xpenology NAS through CVE-2024-10441 (DSM
  7.2.1-69057 Update 5 and older, its web login exposed to the internet). It leaves a `read-me3.txt`
  in every folder and renames files to `*.L0CK3D`. Ransomware encrypts every drive and every share
  the infected host can write. A backup on the same disk as the data - or on another drive of the
  same host - is encrypted with it, and there is nothing left to restore from.

  **How dbabrain defends: every backup is proven at each step, and a proven copy is kept isolated
  from the database.** Done in this version (**done**) or planned (**planned**):

  1. **Back up, verified by the engine** (**done**) - SQL Server `RESTORE VERIFYONLY ... WITH
     CHECKSUM`, PostgreSQL `pg_verifybackup`, Oracle `VALIDATE BACKUPSET`. A file that fails is an
     error, not a success.
  2. **Hash it where it was written, and store the hash** (**done**) - sha256 and size in bytes,
     taken on the database host the moment the backup ends, kept in dbabrain's store, on another
     host. The first checksum can never be changed, by dbabrain or by a direct `UPDATE` (a trigger
     refuses it).
  3. **Check it again later** (**done** by hand: `verify-backup-files`; **planned** on every cycle)
     - re-hashed on its server and held to the stored hash. An encrypted or altered backup no longer
     matches, and is named as changed or missing.
  4. **Scan it** (**planned**) - a virus scan of each file (the columns are in the catalog), and the
     ransomware markers in every backup folder: a ransom note such as `read-me3.txt`, files such as
     `*.L0CK3D`, and a canary file with a known hash that nothing else ever touches.
  5. **Copy it off the database host, proven by hash before and after** (**done**: the repository
     copy after every backup, `offload_enabled`; and *copy only*, a scheduled copy to another
     server) - the source hashed before the copy, the copy hashed on its destination after it and
     held to the source's checksum and size, copied again on a mismatch up to `copy_max_retry`,
     every attempt and both hashes stored.
  6. **Store the copy isolated from the database** (**planned**) - separate storage, not on the
     database host and not on its disks. The storage **pulls** the copy, so neither the database
     hosts nor dbabrain hold a login that can delete there. The storage itself refuses a delete or
     overwrite for a retention period (immutable / object lock). The copy is hashed and scanned
     again there, and the hash is stored.
  7. **Delete on the database host only after the copy is proven** (**done**, the switch
     `offload_delete_source`, off as written) - the repository copy hashed again right before the
     delete, never on the copy's word alone, never the newest chain of a database; the store
     refuses a deletion recorded before its copy is verified.
  8. **Restore only from a proven copy** (**done**) - copied from the storage to the target, hashed
     before and after, the restore run only when every file matches what its backup recorded, then
     the databases checked to open.
  9. **When an attack shows, stop deleting** (**planned**) - a hash mismatch, a ransomware marker or
     a canary hit raises CRITICAL and locks every prune and delete while backups and checks keep
     running. The restore then picks a chain from before the first signal.

  **Also planned:** grading where backups sit - the same drive as the data is CRITICAL, only on the
  database host is WARNING - on every engine.

  **What to do now:** take any NAS whose web login faces the internet off the network and update
  it; move backup folders off the data drives; add a `copy_only` restore entry from every
  production server to another machine (step 5); run `catalog-backfill` and `verify-backup-files`
  (steps 2 and 3).

### Added

- **An AI assistant in Telegram, answering with dbabrain's own tools** (1.256 - 1.262). Every plain
  message in a chat listed in the new `data/ai_assist.json` is a question to Claude (the official
  `anthropic` SDK, `requirements.txt` and the extra `ai`), answered by its own job, `APP-TELEGRAM-AI`
  (`telegram.cli ai-assist`, every 3 s), so an alert never waits for an answer. The model reads the
  estate through read-only tools that run **on the node** - the runtime store (`store_schema`,
  `store_query`: one SELECT in a read-only transaction, always rolled back), the tool root's files
  (`list_files`, `read_file`, `grep_files`, inside `file_roots`, never a `file_denied` path), a
  monitored server (`run_sql`, through the never-committed `run-sql` path) and the bot's commands
  (`bot_commands`, so an answer proposes the exact `/spbot_*` command the user may run). Tool use is
  client-side: every exchange is opened by dbabrain, nothing on the internet connects in. Every
  result and every answer is redacted of every value in the encrypted secret store.
- **Everything the assistant does is kept** in five store tables: `ai_requests` (every message it
  read - a refused question too, with why - with its tokens, cost, turns and answer),
  `ai_conversations`, `ai_messages` (the conversation exactly as the model takes it), `ai_api_calls`
  (each call, its served model, Anthropic's request-id, the four token counts and the price) and
  `ai_tool_runs`. `telegram.cli ai-usage` and `ai-show` read them back; `/usage` answers in the chat.
- **A quota in USD, for the system and for each user** (the operator: *$10 a month for the system,
  $5 for a user*), and in tokens and questions per day and month, checked before every turn of a
  question; a question holds its place before its first call; duplicates, a cooldown and a rate
  window refuse a question before it costs anything. Nobody may ask unless listed in `users[]` with
  `"active": true`. Every field of `ai_assist.json` is mandatory (R50) and described in the
  reference (`ai_assist_settings`, `ai_assist_price`, `ai_assist_user`); `upgrade-config`'s new step
  `stated-ai-assist` writes the shipped values, and never switches a user on.

- **The repository copy: every backup file copied off its server, proven there, then released**
  (1.240, 1.246, 1.247). An entry with `offload_enabled` has each file its backups write - and
  every file written before it was turned on - copied to `<offload_folder>/<server_id>/...` on its
  repository, by the scheduled workflow after its restores, or `backup_restore.cli offload`.
  - Each copy goes through the copy gate: the source is hashed on its own server and held to the
    backup's checksum, and the copy is hashed on the repository and held to the source's checksum
    and size, copied again up to `offload_copy_max_retry` times.
  - Only then is the file `verified`, with where, by which run and when. A copy that cannot be
    proven is `failed` with its reason, its source untouched, and is tried again after the
    entry's `retry_interval`.
  - With `offload_delete_source`, a verified file's source is deleted after the copy is hashed
    again, never inside the newest chain of its database; a base backup directory is never deleted.
  - A run of its own (`offload_job` in `job_runs`, an `offload` run in the catalog) - never a
    restore, never a drill, and an entry with nothing to copy writes nothing.
  - **The repository keeps each copy by its file type** (`offload_retention_full` / `_diff` /
    `_log`): by its own level's age, never the newest chain of its database, a full never while a
    copy that depends on it is kept, a certificate never. The copy is deleted on the repository and
    marked `expired`.
  - **Every number the pass runs by is the entry's**: `offload_files_per_pass`,
    `offload_copy_retry_interval_seconds`, `offload_retry_interval_seconds`,
    `offload_run_timeout_seconds`, `offload_copy_timeout_seconds`, `offload_hash_timeout_seconds`,
    `offload_stall_seconds` - mandatory, ranged, written by `upgrade-config`.
  - Refused by name until built: `offload_scan: clamav`, a repository that is not an SSH host.
- **`restore_from: repository`**: a script-driven PostgreSQL or SQL Server restore onto another server
  copies from the repository, the folder found from the catalog, every file held to the checksum and
  size its offload proved; anything on the repository no offload proved is refused. A share-driven
  SQL Server entry, Oracle and an in-place entry are refused by name.
- **`common.cli copy-files`**: named files from one host to another, streamed through the worker
  (SFTP, or a Windows share through `smbclient` into a FIFO - nothing staged on the worker's disk),
  each under a temporary name until whole, and nothing removed on either side - unlike
  `copy-backup-dir`, which mirrors.
- **The fleet's Backup & restore page (`backup-restore.html`)**, beside Fleet inventory, Server
  metrics, SLA and Index usage: every server's backup files and every restore that used them in one
  table, filterable by server, database, file type, use in a restore and problems only. A server
  page's header links to its own files.
- **Every backup file says whether it is encrypted.** Each backup script's `FILE` line carries
  `encrypted=yes|no` - what it wrote the file with - the catalog stores it, and both backup tables
  show it; a file catalogued before, or by `catalog-backfill`, reads "not recorded", never "no".
- **The report pages' head is dbabrain.dev's, with a light / dark switch.** The product's mark and
  name, the pages on the right, and Tabler's dark theme on a click - the reader's choice kept in
  their browser only, else the system's.
- **Copy only: a restore entry that copies from `server_id` to its target, proves every file by
  checksum, and restores nothing.** Each restore entry states `"action": "restore" | "copy_only"`;
  `upgrade-config` and `restore-add` write `"restore"` into every entry, and one without it is
  refused. `restore-workflow --copy-only` makes one run copy only, and `/spbot_copy_backup` does it
  from the bot. A copy-only run never counts as a restore drill.
- **`backup-stop` stops a running backup the right way round**: the backup script's own process tree
  on its host first, then every database session that run opened (named by the run), then what is
  left is reported. The run is recorded as stopped by the operator. Killing only the session let
  the script move on to the next database.
- **`catalog-backfill` gives the backups taken before this version a checksum**, hashed where they lie
  and recorded as a backfill (SQL Server so far). `file-checksum` takes a `folder`.
- **Every restore is recorded to its end**: the copy, the restore, the check, how many databases
  opened, and the scheduler run it belongs to - a restore in place, which copies nothing, too.

- **The server page lists every backup file and every restore that used it.** A new *Backup &
  restore files* section, newest first, filterable by file type and by whether a restore used the
  file. Each row shows the size in bytes, the SHA-256, the engine's verification, whether the file
  is still on disk and unchanged, the virus scan, and the restore mark. Each restore marks every
  file it used: when, onto which target, the result. A file is "restored OK" only by a restore that
  copied it intact, restored it, and verified the databases.
- **Every backup file records its size in bytes, once.** A file whose size could not be read is
  `size_failed`, not `ok`. The first size, like the first checksum, is never updated.
- **A restore's copy is held to the checksum on the Linux worker.** Every file of a share-driven SQL
  Server restore is hashed as the worker read it from the share and again on the target after the
  copy, copied again over itself up to `copy_max_retry` when they differ, and recorded file by file.
  A file already on the target is skipped only when its hash is the one its backup recorded - no
  longer because its size matched. **Behaviour change:** a file that is not proven fails the copy,
  and the restore does not run; an entry with no `integrity` block is refused (run `upgrade-config`).
- **Every backup run records each file it wrote, with its sha256, and is verified.** The five
  engine scripts print one `FILE` line per file - the hash taken where the file lies, and the
  engine's own check: SQL Server `RESTORE VERIFYONLY ... WITH CHECKSUM` (the page checksums are now
  re-read), PostgreSQL `pg_verifybackup` against the backup's manifest, Oracle `VALIDATE
  BACKUPSET` on the run's sets; archived WAL segments are hashed as they are archived. Every run is
  written to the backup catalog. **Behaviour change:** a file the script could not hash, or whose
  check failed, now fails the run, and so does a catalog that cannot be written - a backup that was
  neither verified nor recorded no longer reads as success.
- **Where each backup file is on its server, and whether it still is.** The catalog keeps a file's
  path on the server itself beside the path its engine wrote inside a container, and `on_disk` /
  `checksum_matches` - held to the checksum the catalog stored. A copied file keeps the same on both
  the source and the target side. **`backup_restore.cli verify-backup-files`** re-hashes catalogued
  backup files on their own servers (read-only), updates both answers, names every file that
  changed or vanished, and exits 1 when one did.
- **The first checksum a backup or a copy records is never updated** - it is what every later
  check is held to. A later check is recorded beside it; the store refuses a different value over a
  stored one, and so does the database itself, by a trigger, whoever writes.
- **Every restore entry states an `integrity` block, with `copy_max_retry`.** It says how a staged
  file is proven before it is used: hashed at the source before the copy and at the target after it,
  and copied again over itself up to `copy_max_retry` times (default 3, 0-10) when the two differ.
  **Upgrading:** `upgrade-config` writes `{"copy_max_retry": 3, ...}` into every entry that has none
  (its `stated-integrity` step), and `restore-add` writes it into every new one; an entry without it
  is a `check-objects` violation.
- **The backup catalog in the store.** Six tables - `backup_runs`, `backup_files`,
  `backup_file_checks`, `restore_runs`, `restore_run_files`, `copy_attempts` - record every backup
  file and every copied file whole: the server(s), the file name and type, and the checksum after the
  backup, before the copy and after it, every copy attempt, and nullable virus-scan columns. They are
  created on first use; nothing writes them yet but the copy gate, which the restore paths take up
  next.
- **`common.cli file-checksum` hashes files on the host that holds them.** `{"paths": [...],
  "host": {...}}` answers one sha256 per file with its size and time, and lists the paths that are
  not there - on Linux through `sha256sum`, on Windows through .NET, so Server 2008 R2's PowerShell
  2.0 works too. It is the checksum the backup catalog and the restore gate are built on, and
  `pack-backup`, `pull-file`, `push-file` and `pack-files` now take theirs from it.
- **A python-fed SQL task reads a second database by its credential name.**
  `input.source_connection: {"server_id", "db_type", "credential_name"}` - never a password - is
  resolved like a target (the instance, the login from `users.json`, the password by its
  `password_ref`) and written to the program's stdin as `{"source_connection": {...}}`. Until now a
  fetcher could reach a source that needs no login, or hold a password in a file.
- **`input.payload_format: "xml"`** sends each batch as `<rows><row key="value" .../></rows>`, for a
  SQL Server older than 2016, which has no `OPENJSON`. `json` stays the default.
- **`rotate-password` changes a SQL Server password the server has expired.** A login refused with
  18487 / 18488 was `SKIPPED` - no session exists for `ALTER LOGIN` - and the password had to be
  changed by hand. It is now changed at login (ODBC's `SQL_COPT_SS_OLDPWD`), re-authenticated on a
  new connection and stored; a dry run says the password has expired. ODBC 17 or 18 only.
- **PostgreSQL's `LOG_FILE_SPACE`: the WAL** - files, size, `max_wal_size`, `wal_keep_size` -
  WARNING when it holds more than twice what the settings keep. Needs superuser or `pg_monitor`.
- **`DOCKER_CONTAINER_STATS` `:cpu_share` and `:disk:<mount>` rows**, and `OS_CPU_USAGE`'s
  `cores_per_socket` / `logical_per_socket`; Oracle's workload counters carry `timed_statistics`.
- **The server page carries everything the inventory says about the server, and more.** A Server
  detail section, before Databases: the fleet row and every Server Detail row (the engine build and
  patch, edition, endpoint, each engine's own facts, deployment, FCI, backup jobs, notes), the
  Config tab with its advice, every host field the OS collectors keep, services, top processes,
  network and event log, security counts and the findings - from the inventory's own record, no
  query added. The build and edition also join the page's header line. Until now the page showed
  no version on any engine.
- **`backup_restore entry-active`: backup and restore entries switched on or off by their flag
  alone.** `{"backup_ids": [...], "restore_ids": [...], "active": false, "note": "..."}` writes each
  named entry's `active` and nothing else - every id named or none, the note appended to the
  entry's own, and an entry switched on first held to the loader the scheduled app uses. Until now
  the only way was `backup-add` / `restore-add` with `replace`, which restates the whole entry.
- **`metric-severity` with `metric_code` `"*"`: every metric of one server at once.** It writes the
  target-level `metrics.severity_map`, with its reason in `metrics.severity_map_note`; a metric's
  or an item's own map still wins key by key. For a server whose every alert is expected, such as
  a VM that is switched off.
- **`metric-toggle` takes a `reason`.** With `state` off on one metric it is written as that
  override's `disabled_reason`; switching the metric on clears it, as before.

### Changed

- **A copy is proven by its checksum and its size in bytes** (1.245), on every copy path - a
  restore's, a copy-only run's and the repository copy. The same hash with another size is never
  proof; the attempt names both sizes and the file is copied again. The store holds it too
  (`ck_restore_run_files_size`). The backup catalog is schema 2, reached in place on PostgreSQL.
- **A backup job names its databases as a list.** Every job states `"databases": [...]` and
  `"all_databases"` (true for every user database), as a restore entry does. The old comma string
  in `env.MSSQL_DATABASES` is moved into the list by `upgrade-config` and refused in `env` from now
  on. PostgreSQL, Oracle and MySQL jobs take the whole cluster: `all_databases: true`.
- **Every backup entry states where its backups go, and every restore entry where it reads them.**
  New mandatory fields `offload_*` (a repository, its folder, the copy retries, a scan, deleting
  the source after a proven copy, a Windows source share, and how long the repository keeps each
  copy by file type - full, diff, log) and `restore_from`. `upgrade-config`
  writes them as "off" / `server`, so nothing changes until an entry turns the new flow on. The
  flow itself is the next work.
- **Every copy path is held to the checksum**, not only the Linux worker's: a Windows node's share
  copy and the host-to-host copy of PostgreSQL, Oracle and container SQL Server restores.
  `copy-backup-dir` takes `plan_only` and `replace` and answers `files`.
- **The CPU tile says "logical CPUs"**, and "N threads per core" when the two counts divide:
  *32 / 32 logical CPUs online / total · 1 socket, 16 cores, 2 threads per core*.

- **A PostgreSQL or Oracle server page states what SQL Server's does, from what it reads.** A
  container's CPU tile is its share of the CPUs it may use with *1.35 of 8 CPUs busy* and what the 8
  is (its limit, or the host's count), not `docker stats`' 319 %; its Disk space tile is the volume
  it writes to, from `df` inside it. An Oracle with no host access takes its CPU from its own
  counters, and reads *not timed* where `timed_statistics` is off. The Disk space tile takes only
  fullness, never a file's or a database's size. The Databases table gives an Oracle database its
  size and file count, says n/a for CHECKDB on an engine that has none, and puts PostgreSQL's WAL
  on its header line.
- **The CPU tile prints the processors in one form for every host**, as the OS counted them:
  *3 sockets, 17 cores (8 + 6 + 3)*, *1 socket, 30 cores* - no longer `N sockets × M cores` where
  the total happened to divide.
- **A metric that only failed to collect is told to fix the collection** on both report pages'
  problem lists, not given its metric's advice (*find the top process*, *free space*) for a
  reading that was never taken. A real reading beside the failure keeps the metric's advice.
- **Disk latency and page life expectancy are judged on the last hour on both report pages.** The
  server page and the inventory graded the newest row: for disk latency that is the average since
  the engine started, so a stall eight days old stayed CRITICAL and a file slow right now could be
  missing; for page life expectancy, one reading. They now difference the file counters the store
  already keeps (the slower of read and write over the last hour, each direction with at least 20
  I/Os) and average the last hour of PLE readings, with the same thresholds. The latest interval,
  the last 24 hours and the since-boot figure are printed beside the grade; the latency chart draws
  each interval. The collector and the alert reports are unchanged.
- **Oracle's `PERFORMANCE_IO_LATENCY` carries its raw counters** (`reads`, `writes`,
  `io_stall_read_ms`, `io_stall_write_ms`, `counters_since`) on 9i+ and 8i, so an Oracle file gets
  the same windows.
- **CPU, the disk queue and the wait sample are read over the last hour on both report pages.**
  The page keeps the severity the collector stored on at least half of the hour's samples - its
  own thresholds and remaps - and prints the hour's average, peak and samples not OK beside it. One
  sample over the line no longer colours a tile; half an hour of them does, even when the newest
  sample is calm. A wait finding the hour did not hold is lowered. Alerts are unchanged.

- **An instance's `report_policy` keeps only `disabled_metric_codes`.** `enabled`,
  `severity_overrides`, `disabled_event_codes` and `disabled_report_events` were read by nothing;
  `upgrade-config` removes them where they hold their empty default (step `unread-report-keys`)
  and names any that holds a value. To lower a status on one server use `metrics.severity_map`.
- **`report_policy.disabled_metric_codes` silences alerts and no longer stops collection.** The
  metrics it names on a target are collected and stored, and kept out of the warning / critical
  reports that go to Telegram - the per-target twin of `collect_only`. A list kept for a noisy
  alert had also emptied the store: a SQL Server whose nine `OS_*` codes were listed from before it
  had SSH showed no sockets, cores or host RAM. **Upgrading:** a code listed because the metric
  cannot run on that target (no SQL for its version, no rights) starts running; switch it off with
  `metric-toggle` (`state` off, its `reason`) instead. A metric without a way onto the host is
  skipped by itself, as before.
- **SQL Server on Linux: `SYSTEM_CPU_MEMORY` reads what SQLPAL can see.** The scheduler monitor's
  system idle time read 0 on every sample (a host 17 % busy showed `CPU 100 pct`), the process
  memory read 4.1 GB beside a Total Server Memory of 21 GB, and the "physical memory" is the
  engine's own limit (`memory.memorylimitmb`). On Linux the `cpu` row now grades SQL Server's own
  share (`cpu_basis=sql_process`), what the engine holds is its committed memory
  (`sql_memory_held_mb`, `sql_committed_mb`), and the memory rows grade their low-memory flags only
  (`memory_scope=sql_server_limit`). Windows is unchanged. The server page says which share and
  which limit it is showing, and the inventory takes no host RAM from a Linux limit.

### Fixed

- **A PostgreSQL WAL job no longer fails its first run after the catalog exists** with
  `env[CATALOG_AFTER] is empty`.
- **A PostgreSQL WAL job no longer re-lists segments it already recorded.** Its script compared
  segment names as numbers whenever both looked numeric, so once the newest recorded name was all
  digits it listed older segments again (every run failed on a duplicate key) and missed the new one.

- **`rotate-password` counts what it rotated.** It read an `ok` no result carries, so a clean
  rotation printed *rotated 0 of 1 login(s)* with `failed: 1`; a failure's reason named no ref.
- **A Windows host whose performance counters are slow to load keeps its free-space rows.**
  `OS_DISK_USAGE` read the PhysicalDisk counters without a limit, and the first read after the
  WMI provider had gone idle took 41 s on one host - past the metric's 30 s - so the script was
  killed and the volume rows, read in milliseconds, were lost on 33 runs of 33. The reads now run
  to a 22 s budget, and one that runs out leaves `disk_perf_counters = TIMEOUT` at `LOGGING`
  beside the volumes. The inventory no longer lists that note, or `NOT_REGISTERED`, as a drive:
  the three page builders read one list of the rows that are not a volume.
- **An Oracle older than 10g no longer runs the RMAN backup SQL.** `BACKUP_AGE` and
  `BACKUP_LAST_RESULT` read `v$rman_backup_job_details` (10g Release 2); their one Oracle variant
  claimed every release, so on 8i they failed every cycle unless each target switched them off. The
  catalogue now bounds them to 10g and later, with an unsupported variant naming the reason.
- **The Workload sections print the online / total CPU pair wherever the engine stated it**,
  `32 of 32` included, as the CPU tile does - one server read `32 / 32` on its tile and `32 CPUs`
  below it.
- **`build-showcase` no longer breaks a page's `\u003e` escapes.** It read a `login` value raw,
  took the backslash of `\u003cnot-provided\u003e` for a `DOMAIN\login` separator and learnt
  `u003e` as a credential: sixteen invalid JSON escapes on the 0.30.0 showcase's inventory page. A
  page's value is decoded before it is read as a name, and a `<placeholder>` is not a name.
- **A backup or restore that finished is no longer recorded `TIMEOUT`.** The stale-run check read
  the open rows, and a run that wrote its own `DONE` and exited before the check wrote had the
  `TIMEOUT` written over it, with a timeout alert, in the same second. The check now writes only a
  row that still says RUNNING. Named in the v0.30.0 note's *Known not to work*.
- **`metric-toggle` no longer leaves `"metric_overrides": {}` behind**, and no longer says *nothing
  to change* when switching a metric on took it off `report_policy.disabled_metric_codes`.

## [0.30.0] - 2026-10-19

### Added

- **`instance-active`: one instance switched on or off for every app.** `{"server_id": ...,
  "active": true}` writes that record's `active` flag in `db_instances.json` and nothing else;
  `metric-toggle` stays the metrics app's own switch under it, and the answer says when that one is
  still off. There was no command for it - `instance-add` with `replace` rewrites the whole record
  and its login.
- **`metric-severity` takes a list.** `{"items": [{server_id, metric_code, metric_item,
  severity_map, note}, ...], "data_dir": ...}` writes every remap in one write of
  `db_instances.json`, or none: the first remap refused names its place (`items[3]`) and the file
  is left as it was. The answer carries one result per remap, in order.
- **`metric-env`: a collector script's inputs on one instance.** `{"server_id": ..., "env":
  {"PG_BACKUP_DIR": "..."}}` sets `metrics.collector_env` (with `metric_code`, that metric's own
  block); a value of `null` removes a variable, and a name that carries a secret is refused. A
  PostgreSQL target whose base backups are not in the default folder states it here - one that
  states none reads *never backed up*.
- **`sql_tasks run-sql-adhoc`: SQL that is not a registered task, against one `server_id`.** One
  JSON object (inline, `@file` or `-`): `server_id`, `database`, `sql_text` or `sql_file`, an
  optional `credential_name`, and `run-sql`'s own options. The app resolves the login from `data/`
  (the instance's `default_credential_name` or the one named, the password from the secret store)
  and calls `common.cli run-sql` with it on stdin - `run-sql` itself reads no secret store. **Rolled
  back unless the request says `commit` or `autocommit`**, and a write costs one typed `yes`
  (operation `run-sql-adhoc`, level 50 in `emergency_operations.json`; a node whose own ladder does
  not list it prices it strictest). The answer is `run-sql`'s, passed through; `--dry-run` prints
  the request with the password masked.
- **`sre run-cmd-adhoc`: one shell command on the host of a `server_id`.** The host twin of
  `run-sql-adhoc`: `command` or `script`, and `run-cmd`'s own `runtime`, `sudo`, `format` and
  `timeout_seconds`. The app resolves the host login from the instance's `cmd_access` and calls
  `common.cli run-cmd` with it on stdin. **Every run asks for one typed `yes`** (operation
  `run-cmd-adhoc`, level 50) - a shell command cannot be classified - and the question names the
  command and where it runs: an instance with a `container_name` runs it inside that container
  unless the request says `"runtime": "host"`. The command's output is the answer and is not copied
  into the runtime log; `--dry-run` prints the request with the password masked.
- **`metrics collect --test-run`: the metrics tried on one named target, nothing kept.** For a
  version the estate does not run yet, on a lab instance the inventory keeps switched off: the named
  target is reached anyway, every metric its engine has runs (the interval does not apply), and each
  metric's rows are printed as graded. No run row, no results, no health rebuild, nothing for an
  alert to read. A target that states no `major_version` is refused - with none, every variant
  matches and the last one listed answers, which for Oracle is often the 8i file.
- **The SLA app judges backups and restore drills.** Two policy models: `backup_rpo` reads each
  target's newest backup results against `backup_policy.json` (log backups included; a database the
  policy requires with no backup is a breach; the data backup - the newest of FULL or DIFF - held to
  its own objective; the counts are of databases), and `restore_drill` reads every restore drill against
  `restore_drill_policy.json` and a policy's `rto_target_seconds`. Packaged policies
  `ALL_BACKUP_RPO_24H` and `RESTORE_DRILL_RTO_30D`; a node's own `sla_policies.json` takes them when
  its owner adds them - read the backup and drill policy files first, every breach there turns the
  page red. A drill that was switched off keeps its last success in the history for ever: an
  override in `restore_drill_policy.json` with `"required": false` retires that database, and
  neither the policy nor `restore-drill-status` judges it any more. A backup policy whose overrides
  give some databases no data-backup objective (`"data_backup": null`) no longer fails the summary.
- **Latency percentiles are collected** on all three engines, recorded and never graded:
  `QUERY_LATENCY_PERCENTILES` (SQL Server 2016+, per Query Store interval: execution-weighted
  p50 / p95 / p99 of plan averages, and the maximum; a database without Query Store is skipped),
  `ORACLE_WAIT_LATENCY_HISTOGRAM` (`v$event_histogram`, real I/O and commit-latency
  distributions) and `POSTGRES_STATEMENT_TOTALS` (`pg_stat_statements`, or one `NOT_INSTALLED`
  row). `dbabrain.lib.latency_percentiles` turns them into interval percentiles, and the server
  page shows them in a *Latency percentiles* section - PostgreSQL's with the share of the
  interval's calls they cover, since a statement first seen in the newer collection is left out.
- **`ORACLE_ADR_INCIDENTS`** (metric 98): ADR incidents and active problems, read from
  `v$diag_incident` / `v$diag_problem` / `v$diag_info` - from inside a PDB, no file access.
- **Oracle 11g and later now collect** `AVAILABILITY_DATABASE_HEALTH` (Data Guard lag),
  `BACKUP_JOB_STATUS` (RMAN jobs), `LOG_RECENT_CRITICAL` (the ADR alert log), `LOG_REUSE_WAIT` (a
  stuck archiver) and `LOCK_SLEEPING_OPEN_TRANSACTION`. RMAN's job history is CDB-level: a target
  connected to a PDB sees none of it.
- **`OS_CPU_COUNTERS`: the host's CPU and the database process's, as totals since boot.** Windows
  and Linux, every 15 minutes, ungraded. The Workload section turns them into the host's and the
  database's CPU over 15 minutes, an hour and a day - and they are the only CPU reading a
  PostgreSQL server has. The process is found by port on Windows and by container, process tree or
  port on Linux; where the host cannot tell which process is the database, the page says why.
- **PostgreSQL's waits are sampled** (`PERFORMANCE_WAIT_STATS`, PostgreSQL 10+): ten reads of the
  active sessions' wait events half a second apart, inside one statement, graded by SQL Server's
  rule - WARNING when I/O, in-memory contention, a pinned buffer or a synchronous-standby commit
  holds half the sampled waits of a server with at least two sessions waiting; lock waits reported,
  never graded.
- **PostgreSQL's temp space** (`STORAGE_TEMP_SPACE`, 12+): the temp files in use now, by backend,
  graded 85 % WARNING / 95 % CRITICAL against `temp_file_limit` - the per-process limit past which
  PostgreSQL fails the query. With no limit set, reported and never graded.
- **Oracle's running scheduler jobs are listed** (`SQL_AGENT_JOB_RUNTIME`, 10g+) as SQL Server's
  Agent jobs are - running with elapsed seconds, enabled with their next run - and a job past the
  `max_run_duration` it declares itself is WARNING.
- **Deadlocks graded on Oracle and PostgreSQL** by SQL Server's rule - any in 24 hours WARNING,
  five CRITICAL. Oracle 11g+: ORA-00060 in the alert log (`v$diag_alert_ext`), read hourly because
  that view scans the whole log - a variant may now state its own `repeat_interval`. PostgreSQL:
  "deadlock detected" in the server log, through `POSTGRES_SERVER_LOG`.
- **The Workload section on Oracle and PostgreSQL.** `PERFORMANCE_WORKLOAD_COUNTERS` now runs on
  both. Oracle: DB CPU and the host's busy time from `v$sys_time_model` / `v$osstat` (10g and later,
  `v$sysstat`'s session CPU on 8i and 9i), and its throughput from `v$sysstat` - transactions, user
  calls, executions, hard parses, logical and physical reads, redo, logons, deadlocks. PostgreSQL:
  `pg_stat_database` - transactions, block hits and reads, rows read and written, temp files and
  bytes, deadlocks, sessions - and WAL generated on a primary.
- **The CPU, Memory and Disk space tiles say what their percentage is of**: `48 / 60 CPUs online /
  total`, `254 / 400 GB used / total`, the worst volume's size and free space - read from totals
  the collectors already write, on every engine. The CPU pair is stated where the engine may use
  every CPU too (`32 / 32`), and the cores per socket only where they divide (`3 sockets, 17 cores`).

### Fixed

- **`metric-severity` and `metric-toggle` keep `db_instances.json` in its own indent.** Both wrote
  it back at a 1-space indent whatever the file used, so one remap of a 2-space file was a diff of
  every line in it.

### Changed

- **A slow metric no longer holds every other metric of the estate.** A collect pass ran one
  server's metrics one after another and ended with its slowest server, and the daemon started no
  other pass meanwhile: the nightly index-fragmentation scan (1009 s on the largest instance) left
  `INSTANCE_STATUS` unsampled on every server for ~18 minutes. A pass now runs **one batch per
  server and metric `category`** - a category's metrics on one server still one after another, the
  batches at once - and `APP-METRICS` is `run_mode: async`, `max_parallel: 4`, `repeat_interval: 1`:
  the next pass starts a second later while a slow batch runs. A batch is claimed by one pass at a
  time (a lock file under `runtime/metric_claims/`, released with its process); a held one is
  skipped and counted (`skipped_claimed_count`). **A server may now get one session per category at
  once** - one per server before. `collection.max_parallel_servers` caps batches at once in a pass.
- **A collect pass reads every metric's interval in one query**, not two per (target, metric) pair -
  ~1,600 new store connections a pass before, the store having no pool - and a pass with nothing
  due writes no run row, archives nothing, rebuilds no health and prints nothing. A scheduled pass
  no longer prints a line per metric it leaves out (`--dry-run`, `--test-run`, `--target-id` and
  `--metric-code` still do). The health rebuild after a pass reads only that pass's rows by time:
  `metric_results` has no index on `run_id`, and every pass ended with a scan of the whole table.
- **`INSTANCE_STATUS` every 30 s** (was 60), so an availability counted in minutes has two samples
  in each.
- **A SQL metric records how long it took**, and the server page shows a **connection probe**.
  `metric_results.execution_time` was written for scripts only; now every SQL collection carries its
  wall time (connect, statement, close). INSTANCE_STATUS taken every 30 s becomes a probe whose
  p50 / p95 / p99 and maximum over the last day, per instance, open the server page's Latency
  section - recorded, not graded. Rows from before the upgrade hold no time.
- **Availability counted in minutes.** A new SLA `aggregation: "minutes"` (time SLOs only): a UTC
  minute is up when any sample in it is good and down when every one failed, the cloud SLAs' rule;
  a minute with no sample is neither and lowers coverage. New policy `INSTANCE_AVAILABILITY_24H`:
  INSTANCE_STATUS on SQL Server, Oracle and PostgreSQL, 99.9 % of minutes over 24 h.
- **Burn-rate alerts, a 30-day availability policy, and availability by calendar month.** A policy
  of `aggregation: "minutes"` may list `burn_rate_alerts` - pairs of a long and a short window and
  a factor (Google SRE Workbook): a pair fires when both windows burn its error budget at or above
  the factor. A `page` pair turns a passing result into the new status **`BURNING`**, which sends a
  Telegram message when it starts and when it ends; a `ticket` pair is shown on the SLA page only.
  New policy `INSTANCE_AVAILABILITY_30D` (99.9 % of minutes over 30 days) carries the three standard
  pairs (14.4x 1 h / 5 min, 6x 6 h / 30 min, 1x 3 days / 6 h). A policy with
  `calendar_month_report: true` adds a table to the SLA page: this calendar month to date and the
  previous month, per instance; a closed month is counted once, archive included, and kept under
  `runtime/sla/months/`. Minutes are now counted in the store, not row by row in Python.
  **`APP-SLA-VALIDATE` runs every 5 minutes** (was hourly), every policy each time.
- **Every `app_commands.json` field is required**, and every shipped record states all 14 -
  `run_mode`, `max_parallel` and `note` included, which six commands left to the daemon.
  `upgrade-config` (step `earlier-defaults`) writes into a node's records the value the daemon had
  been giving each field left out, so nothing a node runs changes; a record without
  `app_command_id`, `log_scope` or `time_window` is left for the configuration check to name.
- **The Workload CPU is no longer 0% on SQL Server Standard, Web and Express.** Those editions keep
  no Resource Governor CPU total, and the page differenced a flat zero into *CPU used 0.0%* on busy
  instances. The CPU rows now come from the best source each target has - the engine's own total,
  the host's count of the database process, or SQL Server's per-minute scheduler samples (marked
  ≈) - and name it. The percentage is of the CPUs the engine may use: the header reads **48 of 60
  CPUs online** on an instance its licence holds to 48, where it used to say 60. Nothing to do; the
  first collection after upgrading replaces the zero.

- **More of the server is graded** (thresholds approved by the operator):
  - SQL Server: `DATABASE_STATUS` grades the system databases too, and a stopped SQL Server Agent
    is CRITICAL (Express and pre-2008 R2 SP1 builds excepted; on Linux, where Agent runs only
    when `mssql-conf` enables it, a stopped Agent is OK unless an enabled scheduled job waits for
    it); an instance with no job has an OK `SQL_AGENT_JOB_INVENTORY`, not NO_DATA; `INSTANCE_CONNECTIONS` grades
    sessions against a configured `user connections` (90 / 80 %); `LOG_RECENT_CRITICAL` pages on
    severities 19 and 20 too, and for 120 minutes after an error rather than the whole 24 hours it
    reads; worker starvation (`THREADPOOL`, scheduler work queues) has its own row in
    `PERFORMANCE_WAIT_STATS`, graded at any rank; new `MEMORY_GRANTS_PENDING`
    (102): queries waiting for workspace memory in two samples 5 s apart; new
    `PERFORMANCE_IO_LATENCY_INTERVAL` (104): I/O latency over 10 s inside one run - log writes
    50 / 20 ms, data reads 200 / 50 ms - where the old metric could only grade the average since
    the engine started.
  - PostgreSQL: multixact age beside transaction-ID age (90 / 75 % of the freeze limit); the
    primary grades each standby's replay lag (1 GB / 100 MB); new `POSTGRES_CHECKPOINT_PRESSURE`
    (103), recorded only - its counters are cumulative and an interval view does not exist yet.
  - Oracle: `PROCESS_LIMIT` for 9i and later (90 / 80 %, read from `v$parameter` inside a PDB);
    archive destinations not `VALID` are CRITICAL; a PDB not open `READ WRITE` on a primary is
    CRITICAL; temp space is measured in use now (`v$tempseg_usage`) rather than as allocated
    extents, which read near 100 % for good; data-file space grades each **tablespace**, the
    files kept as recorded rows; from 12c, `DATABASE_USER_PERMISSIONS` leaves out the accounts
    Oracle maintains by its own flag, not a list of names that missed every account added since.
- **The session holding the locks is named on PostgreSQL and Oracle too** (1.149):
  `LOCK_TRANSACTION_HOLDERS` ports SQL Server's rule - CRITICAL when an old transaction blocks
  somebody, or a session-scope lock (`pg_advisory_lock`, `DBMS_LOCK`) is held by an idle session.
  A metric's `sql_settings` may now be stated per variant; the SQL Server lock-scan limits are.
- **A failed Oracle scheduler job pages** (1.149): `JOB_FAILED` on Oracle 10g+ - SQL Server's fail-rate
  rule over `dba_scheduler_job_run_details`. A job the DBA has disabled is left out, as SQL Server
  leaves out a disabled Agent job; a one-off job that dropped itself after failing is not.
- **A Diagnostics section on the server page** (1.167): the newest error log / alert log reading,
  ADR incidents and Health Monitor, memory dumps and `sp_server_diagnostics`, the PostgreSQL server
  log and corruption, one table on every engine; a finding that cleared is not shown.
- **Availability Group queues and tempdb contention** (1.161): a healthy replica 100 MB behind is
  WARNING (Redgate's default), with the estimated redo time and data loss; waits on tempdb's
  allocation pages at both ends of the wait sample are WARNING.
- **The PostgreSQL server log is read** (1.165): new `POSTGRES_SERVER_LOG` (106) for a container -
  PANIC, corruption, disk full, out of memory, a crashed backend CRITICAL within 120 minutes;
  PostgreSQL's own "checkpoints are occurring too frequently" is WARNING (1.145). **A host install
  is read too**: with no container and an SSH `cmd_access`, its log files - `PG_LOG_FILE` or
  `PG_LOG_DIRECTORY` in the target's `collector_env`, else Debian's and the RPMs' places. Two
  clusters found on one host are named and not read until one setting says which; a log only
  `postgres` may read needs `sudo -n`, and says so when it is not allowed.
- **An I/O latency SLO** (1.155): `SQLSERVER_IO_LATENCY_24H` - 99 % of the 10-second samples of
  `PERFORMANCE_IO_LATENCY_INTERVAL` within its latency thresholds over 24 h.
- **The Oracle SLA policies measure a modern Oracle** (1.150): `SHARED_POOL_FREE`, `LIBRARY_CACHE`
  and `BUFFER_CACHE_HIT` existed for 8i only; from 10g they read `v$sysmetric`'s last minute at
  check_oracle_health's defaults (98 / 95 %, shared pool 10 / 5 %) - a minute with under 100
  logical reads a second is not graded for the buffer cache, since an idle PDB reads 0 - and the tablespace policy reads
  `STORAGE_DATA_FILE_SPACE`.
- **An unexpected sysadmin is named** (1.148): `SECURITY_LOGIN_HEALTH` lists enabled sysadmin
  members other than the monitoring login and SQL Server's own accounts - run only when the
  monitoring login is sysadmin, skipped otherwise.
- **Mirroring and log shipping are graded** (1.148): `AVAILABILITY_DATABASE_HEALTH` read
  Availability Groups only and did not run on 2008 R2; log shipping is judged by its own
  configured thresholds, an asynchronous mirror's normal SYNCHRONIZING is OK.
- **SQL Server's own incidents** (1.164): new `SERVER_DIAGNOSTICS` (105) - a memory dump in the
  last 120 minutes CRITICAL, 7 days WARNING; `sp_server_diagnostics` components. Oracle's
  `ORACLE_ADR_INCIDENTS` reads open critical Health Monitor findings too (1.166).
- **Corruption pages on every engine** (1.159, 1.160): `DATABASE_SUSPECT_PAGES` was SQL Server's
  only. PostgreSQL 12+ reads `checksum_failures` per database - a failure within 30 days CRITICAL,
  older recorded, a cluster without data checksums said once; Oracle 10g+ reads
  `v$database_block_corruption` - what RMAN found - CRITICAL, NOLOGGING blocks WARNING.
- **`LOCK_TRANSACTION_HOLDERS` no longer pages on a lock count the counter kept from a past peak.**
  `Lock Owner Blocks` is refreshed periodically and was seen reading an Agent job's 15.7 M locks
  for eight minutes after the job ended, naming the only open transaction - one second old - as
  CRITICAL. Above the limit the scan is still skipped, but the count is credible only if the oldest
  open user transaction could have built it at `sql_settings.lock_count_credible_locks_per_second`
  (2,000,000); otherwise the row is WARNING, says the counter shows a past peak, and no session is
  CRITICAL. **`lock_scan_skip_above` is 2,000,000** (was 500,000), the operator's choice: above
  the 1.2 M that stalled a server in October, so a lock manager of 1.2 to 2 M is scanned again.
- **`LOG_FILE_SPACE` pages a transaction log that cannot grow** - autogrowth off, or capped at
  `max_size` - CRITICAL at 95 % used, WARNING at 85 %. A log that can still grow is LOGGING as before:
  its full disk is the CRITICAL. tempdb's log is included.
- **A backup policy judges the data backup as the newest of FULL or DIFF** (`data_backup`, 48 h by
  default): a weekly FULL with a daily DIFF is compliant without a per-server override. FULL keeps a
  bound of its own (240 h), and LOG is 120 minutes to a critical. A policy file without `data_backup`
  is judged exactly as before.
- **`STORAGE_DISK_FREE_SPACE` runs every 300 s**, not 3600: it is the CRITICAL for every data and
  log file that can still grow.

- **`LOCK_TRANSACTION_HOLDERS` grades an idle session holding an application lock it owns.**
  `sp_getapplock @LockOwner = 'Session'` holds a lock with no transaction open, so no lock metric
  went past WARNING however long an idle session kept one - and its waiters give up at their own
  `@LockTimeout` and retry, so no wait ever grew. Both variants (2012+ and 2008 R2) now take such a
  lock in any mode and grade the session by how long it has been idle: **WARNING after 5 minutes,
  CRITICAL after 30, CRITICAL at once when somebody waits on it and it has been idle 60 s**
  (`DECLARE`s in the `sql_settings` shape: `applock_idle_warning_seconds`,
  `applock_idle_critical_seconds`, `applock_idle_abandoned_seconds`). The message gains
  `session_applocks=`, `applock_idle_seconds=` and up to five lock names; `lock_seconds` is the
  larger of the transaction's age and that idle time.

## [0.29.0] - 2026-10-12

### Changed

- **The package is `dbabrain`, and `db_ops` is gone - no alias, no fallback.** `import db_ops`
  becomes `import dbabrain`, `python -m db_ops.<app>.cli` becomes `python -m dbabrain.<app>.cli`,
  the `db-ops` command is removed (`dbabrain` is the one command), and every environment variable
  `DB_OPS_*` becomes `DBABRAIN_*` - `DBABRAIN_SECRET_KEY`, `DBABRAIN_NODE_ROLE`, `DBABRAIN_HOME`,
  `DBABRAIN_DATA_DIR`, `DBABRAIN_TIMEZONE` and the rest. **An old name is not read**: a service
  that still sets `DB_OPS_SECRET_KEY` starts without its passphrase. The image lays the tool out
  under `/app/tools/dbabrain`, and the console's default mount is `/dbabrain/`.
- **What keeps its name** is what lives outside the code: the store's database and schema (as your
  `store_config.json` states them), its schema-version rows, a host folder, a certificate, a
  docker container or network, the marker inside the secret store. Nothing in the store changes.
- **The display name and the scratch names follow.** Help text, one log line and two page titles
  (`DBA Brain · Reports`, `DBA Brain · SLA / SLO compliance`) no longer say `DB Ops`. A transfer's
  partial file is `<name>.dbabrain_partial`, the Oracle restore's work files are
  `/tmp/dbabrain_restore.rman` and `.sql`, the PostgreSQL restore's start log is
  `dbabrain_restore.log`, and it stages in `dbabrain_staging` (`<data_dir>_dbabrain_staging`,
  `dbabrain_restore_staging`) and copies WAL to `dbabrain_wal` unless the entry states
  `PG_STAGING` / `RESTORE_STAGING`. What an earlier version left under the old scratch name is
  read by nothing and can be removed - on a PostgreSQL restore target, `dbops_wal` and a
  `dbops` staging folder a failed restore left. The backup folders (`.../backup/dbops`) and the
  RMAN tags keep their names: they are on your hosts, or they are the name a backup carries.
- **The file that marks a restore's staging folder is `.dbabrain-staging`, and a folder that is
  already marked keeps its marker.** The name is the restore entry's to state (`staging_marker`;
  `copy-backup-dir` and `prune-staged-backups` take it as a request field). `upgrade-config` (step
  `earlier-defaults`) writes `.dbops-staging` into every entry that has a `target_backup_dir` and
  states none, because that is the file its folder on the target carries - and retention prunes
  every staged file and never the marker, so a folder holding the marker alone would have been
  refused under a default of another name. An entry added afterwards marks its own new folder
  with the new name.
- **The two folders a lab database lives in are the node's to state, and the code holds neither.**
  `sre_config.json` gains `sre.docker_db.containers_dir` and `sre.docker_db.backup_mount`.
  `sre.cli create-db-docker`, `move-db-docker` and `control.cli worker-create-db-docker` take a
  flag, else that block, and nothing else: `create-db-docker` and `move-db-docker` require
  `containers_dir` in their request, and a SQL Server lab requires `backup_mount` (an empty string
  asks for none). Until now both were constants in the code - a move and a forced re-create find a
  lab under the folder and its name, so a folder the code assumes is a folder nobody chose.
  `upgrade-config` (step `earlier-defaults`) writes the two earlier constants,
  `/opt/db_ops/containers` and `/opt/db_ops/backup`, into a node that states none, and the shipped
  `sre_config.json` states them for a new node; a node that states none and gives no flag is
  refused by name.
- **The backup certificate's default name is `dbabrain_backup_cert`, and no existing record changes
  certificate.** A SQL Server backup job, a script-driven restore (`env.BACKUP_CERT_NAME`) or a
  share-driven restore (`source.backup_certificate.name`) that names no certificate took
  `db_ops_backup_cert`. A certificate is an object on your server and your backups are encrypted
  with it, so `upgrade-config` (step `earlier-defaults`) **writes that name into every record that
  had been leaving it to the default** before the code's default changes; only a record you add
  afterwards, naming none, takes the new one. The one value now lives in
  `lib.sqlserver_certificate`; three modules and three scripts each held a copy.

### Added

- **`control.cli deploy-code` ships the code only.** It builds the image here, loads it on the
  worker, points the worker's compose file at it, runs `upgrade-config` and `sync-config` in the new
  image and starts it - the worker keeps its own `data/`, `assets/` and `config.json`. The compose
  file and a tar of the configuration are kept first; without `--apply` it only prints the plan.

### Fixed

- **A file transfer refuses a remote path that is not absolute.** `fetch-file`, `send-file` and
  `relay-file` took `opt/...` - or `C:/Program Files/Git/opt/...`, which is what Git Bash makes of
  `/opt/...` - resolved it against the login's home on the host, and answered `COPIED`. They now
  refuse it before connecting, and say when a Windows shell rewrote the path.
- **`upgrade-config` tells a path into the package from a folder on a host.** `package-rename`
  took `/opt/db_ops/reports/a.html` - a host folder whose next part is named like a component -
  for a path into the package and renamed it, and left `../db_ops/sre`, a path that ends at a
  component's own folder, as it was. What comes before the name now decides: a relative step, the
  tool root, a checkout or `site-packages` hold the package; anything else is a folder of yours
  and keeps its name.
- **`control.cli inventory-health` fetches from the worker's folder.** Its `--host-runtime`
  default still named the folder the worker had left, so the health overlay was read from where
  nothing writes; it follows the worker's folder (`/opt/dbabrain`) now.

### Upgrading

1. **After `pip install --upgrade dbabrain`, run `upgrade-config`**
   (`python -m dbabrain.common.cli upgrade-config '{"dry_run": false}'`). Its new step
   `package-rename` points every module path, path into the package, `tools/` alias (a path
   with either slash) and environment-variable name in your `data/*.json` at the new name, and
   its step `earlier-defaults` writes `BACKUP_CERT_NAME: db_ops_backup_cert` into each SQL Server
   backup job and restore that named no certificate - **run it before the first backup on this
   version**, or that backup looks for a certificate of the new default name; read the plan first
   (`'{}'`). Then `python -m dbabrain.db.cli --config config.json sync-config '{}'`.
2. **Rename the environment variables** wherever you set them - a compose file, a service unit,
   a shell profile, a scheduled task: `DB_OPS_` becomes `DBABRAIN_`.
3. **A container deployment**: mount the tool root's folders at `/app/tools/dbabrain/...` instead
   of `/app/tools/db_ops/...`.
4. **Your own scripts** that `import db_ops` (a SQL task's `input` script, a helper under
   `assets/`) import `dbabrain`, and read `DBABRAIN_SECRET_KEY`.
5. **The console**: if your `webhost_config.json` states `"mount": "db_ops"`, the console stays at
   `/db_ops/` - that is your configuration; change it to `dbabrain` to follow the new default.

## [0.28.0] - 2026-10-09

### Added

- **The project has a page of its own: <https://dbabrain.dev/>.** What the tool does, what it
  produces and how it is put together, on one page, before anyone opens a README. The package's
  `Homepage` on PyPI now leads there; `Repository` and `Changelog` still lead to GitHub.
- **The README shows the output instead of only describing it.** Four screenshots of the showcase
  pages (fleet inventory, per-server metrics, SLA / SLO, index usage), a *What it does* table, a
  *How it works* section - one run end to end as a diagram, the answer envelope, the path from a
  measurement to an alert and from a backup to a proven restore - a diagram of who may call whom,
  and how to reach the maintainer about a donation, sponsorship or investment. The pictures are in
  `docs/img/` and travel in the source distribution with the docs.
- **An Oracle or PostgreSQL server says who and what it is.** `INSTANCE_STATUS` carried nineteen
  facts for SQL Server, two for Oracle and three for PostgreSQL. Oracle now states its machine,
  edition, full banner, database and unique name, role, open mode, log mode and archiver, platform,
  character set, RAC and start time (8i: what 8i has - no role, platform or unique name);
  PostgreSQL its build, platform, role, address and port, SSL, encoding, the connected database's
  collation, WAL level and archive mode, time zone, `max_connections` and start time. The fleet
  page's server detail prints them, each under its engine's own name - nothing is borrowed from SQL
  Server's vocabulary, and a fact an engine does not have gets no row. No new privilege is needed.
  An 8i server's machine name, collected since the 8i variant existed and never shown, appears too.
- **An Oracle or PostgreSQL server is reported in the metrics it has.** Both report pages were
  written around SQL Server's metrics: an Oracle 8i server had 26 metric codes collected and the
  fleet page read 9, a PostgreSQL server 22 and 9.
  - *Fleet page, server detail*: one row per engine metric, in the collector's own words - for
    Oracle the sessions and processes against their limits, dead sessions, tablespace free
    space, pool free memory, buffer cache hit ratio, rollback contention, invalid objects,
    unusable indexes, the index inventory, the largest segments; for PostgreSQL the wraparound
    horizon, dead tuples awaiting vacuum, bloat, long transactions, database activity,
    replication and slots, the WAL archive, invalid indexes. An Oracle database gains a size
    and a recovery model (its log mode).
  - *Per-server page*: nine health tiles for those questions, each shown only on the engine
    that has the metric. A SQL Server page is unchanged.
  - A tile with no row now says which of three things is true: `OK - none found` where its
    collector ran clean (Oracle's and PostgreSQL's blocking and long-query collectors write a
    row only when there is something to report, and those tiles read *not collected*), *no
    such metric* where none exists (TempDB on PostgreSQL), and *not collected* only
    where something could have been.

### Changed

- **A metric's SQL can take a number from configuration: `sql_settings`.** A metric definition
  may state `"sql_settings": {"name": number}`, and the number is written into the
  `DECLARE @name <type> = <default>;` its SQL file carries. Only a number, only into a name the
  file declares; anything else fails the metric with the reason. `LOCK_TRANSACTION_HOLDERS`
  is the first to use it. If you copied `metric_definitions.json` into your own `data/`, the
  metric runs with the default in its file until you add the field - nothing to do unless you
  want another limit.

### Fixed

- **A request the tool writes itself is no longer refused.** 0.27.0 began refusing a `common.cli`
  request whose value disagrees with its reference (rules R49), and the reference described two
  fields wrongly: `run-sql`'s `prelude` as an array - it is SQL text - and `authorized_by` as text -
  it is an object such as `{"channel": "telegram"}` - on `authorize`, on the emergency operations
  and on `run-cmd`. On 0.27.0 that refused, with *The request does not match its reference* and
  nothing run:
  - every SQL Server task that takes a parameter;
  - a forced run of a SQL task over Telegram (`/spbot_run_sql_task`), after the `yes` was given;
  - the bot's `/spbot_kill_spid`, `/spbot_shrink_log`, `/spbot_start_job`, `/spbot_disable_job`
    and `/spbot_restart_server`.

  All of them run again. **If you call one of those commands yourself and send
  `"authorized_by": "a name"`, send an object instead** (`{"channel": "..."}`): text there was
  never read, and is now refused with the field named.
- **`LOCK_TRANSACTION_HOLDERS` no longer scans a lock manager that is too large to scan.** The
  metric reads `sys.dm_tran_locks` whole, which latches the lock manager; with over a million
  locks held by one transaction its scan outlived the 60-second timeout and became the head of
  68 waiting sessions. It now reads the number of locks in use first, from a performance
  counter, and above `sql_settings.lock_scan_skip_above` (500,000) does not scan: it answers one
  **CRITICAL** row, `lock_scan_skipped`, and names the sessions most likely to hold the locks -
  the open transactions, largest first by log written, and the oldest - each with its login,
  host, client address, program and database. SQL Server 2008 R2 has the same guard.
- **The fleet page no longer prints a zero for a number nobody measured.** An Oracle or PostgreSQL
  server showed *PLE 0* - page life expectancy is SQL Server's metric - under a red badge, and an
  Oracle 8i instance *0 sessions* while holding hundreds: its collector counts under
  `session_count` and the page asked for `server`. A number that was not collected is now a dash
  (`n/a` in the summary) with a neutral badge, and the session count is the collector's own value
  on every engine - on Oracle it had been only the sessions whose status is `ACTIVE`. A
  PostgreSQL database no longer shows compatibility level `0`.
- **`build-showcase` takes its `extra_terms` again.** The reference described the field as an
  array; the command reads an object of term to kind (`{"SITECODE": "database"}`), as the
  shipped `data/showcase.example.json` writes it. On 0.27.0 `build-showcase @data/showcase.json`
  was refused before it read a page.

## [0.27.0] - 2026-10-06

### Changed

- **A record that leaves a which-thing fact to a default is refused where it is used** (rules R50,
  phase 2 of the owner's no-fallback rule; 0.26.0 reported these as `fallback` notices). An instance
  states `platform` when it reaches its host and SSH's `cmd_access.auth_type`; its `port`; a
  PostgreSQL / MySQL `database_name`, an Oracle `service_name`. A script SQL Server restore states
  `env.MSSQL_USER`, an SMB restore into a container `target.sqlcmd_path`, one with a certificate API
  its `certificate_api_token_ref` (no built-in ref). The record fails alone, naming the field;
  `check-objects` counts it as a violation; `instance-add` and `remote-credential-add` refuse to
  write one.
- **A `common.cli` request with a wrong value or a missing required field is refused** (rules R49):
  `error_kind` `request`, the field named, nothing run. It was only measured in 0.26.0, and a day of
  real requests on a node held no such finding. An unknown key and a deprecated spelling are still
  only measured (`DB_OPS_REQUEST_CHECK_LOG`).

### Fixed

- **A SQL task whose Python program reaches the database itself can run again.** 0.26.0 took
  `DB_OPS_SECRET_KEY` out of every `input` script's environment - right for a fetcher, which never
  needs the key to every credential - and gave a program that opens its own connections nothing in
  its place: such a task failed every run with *No decryption key provided*. Its command now says
  `"input": {..., "target_connection": true}`, and the runner writes the connection of the target
  it runs for - the one login it has already resolved for the task's own SQL - to the script's
  stdin as `{"connection": {...}}`. Never an argument, never the environment; the passphrase is
  still withheld from every script. Only a boolean counts; `sql-command-add` keeps the field and
  refuses any other spelling. A script that asks for nothing now reads an empty stdin, not the
  daemon's.
- **`worker-run` no longer prints the passphrase.** The line it echoes (`[remote] $ ...`) and the one
  a failure names showed `--key-base64 <key>` and `-e DB_OPS_SECRET_KEY="$(echo <key> | base64 -d)"`
  in clear on the master's console. Every passphrase in a shown line is now `***`; the line run on
  the host is unchanged.
- **The PostgreSQL WAL archive no longer keeps every backup-history file.** Each base backup leaves
  a `<segment>.<offset>.backup` file, and `pg_archivecleanup` keeps those unless told; they piled up
  for as long as the archive existed, and `wal_files_kept=` read as WAL growing when only they were.
  They now go with the WAL they describe (`-b` on PostgreSQL 17+, the same cut by hand before), and
  the WAL job prints `backup_history_removed=`.
- **The SQL Server backup job says what its retention removed**: `retention: <db> removed N
  file(s) past the window (<window>), below its newest full <file>`, on Linux and Windows alike.
  It deleted silently, so only the host could show the window had been applied.
- **`restore-workflow --dry-run` copies nothing.** It ran the whole copy - tens of GB over SMB onto
  the target - and dry-ran only the restore. Now the space check runs (it only reads, and its
  `space check:` line is the answer a dry run is for; a refusal is reported as what the real run
  would meet), the copy is skipped, nothing is prepared on a Windows target, and the restore and
  cleanup are dry runs over what is staged now. `restore-latest --dry-run` never copied, and still
  says nothing of the space check: it restores what is already there.
- **`upgrade-config` moves the catalogue's field names with the records'.** `config_catalog.json`
  labels each synced record by a field; a node given its catalogue before 0.22.0 still labelled SQL
  tasks by `sql_name`, so their labels read empty there while the master's gave the display name,
  and every sync from either side rewrote all 30 records with nothing in them changed. The
  shipped catalogue itself still named SLA policies by `name` and Docker connections by `engine`;
  both corrected, and the `field-names` step now renames `label_field` / `key_fields` too.
- **A daemon starting against a shared store no longer closes another node's live runs.** Its
  start-up recovery reconciles only the commands its own `node_role` runs; it reads a row's owner
  from the row's `host_name` too, so a row an older build wrote is another host's, not "pid gone";
  and a service is closed only when it is this host's with no live process. A daemon started on a
  master against the worker's store had closed the worker's web host and two runs two seconds old.
- **The SQL-task and backup/restore sweeps read a run's owner with its `host_name` column too**, as
  the start-up does: a row an older build wrote was judged on age alone there - this host's dead
  run waited for its timeout, and another host's restore was closed at its timeout rather than
  after the grace.
- **One retired SMB restore entry no longer stops every SQL Server restore.** An inactive entry
  missing a required field refused the whole file - the scheduled pass, `list-restores`,
  `restore-add`. It is kept out with its reason and listed under *Inactive and incomplete*, as the
  script-driven entries have been since 0.26.0; an active one is still refused with the file.
- **A skipped restore check says why.** Every skip of the check that opens the restored databases
  read *no target login configured* - also over an entry whose login was there and whose
  `database_mappings` was empty. It now names what is missing: the host, the login, the databases,
  the secret, a port.
- **`restore_all_databases`** on a SQL Server restore entry: every database whose FULL is on the
  share, each under its backup's name, and each one opened after the run. An empty
  `database_mappings` implied this and checked nothing; it is stated now, or the databases are
  named. PostgreSQL and Oracle restore the instance and take neither.
- **A restore target's `sqlcmd_path` is read.** Stated under `target`, it was silently dropped and
  the path inside the container inferred; it is a described `restore_target` field now.
- **`sql-target-add` takes the flat `logging_on_run` / `alert_on_error` booleans its usage shows**:
  the reference called them objects, and with R49 refusing, the documented form was refused.
- **The Query Store metric reports a frequent plan regression at CRITICAL when it is one**, not as
  the single-metric WARNING the same plan also met. Its windows, and the deadlock count's, take the
  server's UTC offset in one reading (`DATEPART(TZOFFSET, SYSDATETIMEOFFSET())`); the difference of
  two clock calls could move them by a minute, or by an hour in the deadlock count.
- **The daemon waits out a store connect that timed out or was refused**, as it waits out a restart.
  pg8000 raises one sentence for every such connect - *Can't create a connection to host ...* - with
  the socket's own words one link below it, so the daemon read the failure as permanent and exited
  on the first ten-second timeout.

### Upgrading

- **Your own scripts that call `common.cli`**: run them once with `DB_OPS_REQUEST_CHECK_LOG` set on
  0.26.0, or read their answers on 0.27.0 - a request the reference says is wrong now answers
  `error_kind: request` naming the field, where it used to run.
- A SQL task whose `input` script opens its own database connection - it calls
  `request_fill.sql_connection` or otherwise reads `data/encrypted_secret_text.json` - fails on
  0.26.0. Give its command `"target_connection": true` and have the script read
  `json.load(sys.stdin)["connection"]` and pass it to `sql_run.resolve_stated_connection`.
- A script that ran `restore-workflow --dry-run` to stage the files stages nothing now: run
  `copy-backup --restore-id <id>` for that.
- A SQL Server restore entry with an empty `database_mappings` and no `restore_all_databases: true`
  is refused - state the databases, or the flag (`restore-add` with `"replace": true`).
- **Run `check-objects` before upgrading**: every `fallback` notice it lists on 0.26.0 is a record
  0.27.0 refuses. State the field it names until it lists none.

## [0.26.0] - 2026-10-01

### Added

- **`telegram.cli command-level`** sets the level of a bot command - who may run it - instead of
  a hand-edit of `telegram_support_commands.json`: `--bot-command spbot_add_sql --level 100`, or
  `--shipped` to raise every command the file holds below this version's level (`--dry-run`
  lists them). A node's file is used as written, so a node filled from another node's bundle
  keeps that node's levels until this is run; the log's warning now names the command.
- **`upgrade-config` adds the console apps a node's `webhost_config.json` lacks** (step
  `console-apps`). `init` writes that list once, so a node upgraded in place or filled from an
  older node's bundle never showed an app a later version added - `transport`, since 0.24.0.
  Only added: an entry the file already holds is left as it is.
- **`instance-add` with `"keep_default": true` adds a second database login to a registered
  server** - a DBA account beside the monitor's - and leaves its default login and its inventory
  record as they are. Until now the only way was to register the server again with the new login,
  which made it the default. It needs a `credential_name` other than the default's, and refuses an
  unregistered server, a `db_type` or `ip` other than the record's, and an inventory field.
- **`webhost.cli bootstrap-admin`** adds the first-run `admin` / `admin` (level 100, password
  changed at the first sign-in) to a store that already holds other accounts - the console
  creates it by itself only on an empty store, so a store reused from an earlier install could
  leave nobody able to sign in. It never resets an existing `admin`.
- **`check-objects` names every active record that leaves a which-thing fact to a default** - a
  `fallback` notice per field, with what is assumed until then: an instance's `platform`, an SSH
  `auth_type`, a `port`, a PostgreSQL database or an Oracle service, a script restore's
  `env.MSSQL_USER`, a container restore's `sqlcmd_path`, a certificate API's token ref. Phase 1 of
  the owner's no-fallback rule: reported now, refused in the next release (review notes G).
- **A step down in how something is done is said in the answer, and the copy's can be pinned**
  (owner decision G4). `copy-backup-dir` answers `copy_mode` (`tar` / `sftp` / `none`) and
  `copy_fell_back`, and a restore's `COPY_DONE` says *file by file over SFTP* when the tar stream
  could not be used - it was a line on stderr, for a copy that takes hours instead of minutes.
  `"copy_mode": "tar"` on a script-driven restore entry (or in the request) forbids the step down;
  `"sftp"` skips tar. `relay-file` and `send-file` answer `replace_mode` (`posix-rename` /
  `remove+rename`), and `run-cmd` over WinRM answers `backend` (`pypsrp` / `powershell`). A SQL
  Server connection already said (`run-sql` `tool.actual`) and could be pinned (`sqlserver_driver`).
- **Transport switches that verify the machine** (review 0.25.0, B5.5; the defaults are unchanged):
  `"sqlserver_tls_verify": true` on an instance makes every metric and `run-sql` connect with
  `Encrypt=yes;TrustServerCertificate=no`, ODBC Driver 17/18 only, and no fallback to plaintext or
  pymssql; the PostgreSQL store's `sslmode` now means what libpq means (`require`, `verify-ca`,
  `verify-full`). `docs/security.md` §5a has the table, WinRM's `ssl`/`cert_validation` included.
- **`sre ssh --stdin`** reads the remote command from stdin and sends it as a script, so a command
  carrying a password is in no argument list here or on the bastion; the lab AG tool uses it (B8.1).
- **`max_file_bytes`** on a bot command parameter that takes a file caps the attachment (review 0.25.0,
  F8.3); absent, Telegram's own limit applies as before.
- **`python -m db_ops.sql_tasks.cli close-run --sql-run-id N --reason "..." --confirm yes`** closes
  one SQL task run left `running` by a process that no longer exists, and releases its target. It
  closes a row only while it is still `running`, and is never prompted for.
- **The server page lists the Query Store findings of the last 24 hours, one row per query plan** -
  still happening or cleared, first and last report, how many runs reported it, its worst severity
  and its peaks (CPU per run, the ratio to the cheapest other plan, duration, reads). The charts
  showed three regressed queries as one series with one query's message, did not draw a finding
  seen for the first time, and kept nothing once it cleared. Alerting is unchanged.
- **Accounts are managed in the console**: Administration -> Users (admins only) lists every
  account with its role, state, last sign-in and sessions, and creates an account, changes its role,
  resets its password, signs it out everywhere or disables it. Roles name the console's levels -
  Viewer, Editor, Admin, Owner - on the same 1-100 scale. Every change asks for your own password
  again; nobody grants a level above their own, changes an account above their own, or lowers or
  disables their own account there. `webhost.cli`'s user commands are unchanged.

### Changed

- **The report pages use the whole window.** Inventory, server metrics, index and SLA capped
  their content at 1180px and centred it; they now take the browser's full width. On the index
  page a long index name wraps instead of pushing its table off the screen, and so does a long
  mount point in the inventory's fleet matrix - no table of those pages scrolls sideways at
  1280 pixels or wider. The tables of one index page line up - the name column takes the same
  share of each - and *Fragmented* names an index `database.schema.table.index`, as the other
  tables do, so a name copied from it is found in *All indexes*.
- **Every `common.cli` answer says what kind of failure it was**: the envelope has a seventh key,
  `error_kind` - `null` on success, else `request`, `not_configured`, `refused`, `unreachable`,
  `failed`, `config` or `internal` - and a request that is not a JSON object is now answered in that
  envelope (it printed `{"ok": false, "error": ...}`, a shape of its own). A program reading the
  answer can branch on `error_kind` instead of matching the error text. Nothing else in the envelope
  changed. Every error the tool raises now carries its kind - a login that failed is
  `unreachable`, a refused space check `refused`, a bad `sql_commands.json` `config` - so the kind
  is right whichever module raised it; a message that began `RuntimeError:` now begins with the
  kind's class (`InvalidConfig:`, `Unreachable:` ...). Code catching `RuntimeError` or `ValueError`
  catches exactly what it caught before.
- **A `common.cli` request is checked against the reference before the command runs** - and, for
  now, only measured: set `DB_OPS_REQUEST_CHECK_LOG` to a file and every mismatch is recorded there
  (a value of the wrong kind or out of its range, a required field left out, an unknown key, a
  deprecated spelling). Refusing them, with the field named and `error_kind` `request`, is built and
  tested and switched off until real requests measure clean: switched on, the first node refused
  every SQL task, because the reference was wrong about `run-sql`'s `capture`.
- **Metrics and reports are launched every 30 s instead of every 120 s** (`APP-METRICS`,
  `APP-REPORTS-CREATE` in the shipped `app_commands.json`), so a metric is at most 30 s late past
  its own interval. An existing node keeps its schedule until it is changed with
  `common.cli app-command-set`.
- **A database running in a container shows its container's CPU and memory** on its server page,
  where both tiles read "not collected": it has no host login, so no OS collector runs for it,
  and the container's own readings (`DOCKER_CONTAINER_STATS`, collected under the same target)
  were never looked at. A target with OS or SQL Server readings keeps showing those.
- **Metric 23 judges a regressed query on all its bad plans together.** `QUERY_PLAN_REGRESSED_FREQUENT`
  held its 300 s / 1,200 s CPU threshold against each plan alone, so a statement flipping between
  two bad plans (210 s + 97 s) was never reported. The CPU of a query's bad plans is now summed,
  the query is reported once on its heaviest bad plan, and the message and the server page show
  the total (`query_bad_plan_count`, `query_bad_cpu_sec`).
- **Every `common.cli` request and answer has a static type, rendered from the reference**
  (`db_ops.lib.cli_types`, and typed overloads of `db_ops.transport.common_cli.run`). Code that
  calls a command through the transport and reads its answer under a key the answer does not carry
  is now a type error, checked in CI by mypy (added to the `dev` extra). `python -m
  db_ops.control.cli request-types --write` renders the types again after the reference changes.
- **The largest modules are split by what they do, every import path kept.** `db/store.py` into
  one mixin per table family; `reports/server_report.py` into series, health, sections and Oracle;
  `backup_restore/restore_database.py` into finding the backups, the SQL around a restore and
  running sqlcmd; `telegram/command_processor.py` into replies, permissions, CLI actions, the
  conversation, background runs and the built-in actions; `common/cli.py` into its help text, its
  request reader, and the commands that read nothing but their request (SQL, host, gated) - the
  ones that read or write configuration stay in `cli.py`; `sql_tasks/runner.py` into the plan, the
  parameters, the output and the execution on a target. Each old module re-exports every name
  it had, so code importing from it is unchanged; a test that replaces a function must now replace
  it where its caller lives.
- **The sign-in and password pages** follow the common centred-card layout, light, with a show /
  hide toggle on each password field.

- **The SLA page reads by engine and by instance.** The estate's verdict first, then one card per
  database engine (SQL Server, Oracle, PostgreSQL, Host only) with the share of its checks that
  pass and the instances to look at, a matrix of every instance against every SLI area, every
  check that did not pass with its instance, and each instance's checks folded under its engine.
  It listed SLI codes per question with no instance named, and is now in the other pages' style.
- **The instance pickers on the server-metrics and index pages show one row per engine** - SQL
  Server, Oracle, PostgreSQL, Host only - with a count each; targets with nothing collected sort
  last in their row.
- **The index pages look like the other report pages**: a masthead naming the server and its
  engine, the totals as stat cards (disabled and unusable indexes red, drop candidates, fragmented
  indexes and stale statistics amber), and every table in a bordered card. They were plain HTML
  tables. The report pages now share one stylesheet.

- **A restore's space check asks for twice the bytes it copies, on every engine, and a staged file
  is not counted twice** (§1.76). `space_check.factor` defaults to **2.0** (it was 1.5) for SQL
  Server, PostgreSQL and Oracle alike; an entry that states its own factor is unchanged. The check
  counts only the files still to stage, so a drill's second run is no longer refused by its own
  chain. **Action:** *Upgrading*, step 8.
- **Measuring the database a restore builds is opt-in.** A compressed backup says little about what
  it restores to - a 56.8 GiB chain passed at x2, restored to 366.6 GB and left its target at 96% -
  but the engineer who sets up a restore knows the disk has to hold the database, so by default only
  the copy is measured. `"space_check": {"measure_restore": true}` on a share-driven SQL Server entry
  asks the target, before each database's first `RESTORE`, what the backup's files are (`RESTORE
  FILELISTONLY`), what the database being overwritten already occupies, and what is free on the data
  volume: `free >= added x factor`, or that database is refused before any statement; a measurement
  that cannot be made is held to `on_unknown`. A script-driven entry (PostgreSQL, Oracle) that sets
  it is refused when it is read - they cannot be measured yet.
- **`check-secret` no longer sends a secret to a host read from the ref's name.** A ref no
  configuration names answers `NO_TARGET` with what to add; `allow_name_host: true` is refused.
  `rotate-password` stopped in the same release (G3.4). **Action:** *Upgrading*, step 9.
- **The tool root has an identity of its own** - `runtime/node_identity`, written once. The daemon
  hands it to every process it starts, and each run records it beside its host and pid.
- **Three unreachable metrics modules are gone**: `db_ops.metrics.health`, `.message` and `.notify`
  - an old notification path no command reached, which read `data/db_instances.example.json` and
  labelled a local time `TimeUTC:`. The `db_ops.metrics` package no longer re-exports their names;
  `status_os` / `status_db` / `status_connect` in the inventory still load and are read by nothing
  (review 0.25.0, F3.3).

### Changed - action required before upgrading

- **No password is read from the environment for anything a request names** (owner decision G3.5).
  `password_env` - on an SSH or WinRM login, in `sre_config.json`'s `<name>_password_env`, in a
  credential object, `sre --password-ref/--password-env` - is now the old spelling of
  `password_ref`: a key in the secret store. A ref is no longer looked up in the environment under
  its own name either, and `run-sql` refuses a `connection.password_ref` it is not given a
  `password` for. A password kept only in an environment variable must go into the store
  (`db-ops encrypt-secret` / `common.cli secret-set`) before upgrading. Database logins the apps
  read from `users.json` still take an environment variable of the ref's name first; none may name
  one of the node's own keys.
- **`rotate-password` changes a password only on the instance the inventory names for it**
  (G3.4): `allow_name_host` is refused, and a ref no `db_instance` uses is skipped with what to add.
- **`rotate-password`, `check-secret`, `check-secret-literals` and `check-identifiers` read the data
  dir of the `--config` they are given, and refuse one that cannot be read** (G3.1). They read the
  process's default data dir whatever config was named, and fell back to it when the config could
  not be read. A named confirmation-ladder path that is missing is refused too (G3.6).
- **A full SQL Server restore over a database that is ONLINE on its target is refused unless the
  entry says `"overwrite_existing": true`** (owner decision G2.10). `REPLACE` overwrote it after
  throwing its users out, and nothing asked. Every drill that runs again over its own last restore -
  which is every scheduled drill - needs the field; without it the next run stops at its first full
  restore and names the field. A database RESTORING or absent is restored as before. Script-driven
  SQL Server entries should also state `env.MSSQL_USER`: still `sa` when absent in this release, with
  a warning in the answer, refused in the next (G2.11).
- **A restore names its target; nothing about the target is taken from the source.** Every
  script-driven entry in `restore_config.json` needs `db_type` and `target_server_id` - also for a
  restore onto the source's own machine, where it is the source's id, stated. Such an in-place entry
  also needs `target_container`, `target_visible_dir` (the backup directory as the target container
  sees it) and, for SQL Server, `env.MSSQL_PORT`. An entry with only `target_container` used to mean
  "the source host", and a SQL Server restore then connected to the **source's** port and ran
  `RESTORE ... REPLACE` on production. `restore_by_id` - the scheduler's path - now refuses a target
  that is the source instance (same machine and same or no container, or the source's SQL port)
  before any step runs. The SQL port is never guessed (no 1433 default), and the staged directory is
  never the source's `backup_dir`. The loader names the entry and the missing field: run
  `backup-restore list-restores` after upgrading and fix what it names, one entry at a time. An
  **inactive** entry that lacks them stops nothing: it is listed under *Inactive and incomplete*
  with its reason, and the rest of the file loads.
- **A cross-machine restore stages only into a directory marked as db_ops's own.** The copy mirrors
  the source (a staged file the source no longer has is deleted) and the prune deletes by age, so a
  `target_backup_dir` pointed at anything else was emptied. A new, empty directory is marked
  (`.dbops-staging`) on first use, and an existing staging copy of the same source (it shares a file
  with the source) is adopted and marked by itself - nothing to do on upgrade. A directory that holds
  files the source does not have, and no marker, is refused with the `touch` command that marks it.
  `target_backup_dir` must be at least three levels deep, and two entries on one target may not
  share or nest one.
- **A transfer whose restore chain is unknown is refused, not copied whole**: a PostgreSQL source
  with no `_FULL`, an Oracle source whose RMAN preview names no piece (or no source container).

- **The daemon's passphrase goes in its environment, not its command line.** Start it with
  `DB_OPS_SECRET_KEY` exported and `-e DB_OPS_SECRET_KEY` (docs/11, step 3); `control deploy` does
  this for you. Children get the key in `DB_OPS_SECRET_KEY` only, never `--key` in their argv.
- **Report pages need a console login** (`web.reports_require_login`, default true) and directories
  are never listed. A link to a report from Telegram asks for a login once per browser. Same
  accounts as the console. A store with no account gets `admin` / `admin` on first run, and that
  first sign-in must change the password before any page or report opens.
- **Console changes to what runs, or to who may run it, need admin level and the password again**:
  `app_commands` command/working dir/env/role, `cmd_access`, SQL task scripts and inputs, bot
  actions, metric SQL variants, restore scripts, and every change to `telegram_users.json`,
  `users.json`, `emergency_operations.json`, `webhost_config.json`, `store_config.json`,
  `data_files.json`. Logs are admin-only; `min_level_view` is enforced.
- **Bot actions that run free SQL sit higher**: `/spbot_add_sql` 100, `/spbot_sql_to_xlsx` and
  `/spbot_sql_export` 50 in the shipped catalogue. A node's own file is used as written; one that
  still says 10 gets a warning in the log naming the fix.
- **The Vault certificate fetch verifies TLS by default**; name an internal CA with
  `certificate_api_ca_file`.
- **A request's `rules` can only make an operation harder to confirm.**
- **Two restore entries on one machine need a staging folder each, whichever instances they
  restore onto.** The check compared `target_server_id`; it now compares the machine
  (`cmd_access.host`, else `ip`, of each target in the inventory). Two **active** script-driven
  entries that share or nest a `target_backup_dir` on one host are refused when the file is
  loaded - they were deleting each other's staged files on every run. Give each its own folder
  before upgrading; `list-restores` names the pair.
- **A backup job's `cleanup_retention` under a day now deletes.** It was handed to no script, so
  each kept its own default of fourteen days. Read the value on every job that states less than
  86400 before upgrading: it is about to be applied.

### Security
- Estate data in a report (database, job, login names) can no longer close the page's `<script>`
  block and run script on the console's origin.
- The login no longer redirects to another site (`next=//evil.example`).
- No password is an argument any more: `sqlcmd` (`SQLCMDPASSWORD`), the SQL Server backup/restore
  scripts (secret batches on stdin or a private temp file), the SRE bastion scripts and MySQL check
  (stdin), the daemon and deploy (environment). `user-password-show` no longer writes the password
  into `webhost_runtime.log`. An `input` fetcher no longer inherits `DB_OPS_SECRET_KEY`.
- A password typed to the bot is redacted in the store and deleted from the chat.
- A bot value cannot add keys to the JSON request it is put in; a request cannot name the node's
  own keys as a password; service names are validated; PowerShell quoting doubles typographic
  quotes; `delete-files` refuses `..`.
- The secret stores are written atomically, under a lock, and created `0600`.

### Fixed

- **`space_check.measure_restore` reads the free space of a SQL Server on Linux.** Such an
  instance reports the free bytes with no mount point, so the lookup by mount point found
  nothing and every measured restore onto a Linux target was *could not be measured* - refused,
  or run unmeasured under `on_unknown: proceed`. The volume is now taken from a file the
  instance keeps in the folder the restore writes to.
- **A legacy Oracle target reached by `sql_access.method: "subprocess"` runs.** Started as a
  script (no `launcher`), the tool was never told to read its request on stdin and answered
  *Either --request or --connect is required* - no such target ever ran. Targets reached through
  the bridge (`"api"`) or a `launcher` were not affected.
- **`backup-add` / `restore-add` with `replace` keep the entry where it was** in
  `restore_config.json`. It was removed and appended, so one replace moved the entry to the end
  of its list and the file's diff showed nothing of what had changed in it.
- **`copy_selection` works for every engine and both ways to a target.** A restore to another
  machine ignored it: PostgreSQL and Oracle always copied their chain, SQL Server always the whole
  directory. Now `chain` copies the backups the restore applies (SQL Server: each database's newest
  FULL, DIFF and the LOGs after, with `_cert/`), and `window` copies the chain and every other file
  of `copy_recent_hours` - on the share copy too, which took the window alone and could miss the
  FULL. A point in time copies everything either way.
- **A restore whose entry asks for instance metadata and replays none says so.** The run ended
  `done` with the skip only as an event; it now ends *done with a warning*, and the skip names
  the real cause - the bundle is written by the node that runs the source's backup.
  `backup_restore.cli export-instance-bundle --backup-id <id>` exports it on the restoring node.
- **A bot reply still arrives when the message it answers is gone.** The bot deletes a typed
  password from the chat, and a member may delete their own command; Telegram then refused the
  whole reply, so the next question or the result was lost. Replies now go out without the quote.
- **Skip on a bot command's last question runs the command.** `/spbot_backup <id>` with no level
  asked for the level again after Skip, and kept waiting; the skip value (`-`, "let the schedule
  decide") is now taken and the backup runs.
- **A SQL task run left `running` by a task since removed from `sql_commands.json` is closed** by the
  sweep, with the default timeout - only when this node started it, since a shared store's other
  node may still run that task. It stayed `running` for ever.
- **A backup copied file by file keeps its source time.** When the tar stream cannot be used
  and the copy falls back to SFTP, every piece was dated by the copy; with several PostgreSQL
  chains staged (a point-in-time restore copies them all), the chain copied last read as the
  newest backup and a point in time could find no full before it.
- **A PostgreSQL restore whose source prunes its backups no longer fails in most hours.** The staging
  copy removed the files of a backup set the source had pruned but kept its folders; the listing read
  the empty folder as the newest full backup and combined it with every incremental after it
  (`pg_combinebackup: could not open file ".../global/pg_control"`). The copy now removes the folders
  the source no longer has, and the listing skips a backup folder that holds no file.
- **An Oracle or PostgreSQL server page no longer lists SQL Server metrics as "not collected".** A
  metric variant the catalog marks `"supported": false` counted as expected, so the Oracle page read
  26 of 66 metrics and the PostgreSQL one 22 of 66.
- **A PostgreSQL server's Backup area reads its backups.** The area was fed `BACKUP_LAST_RESULT`
  only and said "not collected" over a collected `POSTGRES_BACKUP_LAST_RESULT`.
- **A backup job's retention under a day was never applied.** The scripts take `RETENTION_DAYS`,
  whole days; under a day they were handed nothing and kept fourteen. A lab host on an hourly cycle
  with `cleanup_retention: 7200` held 77 GB after 31 hours. The window now reaches the script
  exactly, as `RETENTION_SECONDS`, and each engine applies it its own way: SQL Server by file age
  in minutes, never past the newest full; PostgreSQL by dropping whole chains on a nearer cutoff,
  with `pg_archivecleanup` behind it; Oracle through RMAN - the policy stays a one-day recovery
  window, the smallest RMAN states, and `DELETE BACKUP COMPLETED BEFORE
  'SYSDATE-<RETENTION_SECONDS>/86400'` runs after each level 0 that succeeded, never reaching into
  that run. `RETENTION_DAYS` is at least 1 for such a job, never absent.
- **Three lab restores onto one machine deleted each other's staged backups.** See *Changed -
  action required*: 21 PostgreSQL restores in 24 failed in `pg_combinebackup` on a soak, each for a
  base backup another entry's copy had just removed.
- **The retention report judged a backup's age on the wrong clock.** `finished_at` carries no
  zone and the cutoff was the node's wall clock: a node at +08 read a backup one minute old on a
  UTC host as eight hours old. Every listing now asks the machine that stamped the files what time
  it is there (`age_seconds`), and the cutoff is on that clock. `prune-backups` also lists a SQL
  Server entry, through the instance with the job's own login, and says by name that it does not
  delete a PostgreSQL backup - a directory in a chain, which it had planned and then failed on.
- **A script-driven SQL Server restore stopped at the staging marker.** The copy leaves an empty
  `.dbops-staging` file in the staging folder (new in this version), the restore lists that folder
  through the instance, and `RESTORE HEADERONLY` on an empty file answers 3254 - *the volume on
  device is empty* - which was not one of the "not a backup" numbers: *cannot read
  .../.dbops-staging*, before anything was restored. An empty file is not a backup.
- **On a Linux node the restore copy's space check measured nothing.** It walked the source share as
  a path, which a Linux node cannot do: it found no files, counted 0 bytes and said *fits* on every
  share-driven SQL Server restore the container worker ran. The check now asks the copy's own engine
  for its selection and sizes (`smb-list` on a Linux node), a source that cannot be read is
  *unmeasured* - held to `space_check.on_unknown` - instead of empty, and what a Linux node fetches
  must fit in its own temp folder before it starts. **Action:** see *Upgrading*, step 6, in the
  release note - entries that passed unmeasured are now held to their factor.
- **A restore onto another machine checks the room before it copies.** A script-driven entry's
  `space_check` was described as on by default and read by nothing: the copy between the two hosts
  took whatever the chain held. `copy-backup-dir` now takes the entry's `space_check` and refuses,
  before the first file moves, a copy whose files do not fit the target's free space times the
  factor - the tool checks, the restore script does not. **Action:** *Upgrading*, step 7.
- **`QUERY_STORE_QUERY_ISSUES` sees a small query on a worse plan, run often**, and stops repeating
  itself. New finding `QUERY_PLAN_REGRESSED_FREQUENT`: a plan with 20 or more recent executions that
  burned 300 s of CPU at 5 times the average of the cheapest other plan of the same query (WARNING;
  CRITICAL at 1,200 s and 10 times), against a seven-day baseline read only for queries already past
  the CPU threshold - so a bad plan that survives the night does not become its own baseline. Every
  finding is judged on the recent rows instead of the six-hour maximum: one heavy execution at 09:00
  was reported again every 15 minutes for six hours. Averages are weighted by execution count, the
  server's own UTC offset replaces a hard-coded time zone, and the query text - copied for every row
  and never shown - is no longer read.
- **The PostgreSQL store's `sslmode` was read and never used**: every store connection was plaintext
  whatever it said. It is passed to the driver now; `prefer`, the default, still connects without TLS,
  as before (B5.5).
- **A link can no longer sign anyone out of the console.** `/logout` acted on a GET with no token; it
  is a POST carrying the session's CSRF token now (B6.3).
- **Result files no longer pile up.** Query results, xlsx and config exports under `runtime/output`
  were never removed; the daemon now deletes them after `output_retention_days` (`config.json`,
  default 7; 0 keeps them) (review 0.25.0, F4.3).
- **A long report alert is a duplicate of itself.** The dedupe window matched `source_id` exactly, and
  a message queued in parts is stored as `<id>:part:<n>`, so it never matched; the parts match now
  (F7.2).
- **One address can no longer lock somebody else's console account.** Eight wrong passwords from
  anyone locked any account, the only admin's included, repeatably. An address is refused after
  `max_failed_logins_per_ip` failures (default 5, below the account's 8); both limits count failures
  inside `lockout_minutes`, so an expired lock no longer relocks on the next miss; a refusal is not
  itself counted, so retrying while refused does not keep an address refused; and a locked
  account costs the same password check as any failure (review 0.25.0, B3.3).
- **Logs rotate every night on a Windows master.** The daemon held `errors.log` and `jobs.log` open, and
  Windows refuses to rename an open file, so the nightly archive failed silently and the files grew
  without bound. Records are written open-append-close there, and a failed rename is retried on the
  next line (review 0.25.0, F2.2).
- **A log record is one line.** A newline in a message or an appended traceback made unprefixed lines
  that the log tail filed under the record before; the files write it as `\n` (F2.3).
- **A threshold override no longer turns a CRITICAL, ERROR or NO_DATA verdict into OK.** Thresholds
  grade the number of a row the metric left at OK, LOGGING or WARNING; to lower a verdict, use
  `severity_map` (F3.2).
- **A container restart months ago no longer warns on every pass.** `DOCKER_CONTAINER_STATS` warns while
  the current run is younger than `DOCKER_RESTART_WARN_MINUTES` (60), and a tab or newline in a docker
  field no longer makes the metric's output invalid JSON (F3.4).
- **A WinRM command with no deadline is no longer cut at 30 seconds.** "No timeout" became the
  connect timeout over WinRM only, so a patch step or a host operation that set none stopped half a
  minute in; the connect timeout now bounds one round trip (review 0.25.0, B5.3).
- **Secret and state files are replaced whole.** The deploy's secret merge, the docker-db registry, the
  store declaration, the daemon's state file and scaffolded files were truncated first and written in
  place - a failure mid-write lost the file - and a new plaintext secret source was created
  world-readable. All go through the atomic writer now; secret files are created `0600`, and any
  other new file with the mode a plain write gives it, so the configuration `init` creates stays
  readable by a daemon running as another user (F6.2, B9.2).
- **A `--remote-dir` or `--container` with a space in it no longer breaks a deploy half way**: every
  name reaches the worker's shell quoted (F6.3).
- **A restore target's cleanup deletes only what its own copy staged.** It recursed every `*.bak` /
  `*.trn` under the import root, so a root set one level too high had the target host's own backups
  deleted by age; `/data` passed the guard. Only `<root>/<mapped database>/` is cleaned now, and an
  entry mapping no database needs a root three levels below `/` (review 0.25.0, B4.2).
- **A `cleanup_retention` under one day is kept as given.** The prune planner reasoned in whole days, so
  7200 s became 0 and then the 14-day default, without a word; it takes the seconds now (B4.4).
- **A restore target that is the source under another name is refused.** The SMB-path guard compared
  strings, so the production server as a name in one field and as its IP or FQDN in another passed;
  hosts are compared by resolved address too, loopback excepted (B4.6).
- **A timed-out app command stops with everything it started.** The daemon killed the shell it
  launched and the app - on a Windows master behind `cmd.exe` - kept running with its `common.cli`
  children after the run was closed and its claim released. Each app now starts as the head of its own
  process tree, and a timeout, a refused claim and a daemon stop end the whole tree - only a tree
  whose head still carries the start time read at launch, so a reused PID is never walked (review
  0.25.0, B2.3, F1.1).
- **A stopping daemon stops its children before closing their rows**, a SIGTERM during start-up no
  longer fails, and a `running` row of a removed app command is closed at start-up (B2.5).
- **A `common.cli` answer behind a native tool's output line is read**, not lost (F1.2).
- **A long Telegram message cut by a rate limit resumes where it stopped** instead of showing the chat
  the delivered parts again, and a failed queue row keeps its `document_path` and buttons (review
  0.25.0, B1.2, B3.2).
- **An operator's `group-level` / `user-level` change is no longer overwritten** by the Telegram
  workflow writing the same file a moment later: both take the file's lock (F8.2).
- **A Telegram document with a long caption is delivered** - a caption over 1024 characters (a SQL
  task's workbook with its status block) was refused, retried and failed, and the file was lost. The
  caption is cut at a line inside the limit and the whole text follows as a message; a rate limit on
  that text resumes at the text and never sends the file again (review 0.25.0, B1.1).
- **The bot's background-task poller never kills a stranger's process, and a timeout stops the whole
  command.** It trusted a bare PID - reused once the task ended - and killed whatever held it at the
  timeout; it killed only the wrapper and left the command running. The exit-code file is read
  first, the process start time recorded at launch must match, and a timeout stops the tree (B1.6).
- **An interrupted bot command is never run again by itself.** A command whose pass was killed mid-run
  was re-run fifteen minutes later with nobody asking - destructive ones included. It is closed and
  its sender told to check and send it again (B3.1).
- **A staging cleanup no longer deletes the full a newer differential restores onto.** A SQL Server
  differential is a `.bak` too, and was taken for the chain's full: once the full passed
  `cleanup_retention`, every run deleted it. Only a full anchors a chain now (by folder, name and
  extension).
- **`prune --apply` never deletes a database's newest full**, nor anything after it, in either
  retention mode. Under `age`, a database whose backups had been failing for longer than the
  window lost every backup it had left.
- **One item that fails in an unexpected way no longer stops the rest of its pass**: a backup whose
  `common.cli` child crashed (its row was also left `RUNNING`), a SQL task whose SQL file is missing
  (now recorded and alerted as that task's failure), a metrics target with a config error (the pass
  failed and `target_health` was rebuilt for nobody), a report that raised. A store outage still
  stops the pass.
- **`rotate-password` stores each new password before it changes the next one**, and rolls the
  change back if storing fails; the refs after it are not started. It changed every password first
  and stored them afterwards, so one store error lost the new password of every ref after it.
- **The Telegram send pass has a budget again: half of the workflow's own timeout**, not the fixed
  180 s of 0.24.0: past it no chat starts another message and the rest stay queued, in order, for
  the next pass. The daemon now tells every app command the timeout it will be killed at, in
  `DB_OPS_APP_TIMEOUT_SECONDS`; a pass run by hand has no budget (review 0.25.0, A2).
- **A message Telegram accepted is never sent a second time because the store was busy.** Recording
  "sent" shared the send's retry loop, so a store write that failed (`database is locked`, likelier
  with ten send threads) sent the message again.
- **A message a killed pass left half-sent is delivered.** A row the daemon killed the pass in the
  middle of stayed "in flight" for good; a pass now puts such rows back in the queue after 15
  minutes (or twice the workflow's timeout), accepting that Telegram may already have had one.
- **One chat that fails a pass no longer costs the others** their counts or the pauses Telegram had
  just imposed on them.
- **The bot keeps hearing commands when a later step of its workflow fails.** The update offset was
  saved only when the whole workflow returned, so a failure after the updates were read, or the
  daemon's timeout, re-read the same 20 updates on every run and never the ones behind them. It is
  saved as soon as the updates are stored. `telegram_config.json`, `telegram_groups.json` and
  `telegram_users.json` are rewritten atomically.
- **One app command that cannot be started no longer stops the daemon.** A missing `working_dir` or a
  failed spawn ended the scheduler - and, under `restart: unless-stopped`, looped so that no command
  listed after the bad one ever ran. It is recorded as that command's `error` run and retried on its
  `retry_interval`. A child that outlives SIGKILL for five seconds no longer ends the daemon either.
- **A point-in-time restore of an entry with `copy_recent_hours` 0 copies every file up to the
  moment**; it built a zero-wide window and copied nothing.
- **A container recreated under a new host name frees the runs its predecessor left open at once.**
  They used to hold their task's target for the run's timeout plus an hour, because the new host
  name read as another machine whose processes cannot be checked. Rows written by 0.25.0 and earlier
  carry no identity, so the upgrade *to* 0.26.0 still waits for them (or use `close-run`).
- **A SQL task run past its timeout is over.** The timeout reached the driver as a per-call query
  timeout, which restarts on every batch and result set; the `run-sql` process had no deadline; and
  a `running` row whose process was alive was never closed - one run went 13 hours on a 2-hour
  timeout, and its target did not run again until the container was stopped. Now, when a task is
  next scanned (or run by hand), a run of it still `running` past its `timeout` is closed as an
  *error by timeout* and its process stopped first, so no second copy starts on top of it; a run
  nothing else looks at is still stopped by its own deadline at twice the timeout plus the connect
  timeout. **Action:** `timeout` now bounds the whole run of a target - *Upgrading*, step 10.
- **A SQL Server restore copies only the chain it applies** - the newest FULL at or before the moment,
  its newest DIFF and the LOGs after (for a point in time, up to the LOG that carries it) - instead of
  every backup written in `copy_recent_hours`. A weekly FULL made that eight days of DIFFs and LOGs:
  527.9 GiB copied for a 56.8 GiB chain, and the space check refused. The space check counts the chain.
  `copy_recent_hours` is the fallback for a database whose chain cannot be settled.
- **`copy_selection` on a restore entry** (and on the `backup_restore` block): `"chain"` (default)
  copies only the backups the restore applies; `"window"` copies every file of `copy_recent_hours`,
  as before. The space check counts the same list.
- **A restore's instance metadata replays onto a lab target.** The replay target was looked up
  among the monitored instances only, so an inactive lab with metrics off was never found and
  no login was replayed; it is now looked up in the whole inventory, and a container is matched on
  `container_name` too.
- **A SQL task whose statement runs out of time says so** - *a statement ran past this target's
  timeout* - instead of *could not reach ... the instance is down* (ODBC reports both under HYT00).
- **`create-db-docker --install-docker` installs Docker on a host that cannot reach get.docker.com**
  from its distro packages (`docker.io` + `docker-compose-v2`). A failed download used to pass as a
  finished install, and the command then called Docker installed-but-unusable on a host that had none.
- **The long-running and long-waiting request metrics name the client's address** - `client_ip=`
  in `QUERY_LONG_RUNNING` and `QUERY_LONG_WAITING_OR_ROLLBACK_REQUESTS` on SQL Server (both variants).
  0.25.0 added it to the metrics that already joined `sys.dm_exec_connections`, and these two had the
  join only in a commented-out draft.
- **An Oracle restore right after a level 0 no longer fails until the next archivelog backup.** The
  copy took the chain from the newest level 0, but the DUPLICATE recovers only through the newest
  archived-log backup - so a level 0 taken after that log was one it could not use, and every run
  failed `RMAN-06023 no backup or copy of datafile 1 found to restore` until the archivelog job ran
  again. RMAN is now asked which level 0 it needs to reach that log, and the chain starts there.
  **And an Oracle level 0 or 1 backup ends with its own archived logs** (the current log archived,
  every log not yet backed up, before the controlfile), so the backup a restore finds is usable at
  once and the restore reaches it - not the previous level 0, minutes older.
- **`build-showcase` leaves a page's markup alone.** It rewrote every word outside script and
  style, tags included: an estate with tables called `meta` and `Area` produced
  `<TerritoryHistory charset="utf-8">` and unstyled health cards - certified clean, and already in
  the published showcase. Tag and attribute names are never rewritten now, `class` / `id` / `style`
  only for an address or a hand-named term inside them, and a name the pages' own stylesheet selects
  is not mapped at all. **Nor is a table or login whose name is a plain word the pages themselves
  print** (`Item`, `Machine`, `Integration`): "78 item(s)" had read "78 BillingArchive(s)". Such a
  name is now shown as it is; a name built from several words, or one in `extra_terms`, is still
  replaced.
- **`instance-add` refused with a password and no passphrase, or a store that would not open, and
  said nothing was written - yet `users.json` already held the new login**, one with no secret
  behind it. The secret is now stored first and the passphrase checked before any write.
- **The SQL Server 2008 R2 sleeping-open-transaction metric names the client's address**
  (`client_ip=`), as the current variant has since 0.25.0.
- **`LOCK_BLOCKING_SESSIONS` on SQL Server 2008 R2 names the head blocker** - one row per session
  at the head of a chain, with its login, host, `client_ip=`, status, open transactions and last
  SQL, as the current variant has. It used to count blocked sessions per database: an alert that
  said where it hurt and not which session to deal with.

## [0.25.0] - 2026-09-30

### Added

- **`examples/an-estate-by-command-on-a-new-machine.md`** - a whole estate rebuilt on a new machine
  from `pip install dbabrain`, one command per item (secrets, bot, inventory, host logins, SQL tasks,
  backups, restores, schedule), then the checks and the clock. Written from a real move carried out
  by an AI agent, with what each step measured.

### Changed

- **SQL Server blocking and lock-holder metrics name the client's address.** `LOCK_BLOCKING_SESSIONS`
  (009), the sleeping-open-transaction metric (024) and the lock-holder metric (025, and its
  2008 R2 variant) add `client_ip=` - `sys.dm_exec_connections.client_net_address` - beside
  `host=`. `host=` is whatever name the client sends, and an application can send any name or
  none; the address is where SQL Server saw the connection come from. The showcase scrub
  learns `client_ip=` as an address, so a published page does not carry it.
- **The Telegram send pass takes the oldest 5 messages of each chat** (`send_per_chat` in
  `telegram_config.json`), every chat in turn, every second - not the oldest 50 of the whole queue.
  One chat's backlog no longer holds any other chat, the bot's replies to its commands included.
- **The Telegram send pass sends to 10 chats at once** (`send_threads` in `telegram_config.json`);
  each chat's own messages still go one after another, in order. One chat at a time, a pass through
  a backlog in six chats took ~40 s, and the bot - which reads its commands once per pass - answered
  a minute late.
- **The send pass has no 180 s budget any more.** It is bounded by the Telegram workflow's
  `time_window.timeout` in `app_commands.json`, like every other app.
- **A Telegram rate limit (HTTP 429) pauses that chat, not the pass.** The row stays queued, the
  pass carries on with the other chats, and the chat is left alone for the seconds Telegram asked
  (kept in `runtime/telegram_chat_pauses.json`). A pass no longer sleeps out another chat's limit.
- **One way to run anything on a host** (rules R44). `common.cli run-cmd`'s executor,
  `remote_exec`, now runs every command, script, stream and file transfer on a host; the backup
  scripts, `run-sqlcmd`, the restore staging copy and the file relay no longer carry SSH or
  PowerShell executors of their own.
- **`list-databases` on SQL Server says whether the login can open each database** (`has_access`,
  from `HAS_DBACCESS`). The instance export, the patch gate, the restore check and the PostgreSQL
  metrics now list databases through the same query, and a SQL task's "database does not open"
  diagnosis asks `list-databases` instead of a query of its own.
- **Every schedule shown is the one the scheduler reads.** The status page, the web console, the
  bot's SQL task listing, `ops-status` and the server report read a `time_window` through the
  scheduler's own parser: an older field name shows its value instead of nothing, and a window the
  scheduler refuses is shown as unset (the bot says it is invalid) instead of as a schedule. The
  bot's task listing now shows the `weekdays` a task is limited to. A registrar's refusal of a bad
  `time_window` value is worded by that parser.
- **`db_ops.config` is removed; import `db_ops.lib.config`.** It has been an alias of
  `db_ops.lib.config` since 0.24.0, and nothing in DBA Brain imports it any more (rules R41: the
  root package holds only its entry point). Code of yours that imports `db_ops.config` changes that
  one line.
- **`db-ops --help` lists apps and shared layers apart**, as the README does: `common` and `db` are
  shared layers, and `daemon` is marked as the `jobs` app. The docs name the scheduler "`jobs` (run
  as `db-ops daemon`)" and the README counts fifteen components everywhere.
- **A restore copies as far back as its entry's `copy_recent_hours` says.** `workflow` and
  `restore-workflow` passed `--copy-hours`, default 24, over every entry's setting, so the setting
  never took effect - a source with a weekly FULL copied a day of LOGs and had no chain to restore.
  The flag is now an override only.
- **The reference describes a restore entry's own copy settings.** `copy_recent_hours`,
  `copy_file_patterns` and `space_check` were read on a restore entry and described only on the
  `backup_restore` block, or nowhere; `check-objects` now reports a wrong value in them.
- **The reference describes every key every `common.cli` command answers** (rules R16). Sixteen
  were missing, among them `move-db-docker`'s `ok` and `copy-schema`'s `mode`; a script that reads
  an answer can now look up each key it gets.

### Fixed

- **Registering SQL from the Telegram bot works again.** The bot sends the task's name as
  `display_name`, the field `add-sql` documents, and `add-sql`'s JSON form refused it as an unknown
  field: every registration from the bot failed. Every spelling of a flag is a key now, so
  `display_name` and the older `sql_name` both name the task.
- **`list-schemas` answers.** Since 0.22.0 every successful run came back as a failure,
  `KeyError: 'database'`: its message still read the answer key 0.22.0 renamed to `database_name`.
  The Telegram spreadsheet upload's schema prompt uses it.
- **`add-sql` and `sql-target-add` register a task on a new install.** A task's chats defaulted to
  the `sql` level, which exists only where a Telegram group defines it, so on a fresh install
  both refused their own default. They default to `sql` where the group exists and to
  `logging` / `error` otherwise.
- **A script run on a host is a file, never the shell's stdin.** A command inside it that read
  stdin - `docker compose exec` does by default - swallowed the rest of the script, and the run
  ended with exit 0 and its tail never run. Scripts are now placed in the login's home, private,
  run with stdin closed and removed; a PowerShell script is a `.ps1` run with `-File` instead of
  `-EncodedCommand`, which ran out of command line past ~8 KB.
- **`run-sqlcmd` over WinRM reports sqlcmd's own exit code.** Through pypsrp a failed batch could
  read as a success: it reports only whether the error stream was written.
- **A Linux node cleans a Windows target's import share.** In 0.24.0 it held every aged file back
  as `still_needed` and deleted nothing (released as a known limitation). The chain is now read from
  the share's own listing.
- **The first restore onto a new Linux target is no longer refused by its own space check.** `df`
  ran on the staging folder, which the copy only creates after the check, and answered "no such
  file"; the check now measures the nearest folder above it that exists, as it already did locally.
- **A restore whose source has no backup folder yet says so.** It was told the SSH user could not
  read `/opt/db_ops/backup/<lab>` - a folder no backup had created. A missing folder, one removed
  while it was being listed, and one the SSH user cannot read are now three different messages.
- **A report file sent while its chat is rate-limited is no longer lost.** `sendDocument`'s 429 was
  a plain error: three immediate retries, then the row failed. It is a pause now, as a message's is.

## [0.24.0] - 2026-09-26

### Added

- **An SMB restore can read the certificate dbabrain's own backups were encrypted with** -
  `source.backup_certificate` (`name`, `password_ref`, `source_dir`): the `.cer` / `.pvk` pair the
  SQL Server backup job exports beside the backups, read from the share, or over the source host's
  own login from `source_dir` when the share refuses it. Until now an SMB entry took a certificate
  only from a Vault URL, so a share of dbabrain's own encrypted backups could not be restored onto an
  instance that did not already hold it.
- **`target.sql_container`, and `run-sqlcmd`'s `container`** - every `sqlcmd` of the restore runs
  inside the target's SQL Server container (`docker exec`), for a host with no `sqlcmd` of its own.
- **`examples/docker-node/`: a node in Docker, installed and upgraded** - the published image under
  `docker compose`, from `init` to a running node, then upgraded to the next release (back up, keep
  the old image, `upgrade-config` in the new image while stopped) and rolled back. The compose file
  pins the container's `hostname`: left to Docker it is the container id, so every upgrade was a new
  node to the store, and the runs the old container left open waited out their timeouts.

### Changed

- **`db-ops init`, `guide`, `encrypt-secret`, `export-data` and `import-data` take one JSON object,
  like every `common.cli` command.** Typed bare they work as before (`db-ops init` still prints what
  it created). An option is now a key - **breaking** for scripts that pass flags:
  - `init --force` -> `db-ops init '{"force": true}'`; `--app-name X` -> `"app_name"`
  - `guide --write` -> `db-ops guide '{"write": true}'`
  - `export-data FILE --root D --no-secrets --no-assets --force` -> `{"bundle": "FILE", "root": "D",
    "include_secrets": false, "include_assets": false, "force": true}`
  - `import-data FILE --root D --plan --force` -> `{"bundle": "FILE", "root": "D", "plan_only": true,
    "force": true}`
  - `encrypt-secret --source S --dest D` -> `{"source": "S", "dest": "D"}`; the passphrase stays
    `DB_OPS_SECRET_KEY` or `--key-base64` after the JSON, never in the request.
  An old flag is refused with the key it became. Add `"format": "txt"` for the text the flags printed.
- **`db-ops check-credentials` takes a JSON object, like every `common.cli` command.** Bare it works
  as before and checks this node. The folder it took positionally is now a key - **breaking** for a
  script that passes one: `check-credentials data` -> `check-credentials '{"data_dir": "data"}'`
  (the old form is refused with the request it became). A Telegram `sql_execute` command's login is
  now resolved against the folder being checked, not always this node's own.
- **`common.cli` reads no configuration: 20 commands take the login, the policy and the price in
  their request** - **breaking** for a script that sent only a `server_id`. `shrink-log`,
  `kill-spid`, `start-job`, `disable-job`, `list-databases`, `list-schemas`, `list-jobs`,
  `db-status`, `create-table-from-xlsx`, `trace-session` and `copy-schema` (per side) need
  `"connection"` - the SQL login, complete: `db_type`, `host`, `port`, `username`, `password`.
  `host-facts`, `host-service` and `host-restart` need `"access"` (the host's `cmd_access` with its
  password or key file) and take `"policy"` (the maintenance policy). The three SQL Server patch
  commands need both. `sqlserver-export-instance` / `-replay-instance` need `"policy"` (the instance
  policy's content), and a replay takes its bundle's `"secrets"`. Every command behind the
  confirmation gate, and `authorize`, is priced by the request's `"rules"`, else by the ladder the
  package ships - never by this node's `data/emergency_operations.json`. A request missing the field
  is refused with its name. `credential_name`, `user_ref` and `data_dir` are no longer read by
  these commands. The bot, `sql_tasks` and `backup_restore` send complete requests on stdin; a
  person at a shell writes the request to a file and passes `@file`, or pipes it with `-`.
- **`run-sql`, `run-cmd`, `probe-host` and the file transfers read no configuration either** -
  **breaking** for a script that sent only a `server_id` (or an ip). `run-sql` needs
  `"connection"`, and an Oracle 8i bridge's signing secret comes in `"secrets"`; `run-cmd`,
  `fetch-file`, `send-file` and `pack-files` need `"access"`, and `relay-file` one per side;
  `probe-host` needs `"host"`. `target` is only the label the answer carries. `run-sql` no longer
  reads `credential_name`, `user_ref` or `data_dir`, and its `--key` changes nothing (still accepted).
- **One command per job - four commands that repeated another's are gone** - **breaking** for a
  script that calls them; `upgrade-config` (step `moved-commands`) rewrites a configured command
  line that names the two that moved:
  - `control inventory-summary` -> `common.cli inventory-summary`; `control inventory-workflow` ->
    the worker's `reports.cli inventory-workflow` (from the master: `control worker-run -- ...`).
  - `common.cli timezone` -> `db.cli timezone`, which now answers without opening the store unless
    asked to `--record` / `--list`, answers with no readable `config.json`, takes `--format txt`,
    and still takes the JSON request the common command did.
  - `db.cli self-status` -> `common.cli self-status`, which takes each app command's last run in
    its request (`last_runs`); `/spbot_self_status` fills it from the node's store as before.
  - `backup_restore.cli verify-restore` -> `common.cli verify-restore` (the restore workflow's last
    phase already asked that one).
  - **A SQL Server RESTORE is written in one place.** The nightly SMB restore (`restore-latest`, and
    `restore-workflow` for an SMB entry) asks `common.cli restore-full` / `restore-diff` /
    `restore-log` for each step instead of writing its own statements; the text is unchanged except
    that a quote in a database name or path is now escaped correctly. The steps gain `move_files`
    (the data and log paths, logical names read on the server) and `sqlcmd` (run where the SQL
    Server is, one file per call). A point-in-time `STOPAT` is written `YYYY-MM-DDTHH:MM:SS` for every
    caller - the form SQL Server reads the same under any login language. Gone: `common.cli
    restore-database` (a third chain restore nothing called), `backup_restore`'s hidden
    `restore-full` / `restore-diff` / `restore-log`, and `restore-by-id` for an SMB entry - use
    `restore-workflow --restore-id <id>` (latest, or `--point-in-time`).
- **A host login in a `common.cli` request is used as stated.** A `key_file` given as a bare file
  name is refused - state its full path - and a `password_ref` must be among the request's
  `"secrets"` or in the environment: nothing under `common.cli` looks a key up in `data/ssh_keys/`
  or opens the secret store for a host any more. The apps (the bot, `sre`, `metrics`, backup and
  restore) resolve both from their own `data/` before they call, as before.
- **The SQL Server restore reaches its shares through `common.cli`: four new commands, `smb-list`,
  `smb-get`, `smb-delete` and `smb-credential`** (stdin only - each carries the share's password).
  `smbclient` on Linux, the UNC path after `cmdkey` on Windows, one answer shape. The restore no
  longer starts `smbclient`, `cmdkey`, a local PowerShell or `sqlcmd` itself: a Windows target's
  certificate import runs through `run-cmd` over WinRM, a local one and CHECKDB through
  `run-sqlcmd`. Two behaviours change: a **dry-run cleanup on a Windows target now deletes
  nothing** (it deleted before), and `verify-restore` works on a Linux target (it could not start
  there). The `smbclient` login file is deleted after each call instead of left in the temp folder.
- **The root command no longer has a logging/store smoke test** (`db-ops --message`, `--recent`,
  `--export-sqlite-schema`). The schema export is `db-ops db export-sqlite-schema`.
- **Notification routing is read in-process** - no process per level is started to learn a chat.
  `telegram.cli route` / `groups` still answer for a person at a shell. `telegram.cli
  queue-metrics-reports`, an unused alias of `reports.cli queue-metrics-reports`, is removed.
- For code that imports db_ops: `db_ops.config`, `db_ops.__version__` and `db_ops.lib.common_cli`'s
  `run` / `run_allowing_failure` keep working under new homes - `db_ops.lib.config`,
  `db_ops.lib.version`, `db_ops.transport.common_cli` (a new layer, docs/15_transport.md).
  `db_ops.levels` is `db_ops.lib.levels`; `db_ops.common.data_sources` is `db_ops.lib.data_sources`.
  `db_ops.metrics.targets` is `db_ops.lib.data_sources.collection_targets` (the same module object)
  and `MetricTarget` is `db_ops.lib.metric_target.MetricTarget`, still importable from
  `db_ops.metrics.models`.
- **`sre` reaches the lab through `common.cli run-cmd`, and needs the `ssh` extra.** Its ssh and
  ansible calls - `ssh`, `run-bastion-*`, `check-*` - no longer start an `ssh` of their own; the
  request goes to `run-cmd` on stdin, so the passwords a check carries are off this machine's process
  list. Install `'<package>[ssh]'` (paramiko) where `sre` runs. The key is still
  `sre.credentials.ssh_identity_file`, the connect timeout still 10 seconds, and a step that never
  reached the bastion still exits 255. `--dry-run` prints the `run-cmd` request instead of an `ssh`
  line. The SQL Server AG orchestrator copies its archive with `push-file` (sha256 checked on both
  ends) instead of `scp`.
- **Metric collection runs its SQL and scripts through `common.cli metric-batch`, one process per
  target.** It ran them in-process until now. A target's due metrics go out together; a metric with
  a time window (CHECKDB, an index scan, a restore validation) runs in a batch of its own, so it
  never holds the quick metrics' rows back from the store. What a metric stores is unchanged -
  status, message, error type, raw streams - and each row is still stamped with when its own metric
  ran. A batch that stops answering altogether now fails its items with the reason after a bound,
  instead of holding that server's worker for the rest of the pass. For code that imports db_ops:
  `metrics.executor.execute_metric_sql` and `collector.execute_local/_ssh/_winrm` keep working (a
  batch of one); `collector._shell_prelude`, `_script_with_env` and `_remote_failure_phase` are
  gone (`common.remote_exec.shell_prelude`, `common.metric_batch`); `load_database_inventory` is
  `db_ops.lib.inventory_file` (still importable from `common.sql_execution`).
- **`job_runs_history` and `metric_results_archive` have primary keys** - the id each row kept
  (`log_id`, `result_id`). A new store has them at once. **An existing store needs one command, run
  when it can take it:** `python -m db_ops.db.cli archive-keys` reports rows, missing ids and
  duplicate ids; `--apply` adds each key the report found clean. No app does it on its own - on a
  long-running store the archive is millions of rows, and the key reads all of them.
- **The shipped app-command catalogue now carries the values this estate runs**, apart from
  `node_role`, which stays `all` so a single-machine install works as copied:
  - `APP-BACKUP-RESTORE`: `retry_interval` 30 -> 60 and `timeout` 7200 -> 18000 s;
  - `APP-SQL_TASKS`: `timeout` 1800 -> 18000 s;
  - `APP-REPORTS-CREATE`: `timeout` 2400 -> 1800 s.
  The `data/app_commands.example.json` that ships is the catalogue itself now (it still said 300 s
  and an older control command). A node made before this keeps its own values.
- **`APP-BACKUP-RESTORE` runs every second by default, as `APP-SQL_TASKS` does** - it was 30 s. One
  run works through its due jobs one at a time and the next run takes what is left, so the interval
  decided how many jobs due together could run at once: at 30 s, three restores due at the same
  moment reached two at once. A node made before this keeps its own value;
  `app-command-set '{"app_code": "APP-BACKUP-RESTORE", "time_window": {"repeat_interval": 1}}'`
  moves it.
- **`force-hourly-report` (and `/spbot_report_hourly_metrics`) reports the stored results; it
  collects nothing.** It used to run `metrics.cli collect --force` for the target first. The report
  is now at most one collection cycle old and takes seconds. The bot command's `full` word is gone
  with it; `--include-windowed` is refused with the command that replaces it - `metrics.cli collect
  --target-id <id> --force --include-windowed`, then the report. The workflow's JSON says `stored`
  where it said `collect`.
- **`control worker-create-db-docker` builds on the worker's host through `common`, and registers on
  this node.** It used to run `sre.cli create-db-docker` inside the worker container, with the
  secret-store passphrase on that command line. The record (`created_by:
  db_ops.control.worker-create-db-docker`) and a `--password-text` are written here and reach the
  worker with the next deploy; `--container` and `--pull-config` do nothing any more. The SSH user
  must be able to run `docker` on the host - `--install-docker` arranges it. New:
  `--overwrite-secret`. For code that imports db_ops: `db_ops.sre.docker_db` is
  `db_ops.lib.docker_db_registry`.
- `run-cmd` with an inline `access` block that is a key login no longer reads `users.json` - it
  never used what it read, and a missing or broken file stopped a complete request.

### Fixed

- **Importing a backup certificate never drops one any more, and finds it by thumbprint.**
  `restore-key` and the SQL Server script restore dropped any certificate of the requested name and
  created their own - on a target dbabrain also backs up, that was its own `db_ops_backup_cert` -
  and the SMB restore skipped the import when the name existed, so the source's never arrived. All
  three send one batch now: a certificate already there is left alone, and a name that belongs to
  another certificate becomes `<name>_<first 8 hex digits of the thumbprint>`. `restore-key` answers
  `imported: false` when it was already there, and can run through `sqlcmd` like `restore-full`.
- **The Windows backup job leaves the exported certificate pair as readable as the backups** -
  the engine writes it for its service account alone, and a restore reading the share was refused.
- **An SMB restore on a Windows node copies only the mapped databases**, as a Linux node always
  did; it copied every recent file on the whole share.
- **"copy-backup selected no files" names the newest matching file and how old it is**, so a share
  nothing writes to any more reads as that and not as a copy window set too narrow.
- **A restore checks its whole backup chain in one SSH session**, not one per file, and a session
  that never opened (refused, reset, timed out) is tried again twice before the step fails.
- **A full disk under the runtime store no longer ends the daemon.** A write that failed with
  `53100` (and the store out of memory, `53000`/`53200`) is waited out like a restart, and the
  budget for one outage is 6 hours instead of 10 minutes: the full disk that ended a soak took a
  person an hour to clear, and the daemon that had given up was all that stayed down. A store that
  answers a definite error - a wrong password, a missing database - still ends it at once.
- **A dead SQL-task run is reported once.** Ten scans run at once, and each closed the same
  abandoned `running` row and sent its alert; the close is a claim now, and only the scan whose
  close lands reports it.
- **A restore's Telegram message carries its result, not its work.** A 13-database
  `restore-latest` put its whole output in its END message - 181,174 characters in 49 parts - and
  the Telegram workflow timed out sending it. The message now summarises each source's verdict and
  per-database statuses (at most about three parts); the whole output stays on the run's
  `job_runs` row.
- **A Telegram pass stops starting messages after 180 s** and leaves the rest queued for the next
  pass, instead of being killed at the daemon's 300 s timeout with everything behind it waiting.
- **`run-sql` answered a traceback instead of JSON when its target dropped mid-statement** (seen on
  a PostgreSQL SQL task in 0.23.0). Closing the dead connection raised and hid the reason; the run
  now fails with the statement's own error, and nothing `run-sql` meets reaches its caller as a
  traceback.
- **`/spbot_self_status` said "last run unknown" on a node upgraded from before 0.23.0.** Its
  command line ran `common.cli self-status`, which never reads the store. The bot now states each
  app command's last run in the request, so that line works as it stands; one that 0.23.0 pointed at
  `db.cli self-status` is pointed back by `upgrade-config`'s new step, `moved-commands`: a command
  line naming a command that moved to another CLI (`self-status`, `timezone`, and `ops-status`,
  `queue-telegram-message`, `restore-drill-status` from 2026-08-15) is pointed at it, the file's
  layout kept. Run `upgrade-config` after upgrading, as always.
- **No app imports `common` any more** (rules R03, absolute since this version). `control`: the
  export's identifier scan runs `common.cli check-identifiers`, and the deploy's config-drift
  question runs the new `common.cli ask`; a scan that refuses (nothing to search for, nothing to
  read) now answers `data.refused: true`, so the export still says SKIPPED for it and stops for any
  other failure. **`control`'s SSH session to the worker and `backup_restore`'s to a Linux restore
  target** are a `lib.remote_host.RemoteHost`: every command is `common.cli run-cmd`, every file
  `push-file` / `pull-file`, each its own session (about half a second); many files travel as one
  tar. What you see: a deploy's remote output now appears when each command ends rather than as it
  streams, and `worker-run --sudo` is `run-cmd`'s sudo (the line under `sudo -S`, the SSH password
  on stdin). A certificate's private key is written on the target from memory - it never touches
  the local disk. The Windows preflight's SMB share is a `run-cmd` over WinRM.
- **Two `common.cli` answers carried a key the reference did not describe**:
  `check-references` answers `data_dir` (the root it checked) and `list-backup-files` answers
  `unreadable` (files named like backups the engine could not read). `shared_config_objects.json`
  now describes both.
- **`sre ... --dry-run` printed the MySQL admin password.** The hop to a node quotes the command a
  second time, and the redaction's `--password=` pattern did not match the doubled quoting. A dry run
  now masks every password it carries as `***` where it is built - the MySQL admin password, the
  guest password a bastion script receives, and the base64 PowerShell payload of resolved
  credentials.
- **An Oracle SQL task with `parameters` runs on a direct connection, and a PostgreSQL task can
  have parameters.** Parameters were T-SQL `DECLARE @name` lines in front of the script: on a
  direct Oracle connection they reached Oracle as they were and the task failed at its first run,
  and a PostgreSQL task could declare none. On both engines the script now says `:name` and the
  value is **bound by name** - a quote in it is data, never SQL. On Oracle `&name` is still a
  SQL*Plus substitution, as on an 8i bridge target, so one command means the same on both. SQL
  Server is unchanged.
  - **What to do:** say each parameter in the script as `:name` (or `&name` on Oracle). On
    PostgreSQL the value arrives as text and the server types it from where it stands; where
    nothing says (`:d IS NULL`), write a cast - `CAST(:d AS date)`.
  - `sql-command-add` refuses an Oracle or PostgreSQL parameter no script of the task says: it
    would take a value and bind it to nothing.
  - `run-sql` takes `named_params` (`{"name": value}`) on Oracle and PostgreSQL, bound where the
    SQL says `:name` in the driver's own placeholder. A name no statement says is refused before
    connecting.

## [0.23.0] - 2026-09-26

0.22.0 was built and soaked, then abandoned on 2026-09-24 before its day was out (the operator:
skip 0.22, fix and run again). Its content ships in the next release, with what follows it.

### Added

- **A SQL task can run on PostgreSQL.** `sql-command-add` and `add-sql` accepted only
  `sqlserver` and `oracle`. `postgresql` is now in `SQL_TASK_DB_TYPES` and in the reference.
  `run-sql` runs a PostgreSQL script one statement at a time
  (`lib.sql_text.split_postgresql_statements`): pg8000 returns one result set per execute, so a
  script of two SELECTs and an INSERT came back as one merged set with `affected_rows` 0. A `;`
  inside a string, a quoted name, a comment or a `$$` body does not split. A PostgreSQL task with
  `parameters` is refused at registration, because they are T-SQL `DECLARE` lines.
- **`examples/lab-sql-tasks.md`**: scheduled SQL tasks on SQL Server, PostgreSQL and Oracle
  labs - a 10-, a 5- and a 1-minute task on each, overlapping - with how each engine splits a
  script and what `max_parallel` does to nine long tasks, measured.
- **`examples/lab-create-backup-restore.md`**: a lab database built with `dbabrain sre
  create-db-docker`, registered, backed up, restored onto a second machine, then restored to a
  moment, for SQL Server, PostgreSQL and Oracle (Oracle XE too). It covers what MySQL can and
  cannot do, and was written from the 0.23.0 lab drill.
- **`checkdb` on a restore entry** (default `true`): `false` skips the `DBCC CHECKDB` after each
  restored database, and the run says it did.
- **`upgrade-config`: one command after `pip install --upgrade`.** It moves your `data/*.json`
  to the shapes this version writes: it refreshes the shipped reference files, renames fields,
  and moves a restore's machine ids. By default it only shows the plan. `{"dry_run": false}`
  applies it and copies every changed file to `runtime/config_upgrade/<UTC stamp>/` first. A
  second run changes nothing. `init` and `import-data` say when there is something to move.
- **`AGENTS.md` is the operating guide for an AI agent.** `init` writes it into the tool root:
  300-400 lines covering the rules, the secret key and the clock, adding a database with
  `instance-add`, every config file and the command that writes it, `describe-object` /
  `check-objects` / `check-references`, schedules, the daemon, the status questions, and the
  commands that change a database or a host. **Every `init` replaces it with the installed
  version's guide**, so it always matches the build; a copy somebody edited is saved to
  `runtime/agents_guide/` first. `dbabrain guide --write` puts it in the current directory before a
  root exists.
- **`/spbot_self_status` lists what the node schedules**: one line per app command with its
  `run_mode`, interval, hours, weekdays and last run. `python -m db_ops.db.cli self-status` is the
  front door with the last-run column; `common.cli self-status` still answers without a store.
- **Fifteen more records are described field by field** in `shared_config_objects.json`:
  `sql_command`, `sql_target`, `db_instance`, `telegram_support_command`, `telegram_cli_execute`,
  `metric_definition`, `metric_variant`, the logins in `users.json` (database and OS, group and
  credential), `telegram_group`, `telegram_user`, `report_entry`, `webhost_app`, and every other
  config file in `data/` - policies, store, Telegram settings, SLA, docker connections, the SRE
  lab. `check-objects` now reports a misspelled key on a whole record instead of ignoring it.
- **The shared-object reference describes itself.** Four entries - `reference_entry`,
  `reference_field`, `reference_site`, `reference_constraint` - so `check-objects` holds
  `shared_config_objects.json` to the same rules as every other file, and reports a key it does not
  name. Their first run found two `legacy_fields` written as a list and twelve empty `rule`s, fixed.

### Changed

- **A restore's copy and staging cleanup are `common.cli` commands**: `backup-chain` (which files
  the restore needs), `copy-backup-dir` (host to host, one tar stream, mirroring the source) and
  `prune-staged-backups`. All three are stdin only. They ran inside the backup_restore app, over
  SSH sessions it opened itself, so a restore was one long call with two steps nobody could run or
  watch alone. The app now resolves the logins and calls each step in turn. The code moved from
  `db_ops.backup_restore.transfer` to `db_ops.common.backup_copy`.
- **`create-db-docker` and `move-db-docker` run in `common.cli`** (JSON on stdin, JSON out), like
  backup and restore. `sre.cli`'s commands, flags and `/spbot_create_db_docker` are unchanged: `sre`
  stores and resolves the database password and the SSH logins, calls `common.cli`, and writes the
  connection record; `common` reads no configuration. Progress streams to stderr as it happens.
  The code moved: the spec and engine facts to `db_ops.lib.docker_db_spec` (was
  `db_ops.sre.docker_db.models`), the provisioner, mover and templates to
  `db_ops.common.docker_db` (was `db_ops.sre.docker_db`).
- **The SMB SQL Server restore runs its statements through `common.cli run-sqlcmd`** - every
  RESTORE, recovery, CHECKDB and resume probe, with the values resolved by the app and the same
  `Invoke-Command` (Windows) or SSH `sqlcmd` (Linux) command as before. The Linux path now logs
  its progress events, as the Windows one always did.
- **`backup-database` refuses `server_metadata`.** It resolved its instance out of the inventory -
  the one configuration read behind the command. Export with `sqlserver-export-instance` after the
  backup, which is what the backup_restore app already does for an entry with the block.
- **`db_ops.common.restore.sqlserver.timeparse` is `db_ops.lib.restore.moment`**, with
  `server_clock_text`: every engine's restore reads a moment through it.
- **`common.cli` is held to the operator's rule by tests**: backup, restore and the lab-docker
  commands read no configuration (named, without exception), `common` imports only `lib`, launches
  no CLI by any spelling, and the resolver tier that still reads config may only shrink.
- **`sql-command-add` and `sql-target-add` refuse a key they do not know** instead of dropping it,
  check the record against the reference before writing, and now write `progress_per_file`, a
  target's `sql_access` and a `notify` block given as a block.
- **One name per concept.** The standard names are `active`, `environment`, `sort_order`,
  `database_name` and `major_version` on an instance, `sort_order` on app and Telegram commands,
  `database_mappings` on a restore entry, and `display_name` on a SQL task (was `sql_name`; also
  the `/spbot_add_sql` parameter and `add-sql --display-name`). Every reader accepts both
  spellings, every writer
  writes the standard one, and the shipped examples use it.
  **To move your own files:** `python -m db_ops.common.cli upgrade-config '{}'` shows the
  plan; `'{"dry_run": false}'` writes it. A record whose two spellings disagree is reported and its
  file left untouched. Do this only once every node that reads these files runs this version: an
  older one does not know `active` and reads an instance switched off as switched on.
- **A restore entry names its machines as `server_id` and `target_server_id`**, on the entry,
  like the script-driven entries already did. `source.id` / `target.id` are still read;
  `restore-add` moves them. `check-references` now fails a restore that names a machine the
  inventory does not have.
- **A Telegram chat or person is switched on by `active: true`**, like every other record,
  instead of `status: "active"`. Both are read; `upgrade-config` moves your files. A credential's
  `notes` is `note`, and a console block's `ord` is `sort_order`.
- **A secret ref is `password_ref` everywhere.** A restore's `source` / `target` blocks say
  `password_ref` / `sql_password_ref`, a docker connection `password_ref`, and `create-db-docker`
  takes `--password-ref`. `password_env` now means only what it says - an environment
  variable's name. The old spellings are still read and still accepted as flags.
- **A docker connection says `db_type` and `database_name`** (was `engine`, `database`); the
  store and the backup and restore-drill policy overrides say `database_name`; an SLA policy's
  title is `display_name` (was `name`).
- **Every request and answer of `common.cli` is described** in `shared_config_objects.json` (kinds
  `input` and `output`, 149 entries in all); `describe-object` answers for them like for config.
- **Requests use the configuration's names too**, and the old ones still work: one database is
  `database_name` (was `database`), a list of names `database_names` (was `databases`), the SQL
  `sql_text` (was `sql`), `destination` (was `dest`), `job_name` (was `job`), `file_path` /
  `file_base64` (were `xlsx_path` / `xlsx_base64`), `refs` (was `password_refs`); a store
  block's `database_name` (was `database`) and `db use-store --database-name`. The tool's own
  callers - the Telegram commands, the restore steps - send the new names.
- **`common.cli` answers use the same names as the configuration.** Renamed outright, with every
  in-tree consumer: a byte count is `size_bytes` (was `size` in list-backup-files, delete-file(s),
  pack-backup, pull-file, push-file, and `bytes` in fetch/send/pack/relay-file), a duration is
  `duration_ms` (was `elapsed_seconds`), one database is `database_name` (was `database` in
  run-sql, list-databases/-schemas/-jobs, create-table-from-xlsx, trace-session, list-backup-files,
  verify-restore and restore-drill-status), a restore step names its engine `db_type` (was
  `engine`), run-sql's profile is `target_profile` (was `engine`), and app-command-set lists what
  it changed under `changes` (was `changed`, which elsewhere is a yes/no). Also: delete-file(s)
  report `freed_bytes` (was `bytes_freed`), pack-backup `file_count` (was `packed`), run-cmd
  `duration_ms` (was `duration_seconds`), copy-schema's plan and lift-example `destination` (was
  `dest`), a restore-database plan `database_names` (was `databases`). **A script parsing these
  answers must follow.**
- **The inventory is a report, not an app.** `APP-REPORTS-INVENTORY-WORKFLOW` is gone; the inventory
  is the report `rp_inventory_health` in `reports_config.json`, built by the reports app's pass
  like the metrics and backup reports. `upgrade-config` moves an existing node's app command into
  it - keeping its schedule and switch - raises `APP-REPORTS-CREATE`'s timeout by the inventory's,
  and removes the app command, so the inventory is never built twice. `reports.cli
  inventory-workflow` still runs it by hand.
- **`instance-add` takes the database as `database_name`.** `db_name` and `database` are still
  accepted and written as `database_name`.
- **A restore entry's list of `{source_database, target_database}` is `database_mappings`.**
  `databases` is still read; `restore-add` accepts either and writes `database_mappings`.

### Fixed

- **A PostgreSQL, Oracle or container SQL Server restore reported its copy and nothing else.** In
  Telegram it read *started*, *copy started*, *copy finished*, *finished status=done*. It now
  announces every step: `COPY_*`, `METADATA_*`, `RESTORE_START` (what goes in, to which point),
  `RESTORE_DONE`, `VERIFY_START` / `VERIFY_DONE` (databases checked, unusable), `DELETE_START` /
  `DELETE_DONE`. END carries `restored=`, `verified=` and every `warning=`; a *done with a
  warning* used to drop the warning's text.
- **The same restores never replayed instance metadata**, and cleaned their staging inside the
  copy. The move onto `restore_by_id` left the logins, roles and Agent jobs behind, so a
  container SQL Server entry with `server_metadata` on came back without them. The staging
  cleanup ran before the restore, even for a drill that then failed. Metadata is replayed before
  the databases and after them, and the cleanup runs after a verify that passed, as on the SQL
  Server engine path.
- **`check-identifiers` never searched for a Telegram id or username.** It passed the data folder
  where the Telegram loaders take a file path, the read failed, and the failure was skipped as an
  optional file. A person's or chat's id also counts as a hit now, not an ordinary word to review.
- **`check-secret-literals` searches for the passphrase itself**, as typed and as base64, and both
  checks read `tests/`, `CHANGELOG.md` and `.github/` by default: they ship, and were not read.
- **`check-identifiers` reported Oracle Free's SID as an estate name.** An Oracle Free lab's
  record says `"sid": "FREE"`, and the scan matched every `FREE_SPACE` in the tree. It is a vendor
  constant now, like `FREEPDB1`.
- **A PostgreSQL statement longer than the connect timeout failed with `timed out`.** pg8000
  keeps its `timeout` on the socket for the connection's whole life. `db_connect` passed the
  connect timeout there, so `run-sql`, a SQL task or a metric query running past it (30 s for a
  task) died, reported as *could not reach* a reachable server. The connect keeps its deadline;
  after it the socket waits the statement timeout plus 60 s (`PG_SOCKET_GRACE_SECONDS`).
- **An Oracle SQL task with a PL/SQL block failed every run.** `run-sql` stripped the trailing `;`
  from every Oracle batch, because the SQL parser refuses it (ORA-00911). The PL/SQL parser requires
  the one after `END`, so `BEGIN DBMS_SESSION.SLEEP(60); END;` raised PLS-00103. A block (a
  `BEGIN` / `DECLARE`, or the `CREATE` of a stored unit) now keeps it
  (`lib.sql_text.oracle_statement`), and a SQL*Plus `/` line after it is not sent.
- **A scheduled backup, restore or SQL task could run twice.** `APP-BACKUP-RESTORE` and
  `APP-SQL_TASKS` are async: while one run works through its list, the next takes what it has not
  reached yet. The claim stops the two from overlapping, but it held only while a job was RUNNING.
  So a job the second run had already *finished* was run again when the first run got to it: a
  second full backup, a second restore, the same SQL twice on the same target. Before each claim, a
  scheduled run now checks whether another run started the job since it read its list
  (`store.job_run_started_since`, `store.sql_run_started_since`, one indexed probe each). `--force`
  still runs.
- **Every message of a point-in-time PostgreSQL, Oracle or container SQL Server restore said
  `restore_mode=LATEST`.** The moment appeared only inside RESTORE_START's text. Those messages now
  carry `restore_mode=POINT_IN_TIME`, `point_in_time=` and `point_in_time_utc=`, as the SQL Server
  SMB path's have.
- **A PostgreSQL restore could leave out the incremental of its own chain**, and a point in time
  chose its full by the wrong clock. The planner took the incrementals that finished after the
  full, and on a staging copy both are dated by the copy: staged in the same second, they tied,
  and the restore used the full alone. The moment was compared with the host's +07 clock, so an
  older full than necessary was chosen; on a host behind UTC it would have chosen one finishing
  after the moment. The chain is now read by name (`pg_combinebackup`'s rule) and dated by
  `backup_manifest`. The listing adds `finished_at_utc`, which a point in time is compared with.
- **A point-in-time restore to a moment before the newest full could not be staged.** The copy
  took only the newest chain: PostgreSQL's newest full and its incrementals, or RMAN's preview of
  the newest level 0. A moment before that full needs an older chain. With a moment, the whole
  directory is copied.
- **A refused unknown id was named `backup_id=<unknown>`** in its own refusal. It now carries the
  id that was typed.
- **`restore-add` wrote a script-driven restore that the loader then refused.** Only the SQL
  Server loader checked the entry, and it steps over a PostgreSQL, Oracle or container restore.
  One routed to a notify level no Telegram group defines was written, and from then on
  `list-restores` and every `restore-workflow` failed on it, for every entry on the node. The
  entry is now also loaded by the script-restore loader the scheduler runs.
- **A point-in-time restore did not reach its moment on any engine** (`/spbot_restore <id>
  "<moment>"`, drilled on the labs with marker rows either side of the moment):
  - SQL Server refused the statement - *Invalid value specified for STOPAT parameter* (Msg 3217) -
    because the moment went in as typed, offset and all; and the log chain stopped at the last log
    finished *before* the moment, leaving out the one that holds it.
  - PostgreSQL restored the right data and then paused at the target (the server's default), so the
    restore waited its 30 minutes and called it a failure.
  - Oracle's `TO_DATE` refused the offset, and `SET UNTIL TIME` outside a `RUN` block is refused
    (RMAN-03031).
  - Every backup listing compared stamps cut to 19 characters, the offset with them: a moment typed
    in +08:00 chose backups eight hours off, and PostgreSQL's finish times (`stat`, in the host's
    clock) were off by the host's offset.

  The moment is turned into the server's clock for all three, and the listings compare in one
  clock. The SQL Server chain takes the log holding the moment, PostgreSQL promotes at the target
  (a recovery that pauses anyway fails at once), and Oracle's duplicate runs in a `RUN` block.
- **An Oracle duplicate read another lab's backups.** RMAN takes `BACKUP LOCATION` as a prefix, so
  `.../ora_restore_from_249` also read `.../ora_restore_from_249ha`. Every gvenzl lab shares the
  image's DBID, so RMAN could not tell the two labs' pieces apart. The newest-point restore got away
  with it; the point-in-time one recovered through the other lab's logs (RMAN-06054). The location
  now ends in `/`. The duplicate also never resumes onto datafiles an earlier one left (`NORESUME`),
  and it clears the archived logs an earlier duplicate restored into `$ORACLE_HOME/dbs`.
- **The staging copy of a cross-machine restore only ever added files**, so a source rebuilt under
  the same name left its previous life's pieces beside the new ones. The copy now mirrors the
  source: a staged file the source no longer has is removed and counted in
  `removed_absent_at_source`. `include` limits what one run copies, not what the staging folder may
  keep.
- **`/spbot_create_db_docker` did not offer `oracle-xe`**, one of the provisioner's five engines.
  An Oracle XE lab built with a backup mount also came up NOARCHIVELOG, because the first-start
  script was Oracle Free's only. XE is now backup-ready as built.
- **The MySQL ha-lab could not be built**: `bitnami/mysql` has left Docker Hub, and the lab now
  runs `bitnamilegacy/mysql`. The image check had passed anyway, because it asked only about the
  single-mode image. It now asks about every image the compose file pulls and names the template
  whose image has gone.
- **A failed `create-db-docker` left the lab's password in the store.** The password is checked as
  storable before the build and stored only after the build succeeds. A `{worker_host}` placeholder
  nothing filled in is never recorded as a lab's host.
- **Every generated compose file pointed its reader at `sre/docker_db/models.py`**, gone since the
  spec moved to `lib`. `common.cli`'s usage listed `create-db-docker` out of its column.
- **`create-db-docker --install-docker --dry-run` installed Docker** before looking at the dry
  run. A dry run connects to nothing now.
- **`move-db-docker` reported 0 bytes transferred** for every move: it read a key the relay never
  answered.
- **`move-db-docker` could not move a lab named in capitals** - this estate's convention - and said
  *no containers belong to compose project*: compose lower-cases the project name, and the mover
  asked Docker for the name as typed.
- **Non-ASCII text in a `common.cli` answer arrived as U+FFFD on a Windows node** - an em dash in an
  error message, a Vietnamese name: the answer left in the ANSI code page and its one client reads
  UTF-8. It leaves as UTF-8 when stdout is a pipe.
- **`create-db-docker` called any registry failure "Image not found".** A rate limit or a timeout
  read *Image not found: postgres:18 … Valid tags include: 18*. *Not found* is now said only when docker
  says the tag is not there; otherwise the message quotes docker and says the registry did not answer.
- **The Oracle Data Guard lab's standby crash-looped after a restart.** It ran under the image's own
  start, which opens every database as a primary and failed its check on a physical standby - under
  `restart: unless-stopped`, for ever, after one host reboot. Once converted it now starts through its
  own script (mount, never open, clean shutdown on stop), and its healthcheck reports a mounted
  standby as healthy instead of *unhealthy* for the life of the lab.
- **The Oracle Data Guard lab's shipper never shipped.** It read the standby's `resetlogs_id` and
  archive-log format once, when it started - before the setup had converted the standby - and skipped
  every cycle after; the standby held only what the setup shipped itself. It reads them every cycle.
- **`install_docker = yes` prepared only one of the two folders a lab writes.** `/spbot_create_db_docker`
  then failed with *Cannot create /opt/db_ops/backup … Permission denied* for an SSH user with full
  sudo rights: the backup bind mount is created later over SFTP, without sudo, inside a
  `/opt/db_ops` the preparation had left root-owned. Both folders are now created and handed to the
  SSH user with sudo - the backup mount at its top only, so the engines keep the backups they wrote
  beneath it - and a preparation that fails says so instead of surfacing later.
- **A SQL task refused a database it could have run on, in the wrong words.** Before connecting it
  compared `database_name` case-sensitively with the instance record's `database_names` - a list no
  code writes - so `APPDB_PROD` failed against `APPDB_Prod` and a database created yesterday would have
  failed too, with *Target database not found in database-inventory.json*, a file never read, and a
  `service_name` SQL Server does not have in the path. It now looks up the instance only (ignoring
  case on SQL Server), connects, and asks the server when the database does not open: *does not
  exist ... did you mean*, *use the server's spelling*, *this login cannot open it*, a refused login,
  an unreachable instance. An instance the server lacks is named with the ones it has - and
  `sql-target-add` refuses it. SQL Server messages say `server/instance.database`, `master` when no
  database is named.
- **A restore whose `DBCC CHECKDB` failed was reported as a failed restore.** The database is
  `CHECK_FAILED`, and the message says *restored and recovered, but the integrity check failed*, with
  SQL Server's message numbers. It still fails the run and holds back retention cleanup.
- The shipped `sql_commands` example carried a `postgresql` task, which no runner executes.
- **A SQL Server restore with a database list was never verified.** The check after a restore read
  the wrong field names off each mapping, found no database to ask about, and reported the
  verification as not configured. It now asks the target about every mapped database under its
  target name. Expect restore runs that listed databases to start reporting their real state.
- **A PostgreSQL or MySQL instance registered with `db_name` connected to its label.**
  `instance-add` asked for `db_name`, but no connection read that field, so it fell back to
  `service_name`. It now writes `database_name`, the field the connection reads.
- **`check-objects` reported every instance registered by `instance-add` as broken**: the
  reference marked `metrics` as required, and `instance-add` deliberately writes none (collection
  follows `active`).
- **A Telegram group with no `status` field could run commands but was never sent an alert.**
  The permission check read it as active and the level routing as inactive; both now read it
  as active.
- **`check-secret` guessed a docker connection's engine from the ref's name**: it read a field
  the file did not carry.
- **The status report showed a stopped web host as enabled.** It read `enabled` on the app
  command, which only has `active`.
- **`check-objects` re-read the reference for every record** - 1 MB, parsed about 4,400 times once
  the reference described itself (50 s). It is loaded once per walk: 0.13 s. A nested object was
  also looked up in the default data dir's reference rather than the one being checked.

- **A SQL Server warning failed the run.** pyodbc raises a warning (SQLSTATE class `01`, e.g. 8153
  *Null value is eliminated by an aggregate*) out of `nextset()`, and every result loop treated it as
  an error: a task that had finished and committed was recorded `error`. A warning now ends the
  reading without failing: `run-sql` answers it in `warnings` and says so in its message, a SQL task
  is `done` at level `warning` with *SQL task done with a warning* in Telegram. Nothing after the
  warning can be read - the driver runs the rest of the batch on the server and hides even a later
  error - so a run under a wrapping transaction is rolled back with that reason instead of
  committed. A warning mixed with a real error is still an error.
- `run-sql`'s message named no database since 0.22.0 renamed its answer key; it says
  `<server_id>.<database_name>` again.

- **Every script-driven restore failed after its first step** (since 0.22.0): *restore-full
  failed: 'engine'*. The step ran, then its summary read an answer key 0.22.0 had renamed, and the
  database it had just restored was left RESTORING. It hit every SQL Server container, PostgreSQL and
  Oracle drill.
- **A new cross-machine restore failed its first run**: the target folder was read before it was
  created, and a folder that did not exist yet counted as unreadable.
- **A SQL Server drill onto another machine could not read what it had copied.** The pieces arrived
  `0660`, owned by the SSH user, and SQL Server reads them as its own user (*Operating system error
  5*, Msg 3201). They are opened to the engine after the copy.
- **An encrypted SQL Server backup could not be restored onto a machine without its certificate.**
  The backups were listed before the certificate import that listing needed (Msg 33111); it is now
  imported first.
- **An unreadable SQL Server backup was reported as "no databases found".** Only a file SQL Server
  calls not a backup (Msg 3241-3243) is skipped now; any other error names the file.
- **A SQL Server restore planned against port 1433 whatever the target.** It uses the target's own
  port from its inventory record, or `env.MSSQL_PORT`.
- **A failed restore did not say why** - *Restore workflow FAILED.* and *finished: error.*, with the
  reason only in the run row. The log line and the alert carry it now.
- **The SQL Server backup job could not write into a backup folder another user had made**, which
  is what a lab's bind mount is: it takes the folder over for the engine's user. It also relaxes its
  pieces to `a+rX` after every run, as the Oracle and PostgreSQL jobs always did, so a copy to
  another machine can read them.
- **A backup of a stopped container blamed missing tools** (*no sqlcmd found; install
  mssql-tools*). All five backup scripts now say the container is not running.
- **`create-db-docker --backup-mount` was dropped without a word by most templates.** PostgreSQL,
  Oracle and MySQL single now mount it, and so do the HA labs (below).
- **A PostgreSQL restore never replayed WAL.** The recovery configuration was written by a step run
  after the server had already started on the combined data, so every PostgreSQL drill stopped at
  its last base or incremental backup and reported verified - and left a `recovery.signal` in the
  running cluster. It is written before the first start now, the WAL is copied into the data volume
  with it, and the step waits for recovery to end. The file it wrote also ended in a stray `n`.
- **A PostgreSQL restore into a container needed the target running**, so a target that a failed
  restore had left crash-looping failed every later one (*Container ... is restarting*) until it was
  repaired by hand. The target is stopped first and the whole rebuild runs in throwaway containers
  from its image, with the backups mounted into them read-only rather than copied in; it is started
  again whether or not a step failed.
- **A PostgreSQL or Oracle restore onto a machine that logs in by password failed at planning**
  (*needs either a password or a key_filename*); the host block carries the password.
- **Restores used `sudo docker` outright**, which fails where sudo asks for a password. Plain
  `docker` is used when the user may run it, `sudo` only as the fallback; the PostgreSQL data swap
  runs in a throwaway container instead of as root on the host.
- **The PostgreSQL and Oracle backup jobs could not write into a folder another user had made**
  (a lab's bind mount); they take it over for the database's user, as the SQL Server job does.
- **An Oracle restore into a container without a backup mount could not find its backups**
  (*RMAN-05579: CONTROLFILE backup not found*): the pieces were copied to the host and never into
  the container. The duplicate stages them in first.
- **A lab built with a backup mount can be backed up as built, HA labs included.** Its backups go
  under `<mount>/<lab name>` (printed); PostgreSQL archives WAL there with WAL summaries on, Oracle
  turns ARCHIVELOG on at its first start, and the HA primaries mount the folder, so an HA lab can be
  the source of a cross-machine restore.
- **A newest backup SQL Server cannot read was passed over without a word.** The restore still uses
  the newest readable chain, and now finishes *done with a warning* naming the file.
- **A SQL task's credential was hidden by a `service_name` that did not match its group** - on SQL
  Server a label - with *Credential not found* and the credential in `users.json`. The label no
  longer narrows the lookup there, and a credential in an unmatched group is located in the message.
- **The first process of a day archived the live log as yesterday**, whatever day its lines were
  from; it is named after the day it was last written.
- **`/spbot_restore` could not run a PostgreSQL, Oracle or container SQL Server drill**:
  `restore-workflow` refused every script-driven entry and named a CLI command instead. It runs them,
  on demand, by the scheduler's own runner.
- **A restore could replay another cluster's WAL**: the copy took a same-named, same-size file for the
  same file, so after the source lab was rebuilt the previous cluster's WAL stayed and the target
  crash-looped (*WAL file is from different database system*) while the restore waited 30 minutes.
  Size and modification time are compared; the wait ends at once, with the log, when the container
  stops or restarts.
- **`/spbot_create_db_docker` asks whether the lab should be backup-ready** (`backup_ready`), which
  passes `--backup-mount`.
- **Seventeen shell scripts and templates shipped with CRLF line endings** (the working tree the
  export copies held them so); a test now fails a tree that would export one.
- **`run-sql` with `autocommit` still ran PostgreSQL inside a transaction** when a statement timeout
  was set - *CREATE DATABASE cannot run inside a transaction block* - and so did every metrics
  connection. Autocommit is switched on before the first statement.

## [0.21.0] - 2026-09-22

### Added

- **`time_window` now has a day-of-week dimension: `weekdays`.** An array of ISO weekdays, `1` =
  Monday to `7` = Sunday, on every object that carries a `time_window` — app commands, SQL targets,
  metrics, reports, backup jobs and restore entries. Absent means any day. `[]` means no day is
  permitted, so the record never runs on a schedule, which is different from `repeat_interval: -1`
  (still runnable on request) and from `active: false` (not listed at all). `0` is refused rather
  than ignored — it is the cron spelling of Sunday, and dropping it would silently leave `[]` — and
  a day listed twice is refused, because it is a set. `due-check` explains a weekday verdict the
  same way it explains an hour one.
  - **It gates due-ness, it does not grant it**: `repeat_interval` still decides *whether*, and
    `weekdays` decides *whether today*. Keep the interval well under a day on a weekday-gated
    record — with a multi-day interval the due moment walks, and the week it lands after the window
    has closed the record skips a whole cycle.

### Fixed

- **A weekly backup no longer reads two different clocks.** The PostgreSQL and Oracle backup
  scripts chose FULL by comparing `${DB_OPS_WEEKDAY:-$(date +%u)}` against `7`. db_ops only began
  passing `DB_OPS_WEEKDAY` in 0.20.0, so on any older node the fallback read the **container
  host's** clock — a different day from the one the daemon read the same job's `from_hour` on. On
  2026-09-19 the host said Saturday while the node's own +07 said Sunday, and five incrementals ran
  and failed on the night the weekly full was due. The level is now `BACKUP_LEVEL` in the job's
  `env` and the day is `time_window.weekdays`, read on the node's configured clock.
  - **If you have a PostgreSQL or Oracle backup entry, it needs the two-job shape** — one job
    pinning `BACKUP_LEVEL` to the full level with `weekdays: [7]`, one pinning the incremental level
    with `weekdays: [1,2,3,4,5,6]`. A job that pins no `BACKUP_LEVEL` now takes the **incremental**
    every day instead of a full on Sundays. SQL Server entries already pinned their level and are
    unaffected. See [08](../08_backup_restore_app.md).
- **A PostgreSQL incremental that cannot chain now takes a baseline instead of producing nothing.**
  An incremental needs WAL summaries covering its parent's LSN range, so a baseline taken before
  `summarize_wal` was enabled can never be chained onto — and the job failed every night, leaving
  `base/` without a single new directory. It now asks `show summarize_wal` before trying, and when
  the server refuses an incremental for want of summaries it takes a FULL in the same run. Every
  other failure is still fatal, and the script never creates the backup directory itself.
- **`APP-BACKUP-RESTORE` now ships at `repeat_interval: 30`**, down from 300. The app's interval is
  a floor under every job inside it, so at 300 a log backup declared at 900 s ran every ~1,200 s.
  An existing `app_commands.json` keeps whatever it says; `init` writes the new default.
- **The daemon now waits out a store restart that reaches it wrapped.** A store outage is classified
  from the SQLSTATE the server sends, and every *connect* failure arrives as a `PostgresStoreError`
  raised from the driver's exception — so the code was one link down the chain and was not read.
  `57P03` therefore counted as permanent and the daemon exited on its first attempt instead of
  waiting, which is the failure the tolerance was added to prevent. The chain is now walked, a
  wrapped permanent code is still permanent, and `"the database system is in recovery mode"` — the
  other wording of `57P03` — is recognised from its text as well.
- **A failing WAL archiver now says which fault it is.** The PostgreSQL WAL job correctly refuses to
  pass a broken archiver, but reported only that archiving had failed, and the three causes have
  three different fixes. It now prints the instance's `archive_command` and the archiver's stats
  window, and names the cause it can prove: a destination file that already exists — with its size,
  and a note when it is short of a full segment, because an `archive_command` of the form
  `test ! -f DEST && cp SRC DEST` exits non-zero when `DEST` is present and the server then retries
  the same segment for ever — an archive directory the database user cannot write, or neither, in
  which case it reports the free space and points at the server log.

- **A SQL task can no longer be registered on an engine no task can run on.** `sql-command-add` and
  `add-sql` accepted `postgresql` and `mysql` — valid engines for this estate, which metrics collect
  from and `backup_restore` backs up — and the task then failed at its first scheduled run with
  `Unsupported db_type`. On 2026-09-21 three such tasks sat in a scheduler for nine hours before the
  first one came due and said so. Both commands now refuse at registration and name what a task can
  run on; nothing about PostgreSQL or MySQL *instances* changes.
- **A PostgreSQL incremental no longer chains onto a backup of a different cluster.** `latest` was
  only the newest directory under `base/`; nothing checked it belonged to the database being backed
  up. A cluster that has been restored, re-`initdb`'d or replaced gets a new system identifier, and
  the server refuses the old parent **permanently** — no retry changes which cluster it came from, so
  the job answered `error` every night with `base/` untouched. The parent's `System-Identifier` is
  now read before the attempt and a mismatch takes a FULL baseline, as does a parent too old to carry
  one (manifests only record it from PostgreSQL 17). The server's own refusal is still recovered from
  as a second line of defence.
- **The engine scripts now say which database they mean.** A job's `env` takes `PG_PORT` for
  PostgreSQL and `ORACLE_SID` for Oracle; unset keeps today's behaviour in both cases. Neither could
  previously be expressed at all: `docker exec` does not carry the calling script's environment into
  the container, so an exported `PGPORT` would never have reached `psql`, and `rman target /` took
  whatever SID the container's login profile happened to export. On a host running one instance per
  container — every entry in this estate — both were right by luck; on two they were a coin toss that
  reported success against the wrong database.
- **An Oracle backup no longer rewrites a database's persistent RMAN configuration in silence.** The
  four `CONFIGURE` statements are stored in the controlfile, govern every later connection, and
  decide what the same script's `DELETE NOPROMPT OBSOLETE` removes — so on a database db_ops did not
  create, the first run replaced somebody else's retention and archivelog deletion policy with
  nothing in the output to say so. `SHOW ALL` now runs first, unconditionally, so the values as they
  were are in `stdout_tail`; `RMAN_CONFIGURE=skip` leaves the database's own configuration alone. The
  default stays `apply`, because changing a default silently is the same fault from the other side —
  and on the archivelog job `skip` is not free: its deletes name an age, but RMAN still consults the
  deletion policy, and under `TO NONE` the same statement removes a log that was never backed up.
- **`deploy --merge` now says which of the worker's records the master is about to overwrite.** The
  rule — master wins a shared key — has not changed, but it was applied without a word: a file whose
  only news was three discarded worker records printed `SAME`, and the upload that followed applied
  the master's copy anyway. Each one now prints one `OVERRIDE` line naming the fields, and an
  override that would switch off a task currently `active` on the worker says so in those words. It
  is reported, not counted: the master keeps what it had, so nothing is written on this side. A
  record that differs only in per-node state — `node_role` is resolved per node, so it differs on
  every node there has ever been — is not reported, because a report that is nine-tenths inevitable
  is one its reader learns to skip; the field is dropped from the line, never the line from the
  report. A file with overrides and nothing to carry back reads `KEPT`, not `SAME`.
- **A config drift report names the fields that differ**, not just the record. `sql_targets[29|1]
  changed` was the whole of what an operator chose `--on-config-drift keep` against `adopt` from, and
  those are opposite actions — `keep` is obviously right when the difference is a note the store has
  not been synced with, and obviously wrong when it is `active`.

- **A container is no longer required to back up PostgreSQL, Oracle or SQL Server on Linux.**
  `DOCKER_CONTAINER` is optional in all four engine scripts: set it for an engine inside a container,
  leave it unset for one installed on the host. Each script chooses one wrapper once and every command
  goes through it, so a step written for one path cannot work in testing and fail on the other. The
  host path still runs as the database OS user, because the container path's `-u` exists for a reason
  a host install shares: files owned by the wrong user cannot be read back by a restore. Before this,
  an engine installed directly on a machine could not be backed up at all, and the failure read
  `DOCKER_CONTAINER is not set` — which looks like a configuration mistake rather than a missing
  capability. Windows SQL Server was already covered by its own `.ps1` and is unaffected.
- **`app-command-set`: the first command that edits an app command.** `data/app_commands.json` holds
  the schedule of every app on the node and nothing could change it, so the only way was to open the
  file on whichever node you were looking at — which is how this estate, a test node and the shipped
  catalogue came to hold three different schedules for `APP-BACKUP-RESTORE` at once. A `time_window`
  edit is partial, so retuning an interval cannot drop a `weekdays` somebody else set; the answer names
  the old and new value of every field it touched; and it refuses to change what the command *is*
  (`command_text` names the module that runs, so that is a release) or to invent a tenth record.

### Changed

- **`data/shared_config_objects.json` describes three more records**: `backup_entry`, `backup_job` and
  `restore_entry`. They live in one file and are described separately because they share only two field
  names (`active`, `note`) and because the schedule sits in a different place in each — a backup entry
  has **no** `time_window` at all, since every one of its `jobs` carries its own, while a restore entry
  carries one directly. That asymmetry is real, follows from the engines rather than from untidiness,
  and was previously something you had to infer from an example.
- **`data/shared_config_objects.json` describes two more things**: `time_window.weekdays`, with an
  item range a program can evaluate rather than only prose, and **`app_command`** — all fourteen
  fields of an app command, two of them required, including which ones are read at run time and
  which are not. `check-objects` now validates app command records as well.

## [0.20.0] - 2026-09-20

### Fixed

- **The restore verification asked the wrong SQL Server**, connecting on port 1433 whatever the
  entry said. The port now comes from the entry's own `sql_instance`; a named instance is skipped
  with a reason rather than guessed at. Oracle and PostgreSQL are likewise told which instance and
  which cluster to look at.
- **A verification that reached nothing no longer reports a healthy state.** A PostgreSQL check that
  could not run was labelled `ACCEPTING`; it now reads `NO ANSWER`, and both engines report the
  error they were given rather than an empty line.
- **A slow SQL task or backup no longer holds up every other one.** `APP-SQL_TASKS` and
  `APP-BACKUP-RESTORE` now declare `"run_mode": "async"`, so the daemon starts them when they are
  due instead of waiting for the run in flight to finish. A 22-minute task used to stop every other
  SQL task for 22 minutes. `"max_parallel"` caps how many run at once (4 by default); a command that
  says nothing keeps the old behaviour of one at a time.
- **The same unit of work can no longer be started twice.** One `running` row per task-and-target,
  per backup job and per restore is now enforced by the store itself, so two overlapping runs cannot
  both decide the work is free — the second is told it is taken and moves on. This is what makes
  running an app twice at once safe, and it also closes a way two nodes could double a production
  SQL task or start a second restore into a database mid-restore.
- **A run whose process is still alive is no longer timed out and restarted.** Every run records the
  process that owns it; a task that legitimately outruns its timeout keeps its place instead of
  having a second copy started on top of it. A run whose process is gone is released at once.
- **A restore checks that the files fit before it copies them.** The preflight adds up the backup
  files it is about to move, reads the free space where they are going, and refuses unless
  `free >= size x 1.5`. Per entry, `"space_check": {"factor": 2.0}` asks for more room — use it when
  the restored database will live on the same filesystem as the staged files — and
  `{"enabled": false}` turns the check off. A restore whose numbers cannot be read is refused too,
  and says which number was missing. Before this, a drill could fill the disk it was restoring onto
  and take everything else on that host with it.
- **The daemon survives a store restart.** A failure the store reports as transient — a connection
  lost, a server starting up or shutting down, too many connections — is now waited out with a
  backoff for up to ten minutes per outage instead of ending the process. A two-second restart of
  the database holding the runtime store used to stop scheduling entirely, with nothing to restart
  it and no sign but the absence of rows. Any other error, and an outage longer than the budget,
  still exit as before.
- **A command's answer is no longer lost to one byte of noise.** When a child process printed a
  character the machine's code page produced but UTF-8 cannot read, the reply was discarded and the
  caller was told the command *"exited 0 without a JSON response"* — while the command had in fact
  succeeded. Output is now read tolerantly; requests are still written strictly.

- **SQL tasks and reports measured `repeat_interval` from the wrong instant.** A SQL target with
  `repeat_interval: 300` whose task took 240 s ran every 540 s. Every scheduler now measures from
  the previous run's start.
- **A SQL task file export carries every row, not the first result set.** Result sets with the same
  columns are merged into one table; `txt`, `csv` and `json` also keep sets of different shapes.
- **`plain` output shows one table per shape, not one per batch.**
- **A batched SQL task no longer sends a progress message per batch.** It reports start and finish;
  `"progress_per_file": true` on the command restores per-batch messages.
- **`/spbot_list_my_commands` shows an uploaded file by name**, not its base64 content, and
  shortens any other very long argument.
- **SQL Server backup names mark their UTC stamp** (`..._20260919_072256Z.bak`). Restores accept
  names with and without the `Z`.
- **The PostgreSQL and Oracle weekly full follows the node's configured timezone**, not the host's
  clock.

### Added

- **`describe-object`, `due-check`, `check-objects`, `check-references`** — what a shared
  configuration block means, whether a job is due and why, whether a node's configuration obeys the
  reference, and whether its pointers land anywhere.
- **`data/shared_config_objects.json` and `data/config_references.json`**, written by `init`.
- **`run_mode` on an app command** — `sync` (the default) or `async` with a `max_parallel` cap, so
  a long job no longer holds up the rest. `APP-SQL_TASKS` and `APP-BACKUP-RESTORE` ship `async`.
- **`space_check` on a restore entry** — `{"factor": 2.0}` asks for double the room; on at 1.5 when
  the entry says nothing.
- **`worker-run --on-host` and `--sudo`** — run a command on the worker host rather than in the
  container, with the same login.

### Changed

- **`output` is a shared configuration object.** `sql-target-add` accepts the block itself as well
  as the flat `output` / `output_chat` form.
- **A SQL target may run slightly more often**, because its interval no longer includes the task's
  own duration.
- **The runtime store gained two columns and two unique indexes**, so a unit of work is claimed
  rather than checked. The first start upgrades it and reconciles any key already holding two
  `running` rows — the newest stays, older ones are closed as `timeout`, nothing is deleted.

## [0.19.0] - 2026-09-19

### Fixed

- **A restore's verdict is computed from the state of the databases it touched**, not asserted by
  the step that ran last. The workflow ends with a `verify` phase that queries each database; one
  that will not answer is a failed restore.
- **`restore-add` accepts a script-driven restore.** It required `source` and `target`, which the
  script-driven shape does not carry.
- **`user-level --pending` grants a level to a username the node has not seen yet**, adopted on that
  user's first message. Without the flag an unknown name is still refused.
- **Reports print addresses in full.** A render-time abbreviation produced forms that appeared in no
  configuration file and passed every identifier check.
- **Multi-part reports survive Telegram's rate limit.** Parts are paced, HTTP 429 is waited out, and
  a refused message returns to the queue.
- **A forced SQL task run started without a terminal no longer waits indefinitely.** The prompt
  gives up after 120 seconds; pass `--assume-yes` for an unattended run.
- **`check-credentials` and `check-secret` see a legacy-Oracle target's secrets.** Both reported
  clean while every collection for that target failed.
- **`telegram route` refuses a JSON request** instead of answering with an empty chat id.
- **An SLA run with no policy reports `NOT_CONFIGURED`**, not `PASSED`.
- **`metrics collect` states why it collected nothing.**
- **The command menu order reaches a new install.**
- **`sla validate --notify` works on a node that has never queued a message.**
- **`/spbot_list_sql_runs` answers when called with no arguments.** A default declared on the
  parameter is now applied.
- **A SQL task whose Python step is killed reports what is known:** the task ran no SQL of its own,
  and work the program had already done is not rolled back.
- **A task runs on its own schedule.** The daemon scan and the SQL task app interval are one second,
  so neither rounds a task's `repeat_interval` up.

### Added

- **`db-status`** — whether a server is up and usable, at three depths: instance, database, schema;
  SQL Server, PostgreSQL and Oracle.
- **`sql-command-add` and `sql-target-add`** — register a SQL task in two calls: what it runs, and
  where. They cover what `add-sql` cannot express: a task fed by a Python program, an array or
  folder of scripts, and additional targets for an existing task. The SQL is given as a file path or
  as text, in which case the file is written for you.
- **`{target_server_id}` / `{target_database}` in a Python step's arguments**, substituted per
  target, so one command serves several targets.
- **`telegram group-add`** — register a group that has never posted.
- **`timezone`**, and `self-status` names the clock the node runs on.
- **A shipped seed for every catalogued configuration file.**

### Changed

- **A restore that previously reported success may now report failure.** The verdict is computed
  rather than asserted, so restores that were failing silently now say so.


## [0.17.0] - 2026-09-16

### Added

- **`db timezone --set <ZONE>`: set the clock a node's schedules are read against.** Every
  `time_window.from_hour` is a *local* hour read against `config.json`'s `timezone`, and `init`
  ships `UTC` — so a node built beside an estate on another zone keeps a different set of hours and
  neither file says so. Until now the only way to change it was to edit `config.json`. The name is
  validated before it is written: an unknown zone does not fail loudly, it falls back.

- **`reports use-base-url`: point a node at the address its own pages are published on.** Fixed before release: the
  handler asked for `args` and then for a `config.data_dir`, neither of which the reports CLI
  provides, so the command failed on every invocation until it was run through its own front door. The third
  field of its shape, after `store_config.json` (`db use-store`, v0.14.0) and `bot_telegram.json`
  (`telegram use-bot`). All three travel inside a config bundle, so an imported node carries the
  source's identity and says nothing about it; this one made a node publish links to the machine it
  was cloned from, which `self-status` reported correctly and nobody could act on. Takes a URL,
  `--this-node`, or `--clear` to fall back to the derived answer. A URL with no scheme is refused —
  a browser reads it as a relative path — and `--this-node` is refused in a container, where the
  address the node can see is not the one anyone reaches it on.

- **`telegram use-bot --ref <SECRET_REF>`: point a node at its own Telegram bot, the mirror of
  `db use-store`.** `data/bot_telegram.json` travels inside a config bundle exactly as
  `store_config.json` does, so an imported node arrives on the bot the bundle came from — the
  estate's own — and says nothing about it. Two pollers on one token is 4,735 calls refused with
  HTTP 409, measured in the 0.16.0 cycle. The id and username are read back from `getMe` rather
  than typed, a ref the secret store does not hold is refused by name, and the bot that is active
  is printed afterwards — because the mistake being prevented is *believing* the node is on the
  other one.

### Fixed

- **A background command that was killed is no longer reported as having succeeded.** A restore
  dispatched from Telegram was interrupted fourteen minutes into a 33 GB copy; it wrote no
  completion record, no success marker and no exit code, and the chat was told *"Restore workflow
  completed"*. Nothing had run. The poller read "the process is gone and left no evidence" as
  success, because reading it as failure had previously reported a *successful* SQL task as
  `Exit code: 1`. Both are wrong, and which one applies depends on the command: one that declares
  how it reports completion — a store record to look up, or a marker in its output — and then
  leaves nothing at all is reported as **failed**, with `unknown` where the exit code goes rather
  than a fabricated `1`. A command that declares neither is still given the benefit of the doubt.

- **A `--once` pass no longer deletes a running daemon's state file.** One tool root can hold both
  at a time, and they shared `runtime/daemon_state.json`: the single pass recorded over it on the
  way in and removed it on the way out, so `self-status` reported *"not running (no daemon has
  started in this tool root)"* for a daemon that had been up 15 hours — the one line an operator
  reads to confirm it is running. A single pass now claims nothing, and a clean stop removes
  only the record it wrote.

- **`self-status` reports the running daemon's `node_role`, not its own process's.** The role is
  an environment variable and `self-status` runs in its own environment — a shell where nobody
  exported it, or over Telegram in a worker the daemon spawned — so a node whose daemon came up as
  `worker` answered `master (default)` on the one line anyone reads to find out. With no daemon
  running, this process's environment is still all there is.

- **A failing `webhost` command now says why.** Its catch-all passed the wrong keyword to the
  logger, so the error handler for *every* webhost command raised `TypeError: log_function_error()
  got an unexpected keyword argument 'error'` — and took the line that prints the real error with
  it. `user-add` answered that instead of "password must be at least 8 characters."

- **`remote-credential-add` no longer switches a deliberately disabled `cmd_access` back on.**
  `enabled: false` is a decision — two Windows hosts on this estate carry it because their WinRM
  auth fails — and re-registering the host's OS login turned it back on, putting failing collectors
  into every scan. An existing block keeps its `enabled`; a block written for the first time still
  defaults to on, and `enabled: true` in the request still turns one back on.

- **`instance-add` refuses a PostgreSQL or MySQL target that names no database.** Every engine but
  SQL Server connects to a named database, and a record without one falls back to `service_name`,
  then to the `server_id` — so a *label* is handed to the server as a database. The failure then
  quotes the label (`database "ACME-STORE" does not exist`) and reads as a missing database rather
  than a field used for the wrong thing. The refusal names both choices: the engine's neutral
  database to monitor the instance, or the database the target is actually about. Oracle is exempt
  — it connects by service — and SQL Server does not take one.

- **`self-status` names the PostgreSQL schema, not just the database.** On PostgreSQL the database
  is routinely shared and the schema is what tells two stores apart — one estate can keep its
  production store and every test node in a single database. The line stopped at the database name,
  so the one command you read to find out which store a node is on could not answer it.

- **A failed backup says why, wherever you read it.** The script's own words were written to the
  run row's `error_text` and the logged message carried only `finished: error (exit 1)` — so
  `backup.log`, the Telegram alert and the workflow summary all reported a failure with no cause,
  and the cause was reachable only by writing SQL against the store. The reason is now appended to
  the message on a failure, trimmed to 300 characters.

- **`backup-add` and `restore-add` now require a `notify` object.** Without one an entry still
  notifies — the loader defaults it on, deliberately — but to the neutral `logging` and `error`
  levels instead of the entry's own chat. From whichever group you are watching that reads as
  nothing having been sent: a restore posted *"Restore workflow started"* into the Logs group while
  the operator watched the Restore group and reported silence. Both messages had been queued and
  delivered. One `notify` on a backup entry covers all of its jobs.

- **`backup-add` and `restore-add` now require a `time_window`.** Without one a unit of work is
  not "unscheduled" — backup jobs and restore entries share one due check, which gives a job
  carrying no window an always-open window and a 300-second repeat. A restore entry registered
  without one restored a 183 GB database for 36 minutes, finished, and started again four seconds
  later, costing the target about 5 GB of free disk per cycle while every run reported success.
  The refusal prints a window that can be pasted in and names the job that lacks one.
- **`backup-add` and `restore-add` document every field a live entry uses.** `server_metadata` and
  a job's plain `env` on a backup, `notify` on a restore: all three were accepted and passed
  through, and named nowhere, so the only way to find them was to read an entry somebody else had
  hand-written.

- **Staging cleanup no longer deletes one database's full backup because another database has a
  newer one.** A restore staging directory holds every database copied from a source, and the
  "never delete the newest full" rule was applied once across the whole directory instead of once
  per database. On a tree holding four, a 5 MB full taken 89 seconds after a 30 GB one retired the
  30 GB one - while the logs that restore from it were correctly kept, leaving a chain with no
  anchor and the next restore with nothing to start from. The rule is per chain now, keyed on the
  database folder so that fulls and logs staged under different roots still count as one. A chain
  with no full of its own still answers to the newest full staged, as every chain did before.

- **Restarting the daemon no longer starts a second copy of a job that is still running.** A
  command's repeat interval is normally far shorter than its worst-case run - the backup/restore
  workflow repeats every 5 minutes with a 2-hour timeout, because almost every cycle finds nothing
  to do and the rare real one runs for an hour. The due rule tested the interval before the stored
  status, so once the interval elapsed the `running` row below it was unreachable and the command
  counted as due. Within one daemon that is caught in memory; across a restart nothing caught it.
  Measured 2026-09-14: a daemon started 47 minutes into a restore began a second restore of the
  same database onto the same target, one second after logging `startup.running_within_timeout`
  about the row it went on to ignore. A run still inside its timeout now blocks the next one,
  which is what the daemon's own "not due" message had been reporting all along.

- **`instance-add` keeps a server's other database logins.** It replaced the whole
  `database_credentials` group to add one, so a server carrying two — a monitor account beside a
  DBA account, or `sys` beside an application user — lost the other. Four of this estate's servers
  do. Visible only later, as a target resolving to the wrong login or to none. The credential is
  replaced inside its group now, which is the rule `remote-credential-add` was written with.
- **A node no longer reports a Telegram bot it is not authenticating as.** Three faults, and the
  third is the dangerous one: `init` wrote a `telegram_config.json` naming `data/bot_telegram.json`
  — a file `init` did not create; it also pre-filled `telegram_bot_token_ref`, and a value *there*
  wins over the bot file, so a fresh node could not change its bot by editing the file its own
  notes point at; and the id and username were still read from the bot file, so the node announced
  one bot while using another's token. `init` names the bot file and no longer pins the ref, and
  the identity is taken from `bot_telegram.json` only when that file also supplied the token.

- **`init` writes every shipped default, including the new backup policy.** `PACKAGED_DEFAULTS`
  said what ships and `_files()` repeated the list by hand, so adding `data/backup_policy.json` to
  the map was not enough: the file was in the wheel, `packaged_default()` found it, and a fresh
  root still came up without it - the exact hole this release exists to close, reproduced by the
  release itself. `_files()` derives its list from the map now, so a new catalogue file needs one
  entry rather than two. Found by standing a node up, not by the suite: the test that covered it
  asserted the map and never ran `init`. It now runs `init` and reads the file off disk.
- **`check-credentials` stops demanding a database login from a machine with no database.** A
  `db_type: "host"` record has no database and therefore no database credential, but the skip was
  written `if not target.db_type` - right while a host carried `null`, and silently wrong the day
  those records were normalised to `"host"`, the spelling this release documents. Four correct
  entries were reported as problems on the one command whose whole value is being believed.
  `HOST_ONLY_DB_TYPE` and `is_host_only()` now live in `db_ops.lib.sql_access`, which owns the
  `db_type` vocabulary, and accept both spellings.

- **An incomplete restore entry names its missing fields.** `parse_restore_config` read six fields
  by subscript, so the first one absent was the entire error text — `'prod_backup_share'`, an
  internal key naming neither the entry, nor the file, nor anything the operator had written. It
  now names every missing field at once, the entry they belong to, and the spelling each is
  actually written in (`source.backup_share`, `target.vm_import_linux_path`). The 2026-09-11 fix
  covered "nothing is configured"; this is the other half, for an entry that exists and is
  incomplete.
- **A missing backup policy no longer reads as "every database compliant".** With no
  `data/backup_policy.json`, no backup type was required of anything, so every database graded OK
  and the fleet page printed `15/15 DB within policy` over a server whose newest transaction-log
  backup was 168 days old — no Priority Attention card, a green *Compliant* badge, and nothing
  anywhere naming the missing file. Two nodes holding identical backup evidence disagreed about
  nine servers because of it. Without a policy the reports now grade nothing: the verdict is
  `UNKNOWN`, the coverage cell reads **No policy configured**, the badge is grey *Unverified*, and
  Priority Attention carries a card naming the file and the databases left unjudged. **On upgrade:**
  a node that really has no policy file will show that card and lose its (meaningless) green backup
  column until the file is restored — which is the point. A policy that deliberately requires
  nothing is unaffected; it is a configured policy and still grades OK.

### Added

- **`db-ops init` writes `data/backup_policy.json`.** It ships with the common plan already in
  force — daily FULL, and a LOG backup every couple of hours on any database in full or bulk-logged
  recovery — so a fresh install grades backups from its first collection instead of waiting to be
  told how. Overrides ship empty; `data/backup_policy.example.json` has three worked ones.
- **`sync-config` names every catalogued file the node does not have.** The count was already in
  `totals["missing"]` and printed nowhere, so a node missing ten catalogued config files reported
  `ok` on every sync.
- **A SQL task can be fed by a Python program: `input_type`.** `script_type` goes on saying what
  the SQL half is (`single`/`array`/`folder`); the new `input_type` says where the task's rows come
  from — `none` (the default, and every task that came before) or `python`. A python task runs one
  program from `assets/tasks/python/`, reads a single JSON document from its stdout, and hands the
  rows to its own SQL as a bound `nvarchar(max)` parameter, in batches, through the same executor
  and the same credential as every other task. So data that starts in an HTTP API or a vendor
  export no longer needs a script outside db_ops holding its own copy of the connection. The
  program's contract is four lines and they are all refusals: one JSON object on stdout, rows as a
  list under `rows_path`, diagnostics on stderr, and exit 0 or the task fails having sent nothing
  (`accept_exit_codes` opts into a partial pull deliberately). See
  `assets/tasks/python/README.md` and `docs/05_sql_task_runner.md`.
- **`final_script_paths` on a SQL task: SQL that runs once, after the last batch.** A step that
  rolls the loaded rows onward is not a row consumer, and listed in `script_paths` it would run
  once per batch — 29 times for a window that arrives in 29 batches. It is handed no payload, for
  the same reason. A task without it plans exactly as before.
- **`backup-add` and `restore-add`** register one entry in `data/restore_config.json` from a JSON
  request object, the way `instance-add` registers a database. Both were hand-edits, and one field
  — `env_secrets` — could previously only be filled by writing a password into
  `secrets/secret_text.json` in the clear; give `env_secret_values` (or `password` /
  `sql_password` inside a restore's `source`/`target`) and it is encrypted straight into the store.
  What is written is loaded back through the app's own loader before it is committed, so a refusal
  names the field the scheduled run would have failed on. `cleanup_retention` stays required, in
  seconds, on every job and every restore entry.
- **`remote-credential-add`** registers a host's OS login — the `users.json` `remote_credentials`
  entry, the secret behind it, and the `cmd_access` block on the instance that names it. There was
  no command for this at all, so a machine registered with `instance-add` was a target nothing
  could log in to. It refuses the three ways the hand-edit went wrong: `method: "local"` pointed at
  a remote host (it reports the container's own CPU under that host's name), an ssh password with
  no explicit `auth_type` (it defaults to `key`, and a key-auth block resolves to no credential, so
  the password is never read), and `platform` written inside `cmd_access` instead of on the record.
- **`db use-store` can name the PostgreSQL store, not only select the backend.** `--host`,
  `--port`, `--database`, `--schema`, `--username` and `--password-ref` re-point the node in the
  same call, so moving one onto a store of its own — its own schema on the shared server, say — is
  a command rather than the hand-edit of `data/store_config.json` that `use-store` exists to
  remove. `connection_string` is rebuilt whenever the target moves: it is authoritative when
  non-empty, so changing `schema` beside it used to alter the breakdown and nothing about where
  the node actually wrote.
- **`instance-add` documents `db_type: "host"`**, the machine-with-no-database record. It always
  accepted one; its help listed only the four engines, so every host-only record in this estate had
  been hand-edited. It also parses `--key` / `--key-base64`, which its usage line has advertised
  since the day it was written and which were accepted and silently ignored — an operator who
  passed one got "no passphrase is available" while looking straight at it. A database `username`
  on a host record is now refused, naming `remote-credential-add` instead.

## [0.16.0] - 2026-09-12

### Changed

- **A registered instance now appears on the fleet inventory report.** The canonical
  `database-inventory.json` is seeded once and the health overlay only updates servers it already
  lists, so anything registered afterwards never reached the page — collected, alerted on, given its
  own index report, and invisible on the fleet. Every run now adopts what is missing. **On upgrade:**
  a server you deleted from that file by hand returns if it is still registered and enabled. Say it
  with `reports: {"enabled": false}` on the instance instead — that keeps it collected and off the
  page; `enabled: false` stops both.
- **`examples/` ships with the release**, to the public repository and to the PyPI sdist, and now
  contains `examples/showcase/` — real report pages from a live estate with every identifier
  replaced. A GitHub Pages workflow publishes them, because no HTML in a repository is viewable by
  clicking it.

### Added

- **The per-server index report is linked from every page's head.** It was being published nightly
  with nothing pointing at it.

### Fixed

- **`build-showcase` output renders.** It now copies the data a page fetches (`server-metrics.html`
  is one page and one `fetch` per server), never rewrites the page's own stylesheet, JSON keys or
  template-literal expressions, and reads object names from both shapes a report writes them in —
  so schema, table, index and stored-procedure names are scrubbed rather than shipped. Pages are
  named after the moment they state, in UTC.
- **`check-identifiers` no longer reads a measurement as a machine.** Its two-octet shorthand tier
  matched `"sharePct": 0.2` and `version: 2.53.1.0`; it now requires the shorthand to touch a name.
  A request's `allow` list applies to the address backstop as well.

### Changed

- **Every app command in the default schedule now ships active** — the inventory workflow, the web
  host and backup/restore included, which shipped off. On a root where `init` has run and nothing
  else, all of them finish `status=done` and report what is missing (no instance, no token, no
  restore entry) instead of failing. **On upgrade:** your existing `data/app_commands.json` is not
  touched; this changes what a new `init` writes. Set `active: false` for anything you do not want.
- **Telegram alerts are on by default for a new install** (`enabled: true` in the
  `telegram_config.json` that `init` writes). Storing the bot token and giving a group its level is
  all it takes; nothing is sent before both exist. **On upgrade:** your existing file is not touched.
- **`daemon --once` skips long-running services** (`timeout: 0`, e.g. the web host) and logs
  `long_running_service_not_run_by_once`. It used to start the web host and then wait for it for
  ever, which is why that command shipped off.

### Added

- **`db-ops telegram user-level --user @someone --level 100`** — give a Telegram user the level
  that lets them run commands. Every sender is recorded at level 0, so until now a new node answered
  its own operator with "Permission denied" and the only fix was editing `telegram_users.json`.
- **`python -m db_ops.common.cli secret-set -`** — store one secret (a bot token, an API key)
  encrypted, with no plaintext file on the way. The request is read from **stdin only**. Its answer
  warns when a later `encrypt-secret` would drop the secret — which, on a fresh node, it would.
- **Transaction log by database and Top queries on `server-metrics.html`**, under Workload. Two new
  SQL Server metrics, `PERFORMANCE_LOG_BY_DATABASE` (every 15 min) and `PERFORMANCE_TOP_QUERIES`
  (every 30 min): which database generates the log and how long its log writes take, and the top 20
  statements by CPU, duration, logical reads, physical reads, logical writes and executions per
  window. Read from `metric_results` only. No percentiles — the engine keeps none, and the page says
  so rather than approximating one.

### Fixed

- **Backup/restore on an install with nothing configured** failed every cycle with the error text
  `'prod_backup_share'`. It now reports "nothing configured" and finishes `done`; `init` writes an
  empty `data/restore_config.json`; `restores: []` is accepted. A manual restore command with no
  entry now says so instead of `IndexError`.
- **`workflow` raised `TypeError: run_workflow() got an unexpected keyword argument
  'delete_retention'`** on builds between the retention rename and its fix.
- **The inventory workflow seeds its canonical inventory from `data/db_instances.json`** on a node
  that has none, instead of failing with `[Errno 2]` and leaving `database-inventory.html` a 404. An
  explicit `--inventory` path that does not exist is still an error.

## [0.14.0] - 2026-09-09

### Added

- **Back, Skip and Cancel on every prompt of every Telegram conversation**, as buttons and as
  typed words. Cancel ends the run and executes nothing; Back re-asks the previous question; Skip
  is offered only where a step allows it. Before this, a value mistyped at step 4 of a 14-step
  workflow could not be taken back — the only remedies were finishing a wrong run or abandoning it.
- **Branching steps.** `"ask_when": {"parameter": "remote_auth", "equals": "secret_ref"}` asks a
  step only when an earlier answer matches, so a command stops asking questions that do not apply.
  A real `/spbot_create_db_docker` run had two of three credential answers as `-` for a credential
  that had already been given.
- A step schema that can grow: `input_type`, `options` (`{label, value}`), `allow_text_input`,
  `allow_skip`, `skip_value`. Buttons are a reply keyboard, so tapping and typing arrive the same
  way and nothing about update intake changed.
- **`telegram_workflow_steps`** — one row per asked step: the prompt shown, the options offered,
  the answer (masked for `secret` steps), how it arrived, and `status='active'` on exactly one row
  per run. Answers given inline are recorded too, as `answer_kind='inline'`. **Store schema 3 → 4;
  the table is created on first start and there is no migration to run.**
- **`db-ops db use-store sqlite|postgresql`** — points a node at its own store instead of the one
  its config bundle came from. `store_config.json` travels inside a bundle, so an import
  faithfully aims a machine that has never run at the shared production store, and every procedure
  that stood up a node used to end with "now edit that file by hand". The section not switched to
  is kept, so the way back is not a retyping exercise.
- **`db-ops control pull-node-config --from <node>/data [--merge-secrets]`** — carries back what a
  **local** node created. The bot and console create config on whichever node runs the estate;
  `deploy --merge` and `worker-pull-data-config` did this for the worker container over SSH, and a
  node that is a directory on a PC had no command. Same merge rules, because it is the same
  function underneath. `store_config.json` and `telegram_config.json` are never carried back: a
  node's store declaration and its `getUpdates` cursor are per-node state.

### Fixed

- **A pasted SQL body was silently mangled.** A `consume_rest` tail was rebuilt by joining shlex
  tokens with single spaces, so `WHERE name = 'Tan Thanh'` reached the CLI as
  `WHERE name = Tan Thanh`, and a multi-line paste was flattened until a `--` comment swallowed the
  rest of the statement. Both were silent: the query stayed valid, it was simply not the one
  anybody wrote. The tail is now taken from the raw message, byte for byte.
- **Answers are validated at the step they are given.** Validation ran only when the command
  finally executed, so a value mistyped at step 2 of a 14-step workflow was reported after step 14.

### Changed / breaking

- **`/spbot_create_db_docker` parameters were renumbered** (`remote_auth` inserted at position 10).
  Inline invocations written before this release have their later arguments shifted by one and
  **must be retyped**. Answering the prompts is unaffected, and `command_argv` / `conditional_args`
  are unchanged because everything reads parameters by name.
- Every conversation prompt gains a trailing line naming the words that work
  (`Type back / cancel at any point.`) and a keyboard. Any integration asserting the exact text of
  a prompt will see the extra line; the question itself is unchanged.
- An **optional** step is now asked when it declares `allow_skip: true`. Optional steps that do not
  declare it keep the previous behaviour of never being prompted for.

## [0.12.0] - 2026-09-08

### Added

- **`dbabrain` is now a console script**, alongside `db-ops`. The distribution is named `dbabrain`
  and the only command was `db-ops`, so the first thing anyone typed after `pip install dbabrain`
  answered "command not found" — in a directory holding `.venv` and nothing else.
- **`dbabrain guide`** prints the getting-started document and writes nothing. Until `init` runs
  there is no file to read.
- **A first-run banner.** Bare, with no tool root, the toolkit now says what to type instead of
  listing twelve apps that cannot run yet. `--help` and the in-a-tool-root listing are unchanged.
- The **sdist** now carries `docs/`, `README.md` and `CHANGELOG.md`.

### Fixed

- `AGENTS.md` — the only document a fresh install ships — claimed backup/restore validation, SLA
  checks, scheduled SQL, reports, provisioning and the web console were "not in this release". All
  six are in `db-ops --help`. It also never mentioned `timezone` (required since 0.10.0, and its
  absence silently moves schedules to UTC) or the daemon and `DB_OPS_NODE_ROLE=worker`, without
  which a reader ends with one manual collection and nothing scheduled.

### Known not to work

- The **wheel** still ships no `docs/`; `pip install` uses the wheel, so the full reference is a
  URL. Relocating `docs/` under the package is a refactor of 121 references, not a packaging line.

## [0.11.0] - 2026-09-08

### Added

- **`db-ops db backfill-from-sqlite --source-schema <name>`** — carry a stand-in node's history home
  when its store was another **schema** on this PostgreSQL server rather than a local SQLite file.
  `--source` (a file) and `--source-schema` are mutually exclusive and one is required.

  One command rather than two on purpose: the difficult part is not reading rows, it is that ids
  cannot be carried (every key is an identity column) so each child link must be rewritten through
  its parent's new mapping. `sla_results.sla_run_id` would be *rejected*; `metric_results.run_id`
  is unenforced and would be silently **wrong**. Those rules live once, in `TABLES`.

  The source session is opened `READ ONLY` — a bug that wrote to the store being read would be
  writing to one somebody is still deciding whether to trust.

  Refused, each verified: carrying a schema into itself (the watermark would come from the table
  being written), naming both sources, naming neither, and naming a schema when the destination is
  SQLite.

### Changed

Nothing an existing tool root must do. `--source <path>` behaves exactly as before. The command
keeps its `backfill-from-sqlite` name: `backfill-from-store` reads better, but the old name is in
the move procedure, in two dated run records and in operators' notes.

## [0.10.1] - 2026-09-07

### Fixed

- **`Run:` in every metrics report carried no offset** — `Run: 2026-09-07 14:44:14` reached Telegram
  as a wall clock on no named clock at all, which is exactly the defect 0.10.0 was written to
  remove. It borrowed the *column* renderer, which may omit the offset because a table header states
  it once. Found by reading the messages an upgraded node actually sent; no test asserted on it.
- The **maintenance-window refusal** named an hour and not a clock. When a tool blocks a host
  restart on the grounds of what time it is, that is the one thing it must not be vague about.
- The **restore-drill failure reason** rendered UTC while everything beside it rendered the
  operator's clock — correct, but costing the reader a conversion mid-CRITICAL.
- **`sre move-db-docker`** used the host clock for the moved image's tag and the manifest's
  `created_at`. Not scheduled and not silently wrong, but disagreeing with every other timestamp.

### Added

- A guard for the class, not the instance: `strftime("%Y-%m-%d %H:%M…")` with no offset now fails
  the suite. Two files are allowed, each named with its reason — the column renderer, and the
  retention cutoff, which is a comparison key rather than a rendered time.

## [0.10.0] - 2026-09-07

### Changed

- **BREAKING — add `timezone` to `config.json` before upgrading.** `time_window` bounds
  (`from_hour`, `to_hour`, `from_day`, ...) were evaluated in the node's *local* time; they are now
  evaluated in the timezone declared in `config.json`. The field defaults to `UTC` when absent, with
  a warning, and the tool still starts — so a root on a host set to `+07` that upgrades without
  adding it moves every hour-bounded schedule seven hours, silently. Set it to the zone the host was
  already on and behaviour is identical to 0.9.1. An IANA name (`Asia/Ho_Chi_Minh`) or a fixed
  offset (`+07:00`); `DB_OPS_TIMEZONE` overrides it per node.
- Every rendered timestamp now carries its offset, in one format: `2026-09-07 07:32:56 +07`. This
  replaces four spellings, including `UTC+07:00` in Telegram alerts and the report headers that
  printed a wall clock with no zone at all. **Stored timestamps are unchanged** — still UTC
  `%Y-%m-%dT%H:%M:%SZ` on both backends; nothing was migrated.
- `docker-compose.yml` and `docker-compose.runtime.yml` no longer pin `TZ`. That line was the real
  timezone configuration and it shipped in the published image; the `timezone` field replaces it.
- `tzdata` is now a core dependency — IANA names need a zone database and Windows ships none.
- `DbOpsStore.report_exists_on_local_date()` takes `utc_offset_minutes` with no default, replacing
  a `utc_offset_hours=7` default argument.

### Added

- `timezone` in `config.json`, and `db_ops/lib/timezone.py` as its single implementation.
- `runtime_nodes` (store schema 3, additive): which clock each node is running on. Master and worker
  share one store and each reads its own config, so nothing could answer "is the estate on one
  clock?".
- `common.cli timezone` reports this node's resolved zone and touches nothing;
  `db.cli timezone --record --list` writes it to `runtime_nodes` and reads the cluster back.

### Fixed

- A `+07` offset compiled into the reports app decided the backup-health window and its header.
- Report filename stamps came off the host clock while the row describing them was UTC.
- Log files carried two interleaved clocks: `logging`'s `asctime` was host-local while the daemon's
  own lines were not. The rotation boundary now agrees with both.
- Backup retention kept ~7 extra hours at `+07`: a UTC cutoff compared against server-local mtimes.
- Backup ages were measured host-local against server-local finish times.
- A backfilled report covered a UTC day rather than the operator's.
- `server_report.html` rendered one axis in the *viewer's browser* zone and one label in UTC.
- Six listings stripped the `Z` from a UTC timestamp and left an unlabelled wall clock.

### Documentation

- `docs/01_runtime_store.md` now states who creates what: SQLite creates its own file; PostgreSQL
  creates **neither** the database nor the schema and needs a login already in the secret store —
  it builds only its tables. The schema name is free; `db_ops` is a default, not a requirement.

## [0.9.1] - 2026-09-05

### Added

- **`db_ops up` in `self-status`** — how long the daemon of this tool root has been running, beside
  the machine's uptime `0.9.0` added. The question people ask `self-status` is about the
  installation, and that was the one it could not answer: it runs as a separate short-lived process
  and opens no store on purpose. The daemon now leaves a small state file in `runtime/`, and the
  reader believes it only while its pid is alive — a hard kill leaves the file behind, and trusting
  the timestamp alone would report a daemon as up since a stop days ago. Reports `running`,
  `not running` (stopped cleanly, or never run here), and `not running … pid is gone` (died without
  unwinding) as distinct answers. The line reads `not running` until the daemon is restarted on this
  version, because an older daemon never wrote the file.

### Fixed

- **`daemon --once` left its state file behind**, so the next reader would have called a deliberate
  single pass a daemon that died without unwinding.

## [0.9.0] - 2026-09-05

### Added

- **`uptime` in `db-ops common self-status` / `/spbot_self_status`** — how long the machine has been
  up, in hours to two places, with the instant it came up in UTC:
  `uptime    : 165.01 h  (host up since 2026-08-29T10:30:17Z)`. The report said which build, which
  machine and how much room was left, and not how long any of it had been standing. Read from
  `/proc/uptime`, falling back to `GetTickCount64` on Windows; a platform that can answer neither
  says `unavailable` rather than `0`. The line says **host** up since on purpose: this is the
  machine's clock, not the daemon's — `self-status` is a different process from the scheduler, and
  `ops-status` is what answers whether the apps have been running.

## [0.8.1] - 2026-09-05

### Fixed

- **The web console served nothing on Windows.** Two symlinks decide whether reports are
  reachable — the `/report_dba/` mount and the fixed `database-inventory.html` link — and both need
  a privilege an ordinary Windows account does not hold. Both failed, were logged as warnings, and
  **every** report URL answered 404, the timestamped ones included. Neither symlink is required
  now: the mount prefix is resolved in the request handler and the latest link falls back to a
  copy. Linux and Docker still use symlinks and are unchanged. Measured on four deployment shapes.
- **The latest-link refresh deleted the file it publishes.** It unlinked the existing entry before
  attempting the symlink, so on a platform that refuses one, each request for the link removed what
  was there and left nothing. "Already current" is decided before anything is removed now.
- **`restore-workflow --dry-run` deleted backup files.** The flag reached the restore step and not
  the delete step, which had no parameter to receive it, so all three delete engines removed files
  during a dry run. Found by dry running a real restore drill: 26 files, all past retention.
  `run_copy_backup` still has no `dry_run`, so a dry run does still copy — stated, not fixed.
- **`/spbot_list_my_commands` and `/spbot_list_sql_runs` replied twice** — the listing, then a JSON
  envelope repeating it — which put the reply over Telegram's 4096 limit and split it in two. Both
  take `"format": "txt"` now, as every `common/cli` command already did.

## [0.8.0] - 2026-09-05

### Added

- **`/spbot_list_my_commands` — your own last 10 commands, each as one line you can run again.**
  Repeating a command meant scrolling the chat for arguments that came from a listing (`sql_id`,
  `server_id`, a date range), and for a command answered one prompt at a time there was nothing to
  scroll to: the message that started it says `/spbot_run_sql_task` and nothing else, while the
  `18` and the `0 30` are separate messages that look like conversation. The line is rebuilt from
  the answers in argument order, so `/spbot_run_sql_task 18 0 30` comes back whole. Distinct by
  that line with repeats counted, private chat only (the history spans every chat), and prompts
  that were never answered are skipped and counted rather than offered as half a command.
  Also available as `db-ops db telegram-command-history '{"user_id": "...", "limit": 10}'`.
- **`db-ops db backfill-from-sqlite --source <store> [--plan-only]`** — carry the history a
  stand-in node wrote to a local SQLite store back into the shared one. When the worker is
  stopped and the estate runs from a laptop or a fresh install, the work is real but the record
  of it lands where nobody queries it. Ids are not carried: every key is an identity column, so
  parents are written first and each child is rewritten through the old-to-new mapping before it
  lands — carrying `metric_results.run_id` verbatim would be *accepted* and point at somebody
  else's run. The window is the destination's own newest row per table, so a repeat run carries
  nothing and an interrupted one is finished by running it again.

## [0.7.2] - 2026-09-05

### Fixed

- **The identifier scan reported a tree as clean while a real machine name was in it.** Between
  knowing a term and reporting it there were four filters, and each dropped something real:
  a composite value (`server_name` is `HOST\INSTANCE`) was searched for only as the pair, so prose
  naming the machine on its own matched nothing; the `review` tier was excluded from the printed
  report as well as from the refusal; `unrecognised_addresses` was collected and never printed;
  and `SKIP_DIRS` was matched against the whole absolute path, so scanning a tree that merely lives
  under a directory called `build`, `dist` or `deploy` opened no file and reported no hits.
  All four are closed. A scan that opens **zero files now refuses**, the same rule the module
  already applied to having zero terms and for the reason it states: silence must not read as
  clean. Teaching it to split composite values added five hostnames it had never known, and its
  first run after the fix refused the tree and named a file a hand search had missed.
- Values scrubbed from the shipped surface: a machine name in a collector comment, in three tests
  and in one component doc; two database names used as sample rows; and an estate's routed subnets
  used as network fixtures — moved off those ranges while staying inside Docker's default pool,
  because that containment is what those tests assert. The scanner's own comment no longer names
  real databases to explain why its tiers exist.


## [0.7.1] - 2026-09-05

### Fixed

- `job_runs` never pruned. The archive sweep moves aged rows into `job_runs_history` and then
  deletes them, but `app_command_requests.job_run_id` is a foreign key with no `ON DELETE`, so a
  single finished "run now" request pointing into the batch failed the whole delete. The daemon
  swallows a failed sweep on purpose — housekeeping must not stop the scheduler — so the busiest
  table in the store stopped pruning and reported it only in one log line per sweep interval. The
  referencing requests now move into `app_command_requests_history` in the same transaction, before
  the runs they name. Nothing is lost: the record of who asked for a run outlives the run, which is
  what it is for.
- ...and it still never pruned, because the archive table did not exist yet. `RunRequestStore`
  creates `app_command_requests_history`, but only when the console runs, and the daemon's sweep
  does not run the console — so every store that had used the console on an earlier build had the
  requests table, the foreign key, and no archive, and the fix above read that as "nothing to
  move". Measured on both live stores. The sweep now creates the table when it finds one missing,
  once before the first batch rather than inside one. **Both backends behaved identically here** —
  SQLite refuses the delete with `FOREIGN KEY constraint failed` exactly as PostgreSQL refuses it
  with `23503`.
- A WinRM failure no longer reads as the host's fault when the cause is a missing dependency.
  Without the `[winrm]` extra there is no `pypsrp`, and `remote_exec` falls back to driving
  `Invoke-Command` through a local PowerShell — which cannot authenticate to some Windows hosts
  and hands back Windows' own wording (`0x8009030e ... A specified logon session does not exist`,
  *"add the server name to the TrustedHosts list"*). Nothing said the call had run on the weaker
  of two backends. It cost one estate two days of backups on an instance whose WinRM was working
  the whole time. The fallback now appends one line naming the extra to install, and only when it
  fails to authenticate. `docs/installation.md` now says to name every transport the estate uses,
  not just its databases.
- The daily-report guard raised on PostgreSQL. `report_exists_on_local_date` compared with
  SQLite's `datetime(created_at, '+7 hours')`, which PostgreSQL has no equivalent for and the
  dialect translator does not rewrite, so `db-ops reports create-backup-health-report` without
  `--force` failed with `42883 function datetime(text, unknown) does not exist` on a PostgreSQL
  store while working on SQLite. The local day is now computed in Python and bound as a plain UTC
  range — the same answer on both engines, and one an index on `created_at` can serve. A
  `local_date` that is not a date is now refused rather than answered `False`, because "no report
  today" is the answer that lets a duplicate out.

## [0.7.0] - 2026-09-04

### Added

- `db-ops common authorize`: the confirmation gate on its own, for a caller that performs the work
  itself. How hard an operation is to confirm still comes from `emergency_operations.json`, and an
  operation that file does not list costs two answers rather than none.
- `run-sql-task` is a named operation at level 50: one typed `yes`, with a prompt that names the
  task, how many targets it will touch and whether the task is inactive.

### Changed

- **A forced SQL task run is refused unless it is confirmed.** `run-sql-id --force` asks at a
  terminal, accepts `--confirm yes` when a human answered elsewhere (how the chat command passes
  the reply it collected), and **requires `--assume-yes` when nothing can be asked** — so a script
  that forces a task from a scheduler must add that flag or it will now stop. The scheduled scan is
  unaffected and `--dry-run` is never asked.
- The shipped `/spbot_run_sql_task` moves to clearance 50 and takes a `confirm` argument, typed
  between the id and the task's own values: `/spbot_run_sql_task <sql_id> yes [values]`. Sending the
  id alone still asks one question at a time.

### Fixed

- The clearance check for `/spbot_run_sql_task` asserted that every command able to execute SQL
  carried the same number, so tightening one of them turned the suite red on a correct change. It
  now asserts the floor and the ordering, which tuning cannot break.
- An abandoned SQL task run stayed `running` for good once a later run replaced it: the sweep read
  the latest row per task rather than every run that never ended, so a death inside the target's
  timeout window became invisible. It now judges every `running` row on its own age. The alert
  carries both the run's start and the time the message was written, UTC with the offset shown.
- Every confirmed Telegram command was refused on a fresh install (v0.4.0-v0.6.0): `init` never
  wrote `emergency_operations.json` and the package carried none, so each operation was priced at
  the strictest level - two answers - while the commands collect one. The ladder now ships, `init`
  writes it, and the gate falls back to the packaged copy when a tool root has none.
- `export-public` deleted the target's `.git` when its identifier scan refused the tree, taking the
  history and the remote of the repository it was exporting into. A refusal now empties the copy
  and keeps the repository; a target that is not a repository is still removed outright.

## [0.6.0] - 2026-09-04

### Added

- `db-ops db sql-run-history` and Telegram `/spbot_list_sql_runs`: the most recent SQL task runs and
  how each ended, newest first, with the reason for any that failed. `list-tasks` says what is
  configured; this says what actually ran. Reads `sql_runs` through the shared `common` layer.
- `db-ops common self-status` and Telegram `/spbot_self_status`: what this installation is and how
  much room it has left - distribution (published `dbabrain` vs a private `db_ops` build) and
  version, Docker vs OS and which OS, host/ip, node role, store, cpu, memory, disk. Reads itself, so
  it answers even when the store is down; memory names its source (cgroup vs the host's `/proc`).

### Fixed

- `import-data` refuses to unpack an estate into `site-packages` when no `--root` is given, instead
  of writing it there and printing `imported into …/site-packages`. Names the directory and both
  ways forward.
- `import-data` reports, at import time, when every command in the imported schedule is for a
  `node_role` this process does not have (a worker estate imported onto a default `master` process
  would otherwise start and run nothing).
- A legacy-TLS connection failure now names its real cause - the TLS policy of the machine running
  the toolkit, not the instance or credential - and the two settings that fix it, with a distinct
  message for the `MinProtocol = TLSv1.0` spelling trap that breaks every connection on OpenSSL 3.5.
- The container image sets `MinProtocol = TLSv1` (was `TLSv1.0`, which OpenSSL 3.5 rejects).

### Changed

- `db-ops init` writes 28 Telegram commands (was 26).
- `docs/installation.md` documents the OpenSSL TLS-1.0 prerequisite for monitoring old SQL Server
  instances from a pip install on Linux (the container has always done this at build time).

## [0.5.0] - 2026-09-03

### Added

- Three collectors that record cumulative counters and grade nothing:
  `PERFORMANCE_WORKLOAD_COUNTERS` (900 s, `sys.dm_os_performance_counters` +
  `sys.dm_resource_governor_resource_pools` + `sys.dm_io_virtual_file_stats`),
  `PERFORMANCE_WAIT_TOTALS` (900 s, `sys.dm_os_wait_stats`, a fixed watch list) and
  `PERFORMANCE_QUERY_STATS_TOTALS` (1800 s, `sys.dm_exec_query_stats`). The catalogue goes from
  90 metrics to 93.
- A workload section on both report pages, built from `db_ops/reports/workload.py`: latest
  interval, last hour and last 24 hours on `server-metrics.html`, a per-server chip strip on
  `database-inventory.html`. Each header states the span that was measured, not the one asked
  for. It answers "how much did this instance do in the last hour", which no page could answer
  before — every counting DMV reports a total since the engine started.
- `db_ops/lib/interval_rates.py` differences two stored samples. A pair whose `counters_since`
  markers disagree is refused: after a restart the totals begin at zero, and a delta across one
  is the new absolute value. No pair, no column.
- `019_sqlserver_io_latency` reports bytes read and written, not only operation counts.

### Fixed

- A SQL task run whose process was killed now alerts. `mark_stale_running_sql_runs` closed the
  run out as `error` and logged it, and nothing else — `alert_on_error` was only wired into the
  exception handler a killed process never reaches. The message says the SQL may still be
  executing on the server, which is what a reaped run leaves behind.
- `as_epoch` was defined twice, byte for byte, in `capacity_forecast` and `interval_rates`. It is
  `db_ops.lib.coerce.as_epoch` now.
- The stdin JSON contract tests handed the CLIs an `io.StringIO`, which has no `.buffer` — the
  attribute the pinned UTF-8 read needs. CI was red on 3.12 and 3.13; the stand-in is now a text
  stream over bytes.
- The encoding-mismatch test wrote a payload cp1252 cannot represent, which raised on Linux and
  deadlocked on Windows (the stdin writer thread dies without closing the child's stdin). It now
  encodes the payload itself, and asserts the failure the estate actually hit: an em dash sent as
  `0x97` and refused by a UTF-8 reader.

## [0.4.3] - 2026-08-27

### Added

- `db-ops export-data` / `db-ops import-data` — write a whole estate's configuration to one JSON
  file and apply it on another machine. What travels comes from `data/data_files.json`. The secret
  store crosses as ciphertext; the passphrase is not in the file, so the receiving machine supplies
  `DB_OPS_SECRET_KEY` itself. Every entry carries a sha256 and the bundle is verified before
  anything is written, so a truncated transfer leaves the target untouched. `--plan` changes
  nothing.
- `data/data_files.json` — the inventory of `data/`: every live file, its owning app, and how it
  moves between master and worker. `deploy`, `worker-pull-data-config` and the merges read it
  first, and a file that is not listed does not travel in either direction.
- `json` as a SQL task `output.format`.
- `worker-status` reports container network reservations: `HIJACK` when a monitored address sits
  inside a container bridge, `OVERLAP` when a routed range does, `UNCONFINED` when Docker chose a
  network rather than you. Declare yours in `data/network_reservations.json`; the example explains
  what to put there.
- Six commands now ship that previously did not: `/spbot_start_job`, `/spbot_disable_job`,
  `/spbot_restart_server`, `/spbot_shrink_log`, `/spbot_trace_session`, `/spbot_list_metrics`.
- `MAINTENANCE_STATISTICS_AGE` grades its finding in a summary row instead of emitting every stale
  object at `WARNING`, and names the bands (`over_90d`, `stale_and_modified`).
- `SQLSERVER_WAIT_STATS` measures the interval between passes instead of the total since the engine
  started.

### Fixed

- `/spbot_kill_spid` sent `{"session_id": N}` where `common.cli kill-spid` takes `{"spid": N}`, so
  the shipped command failed in every installation.
- A detached background command that finished was reported as `Exit code: 1` on Windows, because
  the poller could not read the exit code of a process whose PID had been released and returned a
  fixed value. The command records its own code now, and "not recorded" reads as finished.
- `db_ops.control.deploy` could not be imported on a fresh install: it read `data/data_files.json`
  at import time.
- The `config_catalog.json` written by `db-ops init` was two entries behind, so a fresh install's
  console never showed network reservations.
- `db-ops init` wrote `data/ops_status_request.json`, which no manifest listed, so nothing carried
  it.
- The daemon ignored `--key-base64` when `DB_OPS_SECRET_KEY` was already in its environment.
- `APP-CONTROL` failed every cycle on Windows: its command wrapped inline JSON in POSIX single
  quotes, which `cmd.exe` passes through literally.

### Changed

- **`output` and `notify` are now required on every entry in `sql_targets.json`.** An absent
  `output` used to mean `plain`, and a target without one is refused now. Add
  `{"format": "plain", "telegram_chat": "sql", "chat_id": ""}` to reproduce the old behaviour.
  Tasks registered through `db-ops common add-sql` already have both.
- `/spbot_trace_session` takes a server and a database as its first two arguments; it had them
  fixed in its own configuration.

### Removed

- `/spbot_json_exp_ticket_detail`, which pinned one installation's `--sql-id 14` in its own
  arguments. Use `/spbot_run_sql_task <id>` with that task's `output.format` set to `json`.


## [0.4.2] - 2026-08-25

### Added

- `db-ops common check-secret-literals` — scans files for literal values held in the secret store.
  The store is decrypted and its values are matched exactly; a finding reports the ref, the file and
  the line, and never the value. A passphrase is required; without one the command exits with an
  error rather than reporting a result.

### Fixed

- `spbot_create_db_docker` and `spbot_report_inventory` contained a hard-coded worker address. Both
  now resolve `{worker_host}` from `config.json`, and render it empty when no worker is configured.
  An existing `data/telegram_support_commands.json` is not modified.
- `check-identifiers` did not match names of the form `<name>_<octet>_<octet>`, because `_` was
  treated as a word boundary. The boundary now excludes an adjacent digit, and a separator followed
  by a digit.
- `data/telegram_groups.example.json` now ships placeholder group ids and titles.

## [0.4.1] - 2026-08-24

### Fixed

- `check-identifiers` did not read `.html` or `.j2` files, which were absent from its extension
  list, so report templates were not scanned. Both types are now included.
- `check-identifiers` matched full addresses only. It now also derives and matches the two-octet
  short form, bounded so that it does not match inside the address it was derived from.
- A Telegram command tied to a single instance was removed from the catalogue written by
  `db-ops init` and from its example copy.

## [0.4.0] - 2026-08-24

### Added

- `db-ops common copy-schema` — reproduce one SQL Server schema on another instance.

### Fixed

- Six of the fourteen packages could not complete a scheduled cycle on a clean install. All
  fourteen now run from a fresh tool root.
- `db-ops init` did not write `webhost_config.json` or `data/config_catalog.json`, so the web
  console rendered no applications. Both are now written, and an empty dashboard names the command
  that populates it. (Listed under `[0.3.4]` below, which was never published; the fix was released
  here.)
- `db-ops daemon --once` did not return, because the default schedule enabled the web console.
- `sla validate` and `sql-tasks` failed to start when their configuration files were absent.
- Telegram polling failed once per second when unconfigured, because `db-ops init` wrote a
  placeholder token ref instead of leaving it unset.
- `ops-status` failed on Windows, where its scheduled command quoted the request in single quotes.
- `control inventory-summary` raised `FileNotFoundError` for a file it should report as absent.
- Shipped examples now use documentation-range addresses and placeholder names.

### Changed

- The default schedule enables six commands and disables three. Backup/restore and the inventory
  commands require configuration that does not exist on a fresh install.

## [0.3.4] - 2026-08-24

### Fixed

- **The web console showed no apps at all on a fresh install.** Five zeroed tiles and "nothing is
  failing" — which is what a healthy console with nothing wrong looks like, so it did not read as a
  fault. Nothing was wrong with the data: `db-ops init` wrote nine app commands, all active.

  The console reads its layout from `webhost_config.json` **through the config store**, not from
  `data/` directly, and `init` did not write that file — so there were no blocks to hang the
  commands off, and the dashboard came out empty. The repair, `db-ops db sync-config`, then refused
  outright because `data/config_catalog.json` was missing too. The console could neither be
  populated nor say why.

  `init` writes both now (14 files, up from 12), and an empty dashboard says which command fills it
  instead of rendering zeros — for the tool roots created before this release, which stay empty.

## [0.3.3] - 2026-08-23

Three defects that only appeared when the **scheduler** ran the commands. Every one of them worked
when run by hand, which is why none had been caught: measured by installing the wheel into an empty
virtualenv, pointing it at a database, and starting `db-ops daemon`.

### Fixed

- **The daemon ran the wrong Python.** Every scheduled command begins `python -m db_ops...`, which
  resolves through `PATH` - and `PATH` is not where the toolkit is installed. After `pip install`
  into a virtualenv, the daemon started from the venv while its children got a system Python
  without the package, so all of them failed with `ModuleNotFoundError: No module named 'db_ops'`,
  once a minute, in a child process whose output nobody watches. A bare `python` now becomes the
  interpreter the daemon is running under; a command naming a specific interpreter is left alone.
- **`db-ops init` wrote one of the four files the daemon needs.** `reports_config.json`,
  `telegram_support_commands.json` and `app_commands.json` were missing, so scheduled reports and
  the Telegram workflow failed every cycle on a missing file. All four now ship as package data
  beside the component that owns them, and `init` writes them.
- **The shipped `app_commands.example.json` could not run on one machine.** Every entry was
  `node_role: "worker"` and a default daemon is `master`, so a single-machine install ticked
  forever with `active_commands=0` and no explanation. The example says `"all"` now, and when a
  daemon has nothing to run it says which of the three reasons it is, and names the fix.

## [0.3.2] - 2026-08-23

### Added

- **The distribution is now the whole toolkit: all fourteen packages.** `control` was the last one
  withheld — it builds and deploys the toolkit to another node, bumps the version, and runs the
  export that produces this repository. `db-ops` gains `bump-version`, `build-image`, `deploy`,
  `worker-status` and the inventory commands.
- **`db_ops/sre/data_folder/install_sql_server.example.json`** — a documented input for the
  SQL Server Always On lab script, using documentation-range addresses and a
  `sudo_password_ref` into the secret store. It is the script's default, replacing a captured
  record of one real install that could not ship.

### Changed

- **`export-public` reports a skipped identifier scan instead of raising.** With no inventory to
  derive search terms from, the scanner refuses rather than calling a tree clean on the strength
  of having looked for nothing — correct, and in a fresh checkout it is the normal case. It now
  says the copy was written and nothing was verified, rather than printing a traceback after a
  successful export.

## [0.3.1] - 2026-08-23

### Added

- **A release now publishes a container image** to `ghcr.io/tanthanhkaka01/dbabrain`, tagged
  `X.Y.Z`, `X.Y` and `latest` — `latest` follows a real release and never a prerelease. Until now a
  `v*` tag published to PyPI and produced no image, while the documentation described
  `docker run ghcr.io/.../dbabrain:<v>` as a way to use the toolkit. The job checks the image it
  just pushed: it runs, and it does not run as root.
- **`docker run <image> --help`** prints what the image can do. It used to fall through to
  `exec --help` and die on "command not found" — the first documented command failing.
- **A password in `sre_config.json` can live in the secret store.** `<name>_password_ref` (a store
  key) and `<name>_password_env` (an environment variable) are read alongside the literal, in that
  precedence. The literal still works: these values configure a lab machine that is created and
  destroyed. The case it did not cover is the lab that gets kept.

### Fixed

- **The image carried a stale second copy of the package.** `pip install .` runs the build backend
  in-tree, leaving `build/lib/db_ops` on the import path inside the image. Removed in the same
  layer.

## [0.3.0] - 2026-08-23

### Added

- **`db-ops init` now writes the whole metric catalogue — 90 metrics, up from three.** The
  collectors were always in the wheel (150 SQL queries, 29 shell and PowerShell scripts); nothing
  named them, so an installed package carried every Oracle, MySQL, PostgreSQL, Docker and OS
  collector on disk and could reach none of them. The full catalogue ships as package data and is
  what a first run gets.
- **The 14 OS metrics are reachable, and documented.** CPU, memory, disk, uptime, load, service
  state, listening ports, time sync, top processes — none of which need a database credential or a
  database at all. They need `cmd_access` on the target; `first_run.md` §2.8 has the SSH and WinRM
  shapes, verified end to end from a bare `init` against a live host.

### Changed

- **The container image runs as a normal user (uid 10001), not root.** A monitoring daemon needs no
  privilege in its container. Bind-mounted directories have to be writable by that user — `chown -R
  10001:10001 data logs runtime` — or run with `--user 0:0` to keep the previous behaviour. An
  unwritable mount is now reported by name before anything starts.
- **The image installs the package instead of only copying it**, so `db-ops` is on the PATH and
  every command in the documentation works from any directory in the container. Previously they
  worked only from the directory the daemon starts in, which is not where a reader would be.

### Fixed

- **Two errors on the OS-metric path now name the setting and the fix.** SSH `auth_type` defaults
  to `key`, so a `cmd_access` block with a password and no `auth_type` sent no credential at all
  and failed with paramiko's `No authentication methods available` — which reads as a server
  refusing you. It now says a credential was not sent, and which field to set. Likewise a target
  missing `platform` failed with `Target platform is required for cmd metric` without saying that
  the field goes on the instance rather than inside `cmd_access`.

## [0.2.1] - 2026-08-23

Three things that only appeared once `v0.2.0`'s packages were built and tested on Linux, which is
where this toolkit actually runs.

### Fixed

- **Restore paths on a Linux orchestrator were built with the wrong separator.** A path naming a
  location on a Windows VM — the import share, the data file to restore to, the `robocopy /LOG:`
  target — was joined with the *local* separator, so on a Linux worker it came out as
  `E:\SQLBK_IMPORT/APPDB/FULL/latest.bak`. Windows tolerates that; a tool given it as an argument
  need not. Those joins are now `PureWindowsPath`, which is the type that means "a Windows path,
  wherever this is running".
- The web console listed every app the configuration described, whether or not it was installed —
  so a distribution carrying a subset offered pages that could not open.
- The secret scan reported a key-derivation cost parameter as a leaked key. `.gitleaks.toml` now
  carries that allowance, scoped to the constant's own name and with its reason written out, so a
  real secret in the same file is still found.

## [0.2.0] - 2026-08-23

**The whole toolkit ships.** `v0.1.0` claimed one path — one SQL Server, metrics, a Telegram alert
— and carried the seven packages that path needed. This release carries twelve more capabilities
that were already written and already tested, and were held back only because a first release is
easier to stand behind when it claims less.

### Added

- **Scheduled reporting** (`db-ops reports`) — turns collected metrics into periodic reports and
  queues them for delivery, deduplicating and splitting messages over Telegram's length limit.
- **Backup and restore validation** (`db-ops backup-restore`) — runs backups from a declared
  policy and *proves* them by restoring, including point-in-time where the engine supports it.
- **SLA/SLO evaluation** (`db-ops sla`) — checks objectives against real measurement history rather
  than against a promise.
- **Scheduled SQL tasks** (`db-ops sql-tasks`) — your own SQL, per target, on a window.
- **The SRE toolkit** (`db-ops sre`) — host provisioning, Ansible and VMware automation, and
  database-in-Docker for building the lab you test restores against.
- **The web console and report host** (`db-ops webhost`) — serves the generated reports over HTTP
  and a console that edits configuration and runs an app on demand.
- Documentation for all of it: the seven per-component pages that were held back ship with their
  components.

### Changed

- The distribution is no longer thin. One package is still withheld and will stay withheld:
  `control`, which builds and deploys the master/worker pair and contains the export that produces
  this repository. The thing that makes the public tree does not belong in it.

### Fixed

- The report and automation templates now travel with the wheel. Twenty-seven `.j2` and `.html`
  files were being refused as unrecognised binaries, and without them `reports` renders a blank
  page and the Docker/Ansible automation writes empty files.
- The shipped example configuration no longer contradicts itself: the backup and SQL-task examples
  route to Telegram levels the example `telegram_config.json` did not define, so the example set
  could not be loaded as a set.
- The shipped metric catalogue describes the collectors the package actually carries — ninety
  metrics, not ten.

## [0.1.1] - 2026-08-22

Three defects in the **first two commands anybody runs**, all found by installing `0.1.0` from PyPI
into an empty directory and following the `AGENTS.md` that `db-ops init` writes there.

### Fixed

- **`AGENTS.md` documented the wrong shape for `secrets/secret_text.json`.** It showed
  `{"secrets": {"REF": "..."}}`; the file is flat — `{"REF": "the secret"}` — which is what the
  scaffolded file itself says. Following the guide produced a store with nothing usable in it.
- **`encrypt-secret` accepted that wrong shape and reported success.** It stringified the nested
  object into a single secret named `secrets` and printed `Encrypted 1 secret(s)`; the failure then
  surfaced two commands later as `Password ref not found`, naming a reference the plaintext file
  appears to define. It now refuses the file and shows the shape it needs.
- **`check-credentials` reported a pass for having checked nothing.** Given `--key-base64` — which
  every other command accepts — it read the flag as a folder name, walked a directory that does not
  exist, and printed `checked 0 target(s); 0 without a resolvable credential`. It now refuses a flag
  where a folder belongs, and refuses a folder that is not there. It needs no passphrase: it reads
  the store through the same resolution as everything else.

## [0.1.0] - 2026-08-22

**The first release.** One database engine claimed — SQL Server — and one path proven end to end:
install, `db-ops init`, describe one instance in JSON, collect metrics, send the finding to
Telegram. Oracle, PostgreSQL and MySQL collectors ship and are documented, but SQL Server is what
`v0.1.0` says it does.

The apps this release does **not** carry — scheduled reporting, backup/restore drills, SLA
checking, SQL task running, the SRE lab builder and the web console — are the `v0.2.0` scope. Where
the documentation names one, it says so.

> **Verified, not asserted.** The suite is green — 2,895 passed, 0 failed — on Python 3.11, 3.12
> and 3.13, with nothing skipped. The monitoring path was run end to end against a real SQL Server
> and against a throwaway container: install, `db-ops init`, one instance, metrics collected, the
> finding delivered to Telegram. The least-privilege grants in `docs/security.md` were measured
> against live instances of all four engines rather than read off the collector SQL.

### Added

- **`db-ops init`** — the first command anybody runs. Turns a directory into a working tool root:
  a SQLite store, an empty inventory, a starter metric catalogue, and an `AGENTS.md` next to the
  JSON explaining what to put in each file. Without it the toolkit could be installed and not
  started.
- **`db-ops encrypt-secret`** — turn `secrets/secret_text.json` into the store the toolkit reads.
  It was previously only in the deploy tooling, which this distribution does not ship.
- The store defaults to **SQLite** on a first run, so nothing has to be installed to hold the
  results of monitoring. Moving to PostgreSQL is an edit in `data/store_config.json`.

- Apache-2.0 `LICENSE` and `NOTICE`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, this
  changelog, and `.env.example` — the project-governance set required before the first public
  release.
- `pyproject.toml`: the toolkit is installable. Database drivers moved behind extras
  (`[mssql]`, `[oracle]`, `[postgres]`, `[mysql]`, `[ssh]`, `[winrm]`, `[all]`), so an install
  no longer drags in an ODBC driver and an Oracle client for someone who runs only PostgreSQL.
- `DB_OPS_HOME` and `DB_OPS_DATA_DIR` for telling an installed copy where its configuration is.

### Fixed

- **The package now requires Python 3.12, and 3.11 is no longer claimed.** It never worked: the CSV
  writer uses `csv.QUOTE_STRINGS`, which arrived in 3.12, so every CSV export raised
  `AttributeError` on 3.11. The floor was a policy choice; the test matrix ran on it and disagreed.
- The test suite passes on a clean install. Ten tests failed because they read configuration files
  this distribution does not ship. Eight of them were asking *is my configuration still correct* —
  a question only the maintainer's estate can answer — and have moved to a suite that stays there;
  the other two were fixed, and still ship. CI runs the whole suite on 3.11, 3.12 and 3.13 with
  nothing skipped and nothing allowed to fail.
- The documented first run could not be completed. Two commands the guides told you to run are not
  in this distribution: `db_ops.control.cli encrypt-secret-text`, which moved to
  `db-ops encrypt-secret`, and `db_ops.reports.cli queue-metrics-reports`, whose app is not shipped
  yet — so the alert step failed whichever spelling you used. The guides now name what exists, and
  say plainly that the scheduled reporting path arrives in `v0.2.0`.
- **Alerts have a supported path again**: `db-ops metrics alert-summary` builds the text from the
  results already collected — it reads the store, not the instance, so it needs no passphrase and
  costs the monitored server nothing — and `db-ops telegram send-message` sends it.
- `db-ops init` printed a next step that fails. It suggested
  `db-ops metrics collect --key-base64 …`, but the key is parsed by the app rather than by its
  subcommand, so it errored with `unrecognized arguments` — a wrong position reported as a wrong
  flag. It now prints the form that works.
- An installed copy could not find its configuration. The tool derived its project root from the
  package's own file path, which is correct only when the package sits beside `data/` — true in a
  checkout and in the container, false for every `pip install`, where it resolved to
  `site-packages/data`. The root is now resolved as: `DB_OPS_HOME`, then the working directory if
  it holds `data/` or `config.json`, then the package location as a fallback. Checkout and
  container behaviour is unchanged.
- Documentation examples throughout the code now use the addresses RFC 5737 reserves for
  documentation, instead of addresses from a private range that a reader cannot tell apart from
  their own network.
- Report links no longer default to one particular server. `report_base_url` had a built-in
  fallback pointing at a real internal host, so an install that never configured it produced links
  that resolved and were wrong. Unset now means unset: HTML pages use relative hrefs and chat
  messages omit the link.
- The Oracle bridge reads its shared secret from the environment variable named by
  `sql_access.secret_ref`, the same convention the rest of the toolkit uses. It previously read one
  fixed variable name, which meant a second bridge on a second host could not be given its own
  secret.
- Inventory pages no longer hide servers nobody asked them to hide. A subnet prefix was a constant
  in the rendering library, so every inventory page silently dropped those servers with nothing on
  the page saying so. The default now hides nothing; set `inventory_exclude_ip_prefixes` in
  `reports_config.json` to exclude a range deliberately.
- Ten further modules resolved their own default config, log and runtime paths the same way, so
  each of them pointed into the install directory too: the restore config, the SLA policies, the
  metric definitions, the Telegram support commands, the runtime log, the schema export directory
  and the working directory of two subprocess calls. All of them now share the one resolution.

[2.7.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.6.0...v2.7.0
[2.6.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.1.0...v2.6.0
[2.1.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.5.0...v2.0.0
[1.5.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.41.0...v1.0.0
[0.41.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.39.0...v0.41.0
[0.39.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.38.0...v0.39.0
[0.38.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.36.0...v0.38.0
[0.36.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.35.0...v0.36.0
[0.35.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.34.0...v0.35.0
[0.34.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.30.0...v0.34.0
[0.30.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.29.0...v0.30.0
[0.29.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.28.0...v0.29.0
[0.28.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.27.0...v0.28.0
[0.27.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.26.0...v0.27.0
[0.26.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.25.0...v0.26.0
[0.25.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.23.0...v0.24.0
[0.23.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.21.0...v0.23.0
[0.21.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.17.0...v0.19.0
[0.17.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.14.0...v0.16.0
[0.14.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.12.0...v0.14.0
[0.12.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.10.1...v0.11.0
[0.10.1]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.9.1...v0.10.0
[0.9.1]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.9.0...v0.9.1
[0.9.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.7.2...v0.8.0
[0.7.2]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.4.3...v0.5.0
[0.4.3]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.3.3...v0.4.0
[0.3.3]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/tanthanhkaka01/dba-brain/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/tanthanhkaka01/dba-brain/releases/tag/v0.1.0
