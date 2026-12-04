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

[Unreleased]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.0.0...HEAD
[2.0.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.5.0...v2.0.0
[1.5.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.2.0...v1.3.0
