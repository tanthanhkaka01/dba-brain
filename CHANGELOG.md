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

[Unreleased]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.5.0...HEAD
[1.5.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.1.0...v1.2.0
