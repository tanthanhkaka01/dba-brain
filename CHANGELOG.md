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

[Unreleased]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.4.0...HEAD
[1.4.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v1.0.0...v1.1.0
