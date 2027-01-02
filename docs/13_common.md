# 13. Common (shared operations)

`dbabrain/common/` is where the toolkit **does** things: reach a host, run SQL against one database,
move a file, rotate a credential, patch an instance, ask before something irreversible. It holds
no app of its own — it is the layer every app acts *through*, which is why no app has to import
another and why one operation has one implementation instead of five that have drifted.

> **Apps do not import this layer. They run it as a CLI.**
> `python -m dbabrain.common.cli <command> '<json>'`

That is the rule, not a convention, and it is guarded by
`tests/tree/test_app_common_imports.py`. An operation can be a process, and putting it across a process
boundary is what forces the request to be a complete, inspectable JSON object and the answer to be
a response envelope — which is what lets the same call serve a scheduled run, a chat command and a
one-off recovery against a machine that is in no inventory at all.

**One named exception**: `lib.data_sources` is imported, because it is the single reader of the
`data/` folder and routing a configuration read through a subprocess would cost every caller a
process and buy nothing.

**The mirror of this layer is `lib` (ORD 14)**, which may only ever be *imported* and never run.
The split is by what a thing is: `common` **does**, `lib` **decides**. If you are looking for time
windows, severity classification, notify routing, formatting or any other pure rule, it moved to
[`14_lib.md`](./14_lib.md) and is not here.

---

## What `common` is for

**Most of `dbabrain/common/` is a library: built and shipped on its own, it runs anywhere with
nothing beside it — no `data/`, no `config.json`, no repo layout.** That is the goal everything
below serves, and it is true of 113 of the 122 modules. The other 9 are the resolver tier described
below; they are the exception, they are listed by name, and a new module is not one of them by
default.

The apps are front ends. They know where the config is and what a `server_id` means; the library
tier does not and must not. An app reads its config, looks up the host, decrypts the password, and
then calls `common` — passing a **JSON object** that already contains every answer.

```
app (front end)                    common (library)
  reads restore_config.json
  resolves the host from            python -m dbabrain.common.cli restore-full -
  db_instances.json          ──►      { "db_type": "sqlserver", "database_name": "...",
  decrypts the password                 "backup_path": "...", "with_recovery": false,
                                        "target": { "host": "...", "port": 1433,
                                                    "username": "...", "password": "..." } }
```

Calling it from a shell, from a Telegram action or from another program is the same call. There
is no second API: **the CLI is the API**, and its input is a JSON object.

### Every command returns the same JSON response

**Input is a JSON object; output is a JSON object with a fixed shape.** Always these seven keys,
always present even when empty, always on stdout, whether the work succeeded or not:

```json
{
  "success": true,
  "operation": "restore-full",
  "message": "Restored SALESDB_STG to 2026-08-07 01:40:00.",
  "error": null,
  "error_kind": null,
  "data": { },
  "metrics": { "duration_ms": 41230 }
}
```

| Key | Means |
| --- | --- |
| `success` | Did the **work** succeed. Not "did the process run" — that is the exit code. |
| `operation` | Which command answered. In the body, so a stored or forwarded response is still self-describing. |
| `message` | One line for a human — what a Telegram message or log line quotes. |
| `error` | `null` on success; the reason on failure, in the words the operator needs. |
| `error_kind` | `null` on success; on failure which *kind* of failure it was - `request`, `not_configured`, `refused`, `unreachable`, `failed`, `config` or `internal` - so a caller decides by the kind and never by matching the sentence. |
| `data` | The result proper. Shape is per command, documented at that command. |
| `metrics` | Numbers about the run: durations, counts, bytes. Charted; kept out of `data`. |

Build it with `dbabrain/lib/response.py` (`ok()` / `fail()` / `emit()`) rather than by hand,
so no command invents an eighth key or omits `data` when it has none — an absent key and an empty one
are the same fact, and making them look different is how callers grow branches nobody tests.

**Two guards hold it, for every command.**

| Guard | Covers |
| --- | --- |
| `tests/common/test_common_cli_response_shape.py` | every `common.cli` command in `ALL_COMMANDS` (103; the 16 stdin-only commands are listed apart) |
| `tests/db/test_db_cli_json_contract.py` | the 13 `db.cli` JSON commands (`STORE_COMMANDS`) |

Both carry a `NOT_YET_ENVELOPE` baseline that is empty and only shrinks: a new command answers in
the envelope. A gated command's report sits under `data`, so `status`, `blockers`, `gates`, `facts`
and `evidence_file` are there for an incident review.

There is one shape, so there are two readers, both in `dbabrain.transport.common_cli`: `run`, which
raises on a failure, and `run_allowing_failure`, which hands it back.

**One command's exit code is not a summary of its response, and must stay that way.** `run-cmd`
passes through the *remote* command's exit code, because `run-cmd … ; echo $?` is asking what the
command did — `2` from a remote `grep` means "no match", not "dbabrain failed". The answer is still
one envelope, `success` still mirrors it, and the number is in `data.exit_code` and
`metrics.exit_code` as well. `format: raw` and `format: txt` still bypass the envelope entirely,
which is the contract working: the rendering is chosen *inside the request*.

**A converted command's caller converts with it.** `backup_restore/instance_metadata.py` unwraps
the gate report out of `data` in one place, so `summarize()` and the restore's `PHASE=` line keep
reading `ok` / `status` / `blockers` / `evidence_file` where they always did.

**`format: "txt"` is how the human rendering survives a conversion.** `list-targets` and
`check-credentials` still print their old listing on request, so pasted runbook lines keep working;
what changed is the default. `list-targets`' JSON `message` says how many it lists first, then how many of them are
active and switched off, the numbers of its `metrics` (`target_count`, `active_count`) -
`lib.data_sources.target_resolve.target_count_message`, which the MCP server's per-user list says too.

The exit code is a *summary of the response*, never a second opinion: 0 when `success` is true, 1
when it is not. A shell caller checking `$?` and a program parsing the JSON must never reach
different conclusions. Nothing is ever reported only on stderr — `check-credentials` used to put
its finding in the exit code and its detail on stderr, which is the precise split this forbids.

One command's `success` is worth reading carefully: `check-credentials` answers `success: true`
when *the check ran*, and puts the unresolvable targets in `data.problems`. A broken estate is not
a broken command. Its exit code is still 1 in that case, because a runbook reads `$?`.

**stdout carries the answer and nothing else.** What a command has to say about its progress is the
response's `message`; a warning from a library function goes to stderr. A test asserts nothing
precedes the object.

`data_sources` also answers two questions about the *reports* configuration, because more than one
app needs the same answer and a second copy would let them disagree: `report_base_url()` (where a
published page can be linked from) and `inventory_exclude_ip_prefixes()` (which server ip prefixes
the inventory pages leave out — empty unless `reports_config.json` says otherwise; it used to be a
constant inside `lib/inventory_render.py`, which meant the library decided which of an estate's
machines nobody gets to see).

**Neither has a built-in value that names a machine.** `DEFAULT_REPORT_BASE_URL` is `""`, not a
host. Unset means unset — `report_base_url()` returns `""` rather than `"/"`, because a
root-relative URL is a different claim and one nobody made.

`oracle_bridge.resolve_secret()` reads the bridge's secret among those stated with the request, by the
ref the inventory's `sql_access.secret_ref` names, and nowhere else - never the environment (1.1.0): the
ref is the request's, and a variable of a known value is no key. Each bridge has its own ref, so a second
bridge on a second host has its own secret.

Secrets never appear in any key — redact before building the response, not after.

### Two tiers, and which one a new module belongs to

This layer is **not** uniformly pure, and saying it was is how the boundary got crossed nine times
without anyone noticing. It is two tiers:

| Tier | Size | What it may read | Where it is pinned |
| --- | --- | --- | --- |
| **Library** — input in, result out | 113 of 122 modules | nothing | `tests/tree/test_common_layers.py` |
| **Resolver** — answers "which host is `ACME-192-0-2-248`", "what is that credential's password" | 9 modules, listed by name with a reason each: the CLI's composition root, 5 registrars and 3 commands whose job is the store or the estate's names | `config.json`, `data/*.json`, the store | `READS_LOCAL_CONFIG` in the same file |

The library tier is the **default**: a new module belongs there unless its job is the
configuration itself. Since 0.24.0 that is all the resolver tier holds - the commands R09 allows to
read (they register, store or audit what the node configured) and `cli.py`, which routes them.
Resolving a `server_id` for an *operation* is the calling app's job
(`lib.data_sources.request_fill`), never `common`'s: seven apps resolving it seven ways was the
failure `common` was made to prevent, and one reader in `lib` prevents it without `common` reading.

Watch the form the boundary is actually crossed in — not a module announcing that it needs config,
but a **default argument**, or a read **one import away**. `sql_run.py`, `remote_exec.py` and
`ssh.py` took the fact as a parameter and fell back to `data/` when the caller passed nothing - a
bare key name under `data/ssh_keys/`, a `password_ref` read from the store through
`lib.secret_value` - until 0.24.0. Pass everything and it was a pure function; pass nothing and it
silently read *this repo's* `data/`. `tests/tree/test_common_layers.py` now follows a `lib` import to
see whether that module reads, so the read cannot be moved out of sight.

### The rules, numbered, in one place

`common`'s rules are R03-R05, R09 and R13-R16 in [`rules.md`](./rules.md), the one list, with
their guards and the exceptions left. Four of them are absolute:
**an app never imports `common`** (R03), **`common` imports nothing but `lib`** (R04), **a
`common.cli` command works from its request alone** (R09), and **every `common.cli` request and
answer is described in the reference** (R16).

R09 in the operator's words: a command takes a JSON request, does its work entirely from it and
answers in JSON, **so that it can be run by hand on a node whose configuration is completely empty**.
It is not a ban on writing - a command whose subject is the configuration (`sql-command-add`,
`instance-add`, `secret-set`, `check-objects` ...) reads and writes it, and it too runs on an empty
one. `tests/common/test_a_common_command_works_from_its_request_alone.py` holds it by running the real CLI
against an empty root and a poisoned one. The exceptions this page describes below - the resolver
tier - are the measured debt of those rules, to be removed, and no new one may be added.

**The app finishes the request (0.24.0).** Until 0.24.0, 22 commands took a bare `server_id` and
looked the rest up here. Now none does: the app that calls reads its own `data/` through
`dbabrain.lib.data_sources.request_fill` and states what the command needs -

| Field | What it is | Commands |
| --- | --- | --- |
| `connection` | the SQL login, complete: db_type, host, port, username, password (and database, instance_name, sql_access) | `run-sql`, the emergency four, the three listings, `table-info` / `object-source` / `db-activity` / `query-plan` (1.1.0), `db-status`, `create-table-from-xlsx`, `trace-session`, `copy-schema` and `compare-databases` (per side), the patch three, the instance three |
| `access` | the host login: an inline `cmd_access` with its password or an absolute key file | `run-cmd`, `fetch-file` / `send-file` / `pack-files`, `relay-file` (per side), `host-facts`, `host-service`, `host-restart`, `host-updates`, the patch three |
| `host` | the address to probe, with the OS facts that change the verdict | `probe-host` |
| `policy` | the maintenance policy (defaults, then the server's own), or the instance policy | the host four and the patch three; the instance three |
| `rules` | what the operation costs to confirm - the node's own ladder entry | every command behind the confirmation gate, and `authorize` |
| `secrets` | the refs a replayed bundle lists, or an 8i bridge's `sql_access` names, with their values | `sqlserver-replay-instance`, `run-sql` |

A request without the field it needs is refused with a message naming it - never a lookup. The
finished request carries a password, so it goes on stdin (`dbabrain.transport` does, and the bot
hands it to a detached command's stdin). `rules` absent means the ladder the package ships -
`common` never reads the node's `data/emergency_operations.json`; both sides read a ladder through
`dbabrain.lib.confirmation_ladder`, so it means the same thing whoever read it.
A ladder `path` named to `confirm.load_operation` that does not exist is refused (0.26.0) - it fell back to the shipped ladder without a word; the node's own absent ladder is
still the shipped one, read app-side, which is how an install not yet initialised is priced. The last four doors
closed in 0.24.0 too: `run-sql`, `run-cmd`, `probe-host` and the file-transfer commands resolved a
bare `server_id` for a caller that sent nothing more, and now refuse it. A person at a shell writes
the complete request to a file and passes `@file`.

### `check-credentials` - does every configured target resolve to a real login (0.24.0)

Back in `common` - the audit is `secret_check.check_credentials`, beside the ref audit it is the
sibling of, and `cli_check_credentials.py` the request and the answer - from the root package that answered it until 0.24.0
(rules R41). It asks what the apps ask at runtime - the metrics target loader, a SQL task target's
credential, a Telegram `sql_execute` command's credential - and all three are `lib.data_sources`'
now (`collection_targets`, `find_database_credential`, `find_command_credential`), so the shared
layer can ask them without importing an app. A checker of the configuration, so it reads it (R09),
and on an empty one it checks nothing and says so. `dbabrain check-credentials` is an alias. The
request is `input_credentials_check` (`data_dir`, `format`, and `server_ids`: only the targets on those servers, and no
Telegram command - what the MCP server asks for below the admin level); the answer `output_check_credentials`. A bare folder, the form the root took, is
refused with the request it became.

### The tool root's own commands - `init`, `guide`, `encrypt-secret`, `export-data`, `import-data` (0.24.0)

They were the root entry point's until 0.24.0 (`dbabrain/cli.py`, outside every layer rule - R41). Each
is an operation whose subject is the configuration itself, so each is a `common.cli` command now
(`common/cli_tool_root.py`, with `common/scaffold.py` and the guide `common/agents_guide.md`): one
JSON object in, the envelope out (`format: "txt"` for the lines a person reads). `dbabrain init` and
the others still work as typed - the entry point forwards them - and `init` / `guide` with no request
answer in text, so a first run reads what it always read. An option is a key: `dbabrain init '{"force":
true}'`, `dbabrain import-data '{"bundle": "x-bundle.json", "plan_only": true}'`; the old flags are
refused by name, with the key each became. `encrypt-secret` never takes the passphrase in the request
(R14): `DBABRAIN_SECRET_KEY`, or `--key` / `--key-base64` after the JSON. Input and output are
`input_init` ... `output_import_data` in the reference.

### The rule for `common.cli`, and how far it is held (0.23.0)

Measured that day, it was the rule for part
of the layer and a description of the rest, so it is enforced as far as it is true and as a
baseline where it is not:

| Half of the rule | Held by | Exceptions |
| --- | --- | --- |
| imports no app | `test_a_shared_layer_never_imports_an_app` | none |
| imports only `lib` (and `common`) | `test_common_imports_only_common_and_lib` | none since 0.24.0 - `COMMON_OUTSIDE_IMPORTS` is empty: `cli.py`'s `dbabrain.config` and the root package's `__version__` are `lib/config.py` and `lib/version.py` now |
| launches no CLI | `test_common_never_launches_a_dbabrain_cli` (a literal `dbabrain.x.cli`) and `test_common_launches_no_python_module_by_any_spelling` (`sys.executable`, a bare `-m`, `-m dbabrain.…` in a string, a module name built into an f-string, `lib.common_cli`, `runpy`) | usage text naming a command for a reader |
| reads no config | **by name, without exception**, for every module behind backup, restore and `create-db-docker`/`move-db-docker` (`CONFIG_FREE_BY_NAME`): no config, store or data-folder read - directly or through a `lib` module that reads - and no import of the resolver tier. The transports (`ssh`, `remote_exec`) read nothing since 0.24.0, so they are held like any other module | the 9 resolver-tier modules left, of 18 frozen as `RESOLVER_TIER_AT_0_23_0` - every one a command whose job is the configuration (R09) |

All of them live in `tests/tree/test_import_boundaries.py` and `tests/tree/test_common_layers.py`, and each
was checked against a module written to break it. The named guard found one read on its first run:
`backup-database`'s `server_metadata` resolved its instance out of the inventory. It is refused
now (below), and the app exports the metadata the way it always had, through
`sqlserver-export-instance`.

### The rules

1. **A library-tier module reads nothing.** Not `data/*.json`, not `config.json`, not the secret
   store, not the repo's folders. Packaged and dropped somewhere else, a module that reads a file
   has nothing to read. Needing to read makes it resolver tier — a named entry in
   `READS_LOCAL_CONFIG` with the reason, which is a visible diff and the argument you should have
   to make out loud.
2. **The input carries everything** — `db_type`, host, port, username, password, paths. If an
   operation needs a fact, the fact is a parameter.
3. **Looking things up is the caller's job.** The app resolves, then states the answer. The
   resolver tier exists for the cases where the lookup itself is the shared operation — it does
   not license the tier below it to look things up.
4. **Never import an app.** Enforced by `tests/tree/test_import_boundaries.py`.
5. **`common/cli.py` routes; commands live in their own module** (`cli_restorestep.py`).
6. **One response shape.** Every command returns `{success, operation, message, error,
   error_kind, data, metrics}` — see above. Built with `response.ok()` / `response.fail()`.
7. **Keep it plain.** No plugin registries, no indirection added for a second case that does not
   exist yet. `restorestep/__init__.py` picks the engine with an `if` per engine.

### Worked example: one SQL Server RESTORE, written once (`restorestep/sqlserver.py`)

Until 0.24.0 three modules wrote a SQL Server RESTORE: the nightly SMB restore in the
`backup_restore` app, `restorestep/sqlserver.py` for the drills, and `restore/sqlserver/` behind a
`restore-database` command nothing called. One job, one command (rules R43, the operator's choice):
`statement()` in `restorestep/sqlserver.py` writes every one, and the rest went - `restore-database`
and its package, the app's own builders, its hidden `restore-full/-diff/-log` commands and
`restore-by-id`'s second route for an SMB entry.

| Asked for | Written |
| --- | --- |
| a full with `move` (logical name -> path) | `RESTORE DATABASE ... WITH ... REPLACE, MOVE ...` - the drills |
| a full with `move_files` (`data`, `log`) | the nightly's batch: `SINGLE_USER` first, the logical names read with `RESTORE FILELISTONLY`, the RESTORE through `sp_executesql`, `MULTI_USER` after a recovering one |
| a full with `relocate` (`true`, or `data_dir` / `log_dir`) (0.39.0) | onto another server: the same batch, but **every** row of `RESTORE FILELISTONLY` gets a `MOVE` - a data file to `data_dir`, a log file to `log_dir`, each as `<database>_<its own file name>`; an empty folder is the target's `SERVERPROPERTY('InstanceDefaultDataPath')` / `'InstanceDefaultLogPath'`, and a target that names none stops the batch with a sentence (`THROW 51001`). The script restore (`restore-by-id`) always asks for it: its sources are Windows servers and its targets Linux SQL Servers, where the source's `D:\` paths do not exist. Checked on a SQL Server 2025 instance with a three-file list (an `.ndf` among them): the statement it built moved all three |
| a diff or a log | `USE master; RESTORE DATABASE|LOG [db] FROM DISK = N'...' WITH NORECOVERY, CHECKSUM, STATS = 10;` |
| the last log of a point in time | the same `WITH RECOVERY ... STOPAT = N'YYYY-MM-DDTHH:MM:SS'` |

**The nightly's text did not move.** `tests/fixtures/nightly_restore_sql.json` is what its own
builders emitted on 0.23.0 for a Windows and a Linux target, captured before they went, and
`tests/common/test_one_sqlserver_restore_statement.py` holds the composer to it byte for byte. The one
difference is a correction: a value inside the `EXEC` string and inside `@restoreSql` is two literals
deep, and the old batch doubled its quote once - a `'` in a name or a path could not have run.

**`STOPAT` is ISO with the `T`.** The drills wrote `YYYY-MM-DD HH:MM:SS`, which SQL Server reads
year-day-month under a British or French login language; the nightly's `T` form reads the same under
every one, so it is the one form. It is in the target's clock (UTC unless stated) and never carries
an offset (Msg 3217).

**Two ways to run it.** `target` - a driver connection from this machine, as the drills do. Or
`sqlcmd` - the block `run-sqlcmd` takes, less its SQL - run where the SQL Server is, which is how the
nightly reaches files only the server sees. Through `sqlcmd` a call applies **one file** and answers
as `run-sqlcmd` does (`exit_code`, `stdout`, `stderr`, `timed_out`), because the caller decides
after each file: a log too recent to apply (Msg 4305) is skipped, a connection lost after the
command went out is inspected rather than retried.

**Which files, in which order, stays with the caller**: `restore-by-id`, by LSN from the backup catalog
(`lib.restore.position_chain`, 2.2.0) and through `list-backup-files` (the headers the instance reads);
the share-driven `restore-latest`, which chose by the names on its staged share, went in 2.2.0. `restore-database`'s LSN-based chain went with it; nothing had called it.

### `list-backup-files` — one question, three engines that disagree

What backups exist, classified full / diff / log, without the caller knowing which engine it is
talking to. Each answers the question the only way it can be answered correctly for that engine:

| Engine | Asked | Why not the file names |
| --- | --- | --- |
| SQL Server | the instance, `RESTORE HEADERONLY` - a file it calls not a backup (Msg 3241-3243) is skipped; any other error fails the listing with the file's path | a `.bak` keeps its name when copied from another database |
| Oracle | RMAN, `LIST BACKUP` | an RMAN directory is flat; the level lives in the catalogue |
| PostgreSQL | the directory layout | `base/<stamp>_FULL` / `_INCR` is what the backup job wrote **on purpose** |

Where the database runs is stated, not guessed — `host.runtime` is `windows`, `linux`, `docker` or
`k8s`, and `dbabrain/common/hostcmd.py` builds the command line for it (`docker exec … sh -lc`,
`kubectl exec -n … --`, `powershell -NoProfile`). A `container` field alone would leave "run on the
host" and "the caller forgot" looking identical, which must not happen when the command being
wrapped is a restore.

How long a listing through a shell may run is stated too: an Oracle or PostgreSQL request carries
`timeout_seconds` (10 and up) and is refused without it. A configured backup entry states it as
`listing_timeout_seconds` and `prune` hands it on; a PostgreSQL script-driven restore entry the same,
for `restore-by-id`'s chain. SQL Server is listed through the instance, on its own limits.

Two classifications were wrong on first contact with real output, both silently:

- **Oracle archivelogs.** `Piece Name:` comes *before* the `List of Archived Logs in backup set`
  line that identifies the set, so flipping a flag on that marker labelled every archivelog piece
  as whatever the previous set was — 810 "full" on a lab holding one level 0. The set is now read
  whole, then classified.
- **Controlfile autobackups** are their own kind, not `full`. A site writing one every 15
  minutes accumulates them fast: calling them full left 610 in the answer, and a caller filtering
  for `full` would pick one and fail. Excluded by default; ask for `"kinds": ["controlfile"]` to see them.

Measured on 2026-08-07: SQL Server 576 files (6 full / 570 log), Oracle 325 (6 / 8 / 311) through
`docker exec` on 203.0.113.188, PostgreSQL 21 (7 / 13 / 1) the same way.

### Reaching a host: `runtime` and `access` are two questions

`runtime` says what runs there — `windows`, `linux` (the default), `docker`, `k8s`. `access` says how
the machine is reached — `ssh` (the default), `winrm` or `wmi`; the last two reach a Windows host
only. A `runtime: windows` host is not thereby one with an OpenSSH server: most Windows hosts are
reached by **WinRM**, and one too old for it by WMI.

`method` is accepted as a spelling of `access`, so a `cmd_access` block can be handed straight
through; its `local` is said here by leaving `host` out. The port follows: 22 for SSH, 5985 for
WinRM (5986 with `ssl`), 135 for WMI.

WinRM is **delegated to `remote_exec`**, not spoken here. A second WinRM client would be a second
set of quoting bugs to find, on the machines where being wrong means a production SQL Server. It
also skips `wrap()`: a WinRM session already lands in PowerShell on that host, so wrapping would
start a second one inside it.

A failing PowerShell script over WinRM reports the error records of its stream. Warnings are
deliberately left out: they are frequent and benign, and folding them into stderr would make every
script that prints one look like a failure.

### `backup-database` — one run, and an honest answer about it

Ship a script to the host the database runs on, with the environment it needs, and say whether it
actually completed. The scheduling, the config and the store rows stay in `backup_restore`; what
came down here is the run itself.

**Success means the script's last `{"result": ...}` line says `"status": "ok"`, not that it exited 0** (a
`RESULT=ok` text line until 2.2; every receipt line is now one JSON object, `output_script_line`,
loaded and checked against its declaration by `lib.script_receipt` - a line that breaks it fails the run). Exit 0 says the shell
finished. A script fed to `bash -s` can end early with a clean status and no output, and one did:
a `docker exec -i` inside it read the rest of the script as its own stdin, so the shell ran out of
work and reported success having backed up nothing. A backup that lies about succeeding is worse
than one that fails, because the failure is only found by the restore that needed it. So success is
a positive statement by the script; exit 0 without the receipt is reported as an error saying
exactly that.

The script runs **on** the host, not inside the container — these scripts `docker exec` themselves
because they need to be on the host for the directory the backup is written to. `hostcmd.run_script`
hands it to `remote_exec` whole rather than as an argument: a backup script is a hundred lines of
shell with its own quoting, and as an argument every character has to survive two shells and
eventually meets `ARG_MAX`. **Since 0.25.0 it travels as a file**, private to the login and run with
stdin closed - fed on stdin, the `docker exec -i` above could only eat the script's tail; the
receipt stays, because a script that ends early for any reason must still not read as a backup.

`level` is **one word for every engine** — `full`, `diff`, `log` — translated in the spec, which is
the one place that knows the engine, so the CLI and the app cannot disagree about what "full" means
for Oracle (`BACKUP_LEVEL=0`). Oracle and PostgreSQL have no `log` on purpose: their archive/WAL
backups are a separate script with its own schedule, and asking for one is refused by name rather
than passed into a script that would read it as something else.

`env` carries **resolved values, never secret refs.** The caller decrypts, because the caller knows
which store and which passphrase; a spec holding `TOKEN_..._BACKUP_ENC` would make this layer read
the secret store, which is the lookup the split exists to remove. An **empty** env value is refused
outright — that is how a missing secret arrives, and a backup script reading it as "no passphrase"
writes an unencrypted set nobody notices until a restore needs it.

The plan (and the dry run) names `env_names` and never env values: it exists to be shown to
somebody, and half of them are passphrases.

**What a request must state.** `db_type`; the script, as `script` (its text) or `script_path` (a file
on this machine) - one of the two, never both; `timeout`, the seconds the script may run, where `0`
is no limit and an absent one is refused; and `hash_timeout_seconds` (10 to 86400), how long hashing
the new files may take once the script has ended. `host` left out is this machine; `level`, `label`,
`env` and `dry_run` are optional.

**`files` - what the run wrote, each file hashed where it lies (0.34.0).** Every engine script
prints one receipt line per file it wrote, one compact JSON object (`output_receipt_backup_file`):

```
{"backup_file":{"db":"APPDB","type":"FULL","size":123,"sha256":"<hex>","verify":"passed","encrypted":false,"start":"...","host_path":"...","container":"","path":"/b/APPDB/FULL/APPDB_FULL_...bak"}}
```

None of the hosts' tools builds JSON (bash, PowerShell 2 on SQL Server 2008 R2, cmd + JScript on the 8i
hosts), so each script carries its own helpers - `json_text` / `json_int` / `json_bool`, `Get-JsonText` /
`Get-JsonInt`, the JScript `jt` / `jn` - that escape any text into a JSON string and print a number or null.
(`host_path` and `container` - the file on the server itself, through the container's mount; the bash
scripts read the mounts once with `docker inspect`; `encrypted` true / false - what the script wrote the
file with: SQL Server `WITH ENCRYPTION` and RMAN `SET ENCRYPTION ON` exactly when a passphrase was given,
PostgreSQL always false), and the answer's
`files` is those lines read (`lib.integrity.parse_file_lines`): path, host path, container, name,
folder, database, `file_type` (the catalog's words), size, `sha256` (null when the script could not
hash it - kept, never dropped), `engine_verify` (`passed` / `failed` / `not_run`) and its text,
and `encrypted` (true / false, null when the line says null - unknown, not "no").
**`start`** (0.35.0) is when that file's backup began, UTC `YYYY-MM-DDTHH:MM:SSZ`, read
into `backup_started_at` and kept in the catalog's `backup_files.backup_started_at`: the run's start
is the first database's, and a run of twenty databases puts hours between the two. SQL Server stamps
each `BACKUP` statement, PostgreSQL the `pg_basebackup` (again for a FULL taken after a refused
incremental), Oracle the RMAN run that writes every piece; a WAL segment the server archived itself
has none. Anything but a UTC stamp, and an empty one, is null - never the run's start, which
for a WAL segment would be later than the truth.
The hash is taken by the script on the host, inside the container when there is one, right after
the engine verified the file:

| Script | One line per | `verify` |
| --- | --- | --- |
| `mssql_backup_database.sh` / `.ps1` | `.bak` / `.trn` written | `RESTORE VERIFYONLY ... WITH CHECKSUM` - every page checksum re-read (`WITH CHECKSUM` since 0.34.0). Windows hashes through .NET: PowerShell 2.0 has no `Get-FileHash` |
| `pg_basebackup_database.sh` | base backup **directory** (`FULL_BASE` / `INCR_BASE`); the sha256 is its `backup_manifest`'s, which holds a checksum of every file | `pg_verifybackup` against that manifest; without `pg_waldump` the files are still checked (`-n`, said in the note); an incremental, which it cannot judge alone, is `not_run` |
| `pg_archive_wal.sh` | archived WAL segment after `CATALOG_AFTER` (the newest the catalog holds - PostgreSQL writes the archive, not the job), at most `CATALOG_MAX_FILES` (200) a run, before the cleanup, with when it was archived (`written`) | `not_run` - a segment is checked when it is replayed; `failed` for one that is not the cluster's `wal_segment_size` (empty, or cut off), with its place in the log |
| `oracle_rman_database.sh` / `_archivelog.sh` | backup piece RMAN names (`piece handle=... tag=...`), its type from the tag (`DBOPS_L0` → `RMAN_L0`, `DBOPS_ARCH` → `ARCHIVELOG`, ...) | `VALIDATE BACKUPSET` on the sets this run completed |
| `oracle_exp_windows.cmd` | the `exp` dump (`EXP_DUMP`, with the job's `EXP_PARAMS`; `ORACLE_BACKUP_METHOD` must be `exp`) of an Oracle 8i database on Windows Server 2003, run over `wmi` under cmd.exe; **its sha256 is empty** - NT 5 has none - and `run_backup` fills it over the share (`file-checksum`, above) before the run is done, the size checked against the line's | `imp` with `IMP_VERIFY_PARAMS` (`EXP_VERIFY imp_show`; `full=y show=y`) reads the whole dump back and writes nothing to the database; `none` leaves it `not_run` |

A `verify` of `failed` fails the script (its `{"result": {"status": "error"}}` line): the file is on disk and unusable.

**`server_metadata` is refused since 0.23.0.** A SQL Server backup covers user databases only —
the scripts select `database_id > 4` — so the logins, roles, Agent jobs and the rest are exported
separately, by `sqlserver-export-instance` after a backup that completed; the backup_restore app
does that for an entry with a `server_metadata` block ("Where the scheduled run calls it", below).
`backup-database` used to take the block too, and resolved its instance out of the inventory to do
it - the one read of configuration behind this command. Refused rather than ignored, because a
caller that set it believes it is getting the export.

#### Windows SQL Server

`dbabrain/common/backup_scripts/sqlserver/mssql_backup_database.ps1` is the Windows half of the bash script: same
levels, same `<DB>\FULL\<DB>_FULL_<stamp>.bak` layout, same encryption certificate export, same
retention rule, same `{"result": ...}` receipt. `tests/lib/test_mssql_backup_scripts.py` pins the two to one
contract, because the restore side reads a set without being told which script wrote it — the
moment they disagree there are two backup formats and one of them has never been restored from.

**A failure reaches the worker over WinRM** (2.1): there the script runs in a remoting pipeline with no console, where
`$Host.UI.WriteErrorLine` writes nowhere and `exit 1` arrives as 0. Off the console its error lines (`ERROR backup
failed ...`, the JSON error result) are non-terminating error records - stderr to the caller, the run failed, the loop
still on to the next database; on the console they stay `WriteErrorLine`. `backup_stop.ps1` refuses the same way.
`tests/lib/test_a_windows_backup_failure_reaches_the_caller_over_winrm.py` runs both in Windows PowerShell.

**It runs on Windows PowerShell 3.0** (what a Windows Server 2012 host has): `sqlcmd.exe` is the first
`Get-Command` answers (a host can hold several), its path read from `.Path`, `.Source` or `.FullName` -
3.0's ApplicationInfo has only `.Path` - and a temporary file comes from `[System.IO.Path]::GetTempFileName()`,
not the 5.0 `New-TemporaryFile`; hashing already goes through .NET. Held by
`tests/common/test_a_sql_server_backup_runs_on_windows_powershell_3.py`, which runs the lookup in PowerShell.
The script says so itself - `#Requires -Version 3.0` - and the host says what it runs in
`cmd_access.shell` / `cmd_access.shell_version`: the backup request reads the two against each
other and refuses a host below the script's minimum, or a script for another interpreter, before anything
is shipped (`tests/lib/test_a_script_the_host_s_shell_cannot_run_is_refused_before_it_is_shipped.py`).

**Express is written without compression** (0.38.0). Every backup is `WITH INIT, CHECKSUM,
COMPRESSION` - except on SQL Server Express, which refuses the word (error 1844): both scripts ask
the instance `SERVERPROPERTY('EngineEdition')` and leave it out for 4. Asked, never read off a
name: an instance called `SQLEXPRESS` may be a Developer edition
(`tests/backup_restore/test_an_express_instance_is_backed_up_without_compression.py`).

Four things about it that are specific to Windows and each cost something to learn:

- **`??`, `?:` and `?.` are PowerShell 7+.** These hosts run 5.1, where they are *parser* errors —
  the script dies before its first line, so every guard in it is bypassed at once.
- **`Write-Error` raises** under `$ErrorActionPreference = 'Stop'`. `Write-Error …; $failed = 1;
  continue` abandons the loop: the difference between "one database could not be backed up" and
  "the other eleven were never attempted". It writes to the error stream directly instead.
- **Directories are created with `xp_create_subdir`, not `New-Item`.** `BACKUP TO DISK` is executed
  by the SQL Server *service account*; a directory this session can create and the service cannot
  fails with "Operating system error 5(Access is denied)" naming a directory that plainly exists.
  Same reason the certificate's existence is checked with `xp_fileexist` rather than `Test-Path`.
- **`$args` is an automatic variable.** Shadowing it inside a function works until it does not, and
  the failure looks like sqlcmd being called with no arguments.

**It owns the chain.** It writes ordinary FULL/DIFF/LOG backups, not `COPY_ONLY`, so a FULL taken
here resets the differential base for the whole instance. Every Windows SQL Server behind this path
still has its own Agent backup jobs (`Backup_Full`/`Backup_Diff` on 192.0.2.115,
`Nightly_Backup_FULL`/`_LOG` on 192.0.2.245 and 192.0.2.250), and running both splits the
chain across two locations — a restore would then need both. **Disable the native jobs on an
instance before enabling this against it.** That is an operational decision, which is why no
`backup_restore.backups` entry ships for a Windows instance: the script and the command are ready,
turning one on is deliberate. A ready-to-adapt entry:

```json
{"backup_id": "ACME_MSSQL_2_115_FULL", "active": false, "db_type": "sqlserver",
 "server_id": "ACME-192-0-2-115", "backup_dir": "E:\\SQLBK\\dbops",
 "env_secrets": {"BACKUP_ENCRYPTION_PASSWORD": "<secret ref>"},
 "jobs": [{"job": "full", "active": false,
           "script": "assets/backup/sqlserver/mssql_backup_database.ps1",
           "cleanup_retention": 1209600,
           "env": {"BACKUP_LEVEL": "full", "MSSQL_SERVER": "."},
           "time_window": {"from_hour": 1, "to_hour": 5,
                           "repeat_interval": 72000, "timeout": 7200}}]}
```

Omit `MSSQL_USER`/`MSSQL_PASSWORD` to back up as the WinRM account (Windows auth); set both to use
a SQL login. One without the other is refused — it would otherwise fall back to Windows auth
silently and back up as whoever WinRM connected as.

### `backup-stop` — the run's process tree first, then its sessions (0.34.0)

**Why.** On a production SQL Server a manual FULL was "stopped" by killing its engine session.
The script driving it went on to its next database a second later - 548 GB, from and onto the drive
holding the data file - for another hour. A WinRM call that times out also leaves its script running
(pypsrp has no cancel), and so does a runner killed on the node. The stop has to happen on the host,
in this order:

1. **The run's process tree.** Every run carries `DBABRAIN_RUN_TAG` (`lib.backup_run`,
   `<backup_id>_<job_runs id>`). All six backup scripts write their own pid to
   `<temp>/dbabrain_runs/<tag>.pid` and remove it on exit; on Linux in a folder of the login alone, mode 700, or the run says
   that a stop cannot end it, and a stop that finds the folder somebody else's reads no pid there and says it is not whole. The stop ends that tree, children first:
   - Linux: `pgrep -P`, TERM then KILL;
   - Windows: `Win32_Process` through `Get-WmiObject` (PowerShell 2.0 has no CIM), then `taskkill /F`.
2. **SQL Server: every session of the run.** Both SQL Server scripts pass `-H dbabrain:<tag>` on every
   sqlcmd. The stop KILLs the sessions with that `host_name`, so a native job's backup on the same
   instance is never touched. A few seconds later it lists any left (a KILL still rolling back).
3. **What is left, said.** `stopped` is true only when the process is gone and no session remains;
   otherwise the command fails and names what is left.

**A pid is ended only when that process started before the pid file was written.** A file left by a
run that died never ends whatever has that number now. A start time that cannot be read counts as
"not ours": PowerShell holds `$null -le <date>` true, which would let pid 4 (System) through.

The request is the run's own `host` and `env`, as `backup-database` took them. Only
`DOCKER_CONTAINER`, `MSSQL_SERVER`, `MSSQL_USER` and `MSSQL_PASSWORD` are sent, and nothing is read
from configuration (R09). The scripts are `backup_scripts/stop/backup_stop.sh` / `.ps1`; the
platform of the `host` picks one.

Each step the stop takes is one JSON line, `{"stop_step": ...}` (`output_receipt_stop_step`: `step` -
`pid_file`, `process_killed`, `process_checked`, `container_checked`, `session_killed`, `session_left` - and its
`pid` / `found` / `alive` or `session_id` / `database`, null where they do not apply), and the stop ends with
`{"result": {"status": "ok"}}`; a refusal is `{"result": {"status": "error", "reason": ...}}` on stderr. `lib.script_receipt` checks each line against
`output_script_line`: one that breaks it is in the answer's `problems`, and the run is not `stopped`.

How long the stop may take is the request's `timeout_seconds`, required since 2.1: the backup entry's
`stop_timeout_seconds` (`120` written, the command's own default until then). `timeout`, its earlier
spelling, is refused by name.

A SQL Server container that is not running holds no session: the stop says a `container_checked` step with
`alive` false and asks nothing of it.

**Not ended: an engine tool inside a container** (`pg_basebackup`, RMAN). Ending `docker exec` on
the host does not end the process it started in the container. SQL Server's in-container sqlcmd is
covered by the session KILL; the other two are not yet.

The app's face is `backup_restore.cli backup-stop --backup-id <id>` (`docs/08_backup_restore_app.md`).

### `prune-backup-files` — the part that decides, with 8 days as the default

The piece between listing and deleting: which files are obsolete. It lists through the same code
path `list-backup-files` uses — so a caller cannot be shown one set by `list` and have a different
set judged by `prune` — then applies a rule and answers the plan. **It deletes nothing** (0.38.0).

**`cleanup_retention` is seconds**, the one name both halves of `backup_restore` read
(`docs/08_backup_restore_app.md`), and it **defaults to 8 days** here — this command is also run by
hand against a directory nobody has configured, which is the one case where "the entry states it"
has no answer. `retention_days` is still read, in days, for a request written before 2026-09-11.
The planner takes the seconds as they are, so a window under a day is that window. The answer's
`window` names the window in the unit it was given - `"8-day"`, `"7200-second"`.

Two rules, and **`age` is the default**:

| mode | rule |
| --- | --- |
| `age` (default) | a file finished before `now - cleanup_retention` is obsolete — full, diff and log alike, whatever depends on it |
| `recovery_window` | keep whatever is needed to restore to *any* point in the window: the anchor is the newest FULL at or before the cutoff, and everything from there on stays. RMAN's `DELETE OBSOLETE … RECOVERY WINDOW OF n DAYS` |

They differ only when fulls are taken rarely relative to the window. Restoring to a point ten days
ago needs the FULL from before that point; under `age` it goes the moment it turns N days old, and
the newer differentials that restore onto it are kept with no base. Take a full daily against a
14-day window and the newest full is never more than a day old, so the two agree — pinned by a
test, not assumed.

Both keep a file whose `finished_at` the engine could not state: "unknown age" and "old" are not
the same fact. `recovery_window` judges **per database**, because a chain belongs to one — a single
SQL Server directory holds every database on the instance.

**The cutoff is on the clock that stamped the files (0.26.0).** `finished_at` is what the engine or
the host printed and carries no zone, so every listing also asks that machine what time it is
*there* and gives each row `age_seconds`: the instance's `GETDATE()` for SQL Server, the shell RMAN
ran in for Oracle, the host's `date` for PostgreSQL. "Now, there" minus the window is the `cutoff`
the answer states. Before, the cutoff was this node's wall clock: a node at +08 over a container on
UTC read a backup one minute old as eight hours old, which fourteen days hid and two hours did not.
A listing that states no age is judged on the node's clock, as it always was.

**`delete: true` is refused** (0.38.0), for every engine, with the plan still in `data`. It
handed `obsolete_paths` to the old path-list delete - many files in one command, none held to
anything. One command never deletes two files: each obsolete file is deleted on its own, by
`delete-verified-file` when the catalog recorded it and by `delete-file` with `"force": true` when it
did not. A configured backup entry does both through `backup_restore prune-backups --apply`
(docs/08). (PostgreSQL was refused by name before: a base backup is a directory in a chain, and the
backup script removes whole chains itself.)

**The scripts take `RETENTION_SECONDS` for a window under a day** - SQL Server and PostgreSQL apply
it as their own rule on a nearer cutoff, Oracle through RMAN's `DELETE BACKUP COMPLETED BEFORE`
after a successful level 0 (`docs/08_backup_restore_app.md`, *How the window reaches the engine*).

**It only answers.** `obsolete_paths` is the list to act on, one file at a time; deciding and
deleting are two steps, and the second is never this command's.

`reclaimable_bytes` is **only as good as the listing**. Oracle's comes from RMAN, which carries no
file size, so it is `0` for a directory of gigabyte pieces; the message says "size not reported by
this engine's listing" rather than printing a zero somebody might size a disk against.
A verified delete answers the bytes it actually removed.

### `delete-verified-file` / `delete-empty-folder` — one thing, every fact true (0.37.0)

```jsonc
// delete-verified-file
{"host": {"runtime": "linux", "access": "ssh", "host": "192.0.2.20", "username": "u", "key_file": "/keys/id"},
 "path": "/var/opt/mssql/backup/APPDB/FULL/APPDB_FULL_20261101.bak",
 "file_name": "APPDB_FULL_20261101.bak",          // the last part of path
 "size_bytes": 104857600,                         // what it must measure now
 "sha256": "<64 hex>",                            // what it must hash to now
 "must_be_under": "/var/opt/mssql/backup",        // required; never itself deleted
 "dry_run": false,
 "timeout_seconds": 3600}                         // required: the caller's hash_timeout_seconds
// data: {"file": {"path", "file_name", "must_be_under", "size_bytes", "sha256",
//        "size_bytes_found", "sha256_found", "status", "reason"}, "deleted", "dry_run"}

// delete-empty-folder
{"host": {...}, "path": "/var/opt/mssql/backup/APPDB/FULL", "must_be_under": "/var/opt/mssql/backup",
 "timeout_seconds": 3600}
// data: {"folder": {"path", "must_be_under", "entries", "status", "reason"}, "deleted", "dry_run"}
```

`timeout_seconds` is required by every delete since 2.1 - `delete-verified-file` / `-files`, `delete-file`
(forced), `delete-empty-folder` / `-folders`: a file is hashed before it goes, and how long that may take is the
caller's entry's `hash_timeout_seconds` (the offload's, a backup entry's, a restore's). The hour that stood in for a
missing one was this command's own.

Six rules: never one command that deletes two files or more; never
one that deletes a folder still holding a file (one file is enough to fail); each command deletes one
file or one empty folder; a file delete carries the file's name, path, bytes and checksum and
deletes only when all are right; the tests catch every case, the forbidden ones included; Windows
and Ubuntu, over SSH and over WinRM.

- **Refused before the host is reached**: a list (`paths`, `files`) or any field the command does
  not know (a misspelt `sha_256` must not be a check silently not made); a missing or ill-formed fact
  (the size a whole number, the sha256 64 hex characters, the name the path's last part); a pattern,
  a relative path, a `.` or `..` segment, a control character, a Windows `:` past the drive; a path
  not strictly inside `must_be_under`.
- **On the host, one script** (POSIX `sh` for linux / docker / k8s, PowerShell 2.0+ for windows; the
  same transport as every host command - `-EncodedCommand` locally and over SSH, the script itself
  over WinRM): a link is refused before it is judged by its target, then a folder, a device; the
  size is held to `size_bytes`; the bytes are hashed (from stdin on POSIX, .NET on Windows) and held
  to `sha256`; size and modification time are read again - nothing wrote to it while it was hashed;
  then ONE non-recursive removal (`rm --` with one operand, no `-r`/`-f`; .NET `File.Delete`) and a
  look to prove it is gone.
- **The empty folder**: its entries are counted on the host, hidden ones included, and one refuses;
  the removal is the platform's non-recursive one (`rmdir`, `Directory.Delete(path, $false)`), which
  refuses a non-empty folder on its own - a file that lands between the count and the removal still
  stops it.
- **Statuses**: `deleted`, `not_found`, `skipped` (dry run) are success; `refused` (the thing there
  is not what the request says - nothing removed) and `failed` (it matched and the removal did not
  take) are a failed response with what the host found in `data`.
- **Read strictly**: exactly one line from the host. Two lines, an unknown word, or a `DELETED` with
  other facts than the ones stated is `failed` - never read as success.

The offload's release at the source uses it, one call per file (see `docs/08_backup_restore_app.md`).
Since 0.38.0 it is the only way a backup file dbabrain recorded is deleted: the old `delete-file` /
`delete-files` are gone (below), and every cleanup that used them is on this.


### `delete-verified-files` / `delete-empty-folders` — the same delete, for a list (0.37.0)

```jsonc
// delete-verified-files
{"host": {...},
 "files": [{"path": "/mnt/nas/_test/pgdata/base/1/1247", "file_name": "1247", "size_bytes": 106496,
            "sha256": "<64 hex>", "must_be_under": "/mnt/nas/_test"}, ...],   // at most 20000
 "dry_run": false, "timeout_seconds": 3600}                                    // per item
// data: {"files": [<the delete-verified-file row>, ...], "deleted", "not_found", "skipped",
//        "not_attempted", "complete", "stopped_at", "dry_run"}

// delete-empty-folders - in the order given, deepest first
{"host": {...}, "folders": [{"path": "/mnt/nas/_test/pgdata/base/1", "must_be_under": "/mnt/nas/_test"}, ...],
 "dry_run": false, "timeout_seconds": 3600}                                    // required, as above
```

- a restored test
cluster is thousands of files, and one process and one SSH login per file is hours. The list changes
the transport and nothing else: every item states its own name, path, bytes, sha256 and fence (an
item carrying `host` or `dry_run`, or missing a fact, is refused); every item is checked and removed
by **its own script**, the one `delete-verified-file` sends - one non-recursive delete of one file -
over **one connection**. The whole list is validated before the host is reached (one bad or repeated
item refuses all of them), and **the first item that is not deleted stops the list**: the rest are
`not_attempted` and never sent, and the response fails naming where it stopped. `not_found` does not
stop it - the file is gone, which is what was asked. The single-item commands still refuse a list.

**A host reached over `wmi` (Windows Server 2003, no PowerShell) is worked over its drive's share**
(rule R57): the same steps run from this node through `common.smb` - the entry looked at (a
folder refused, never read as a missing file), its size held to `size_bytes`, its bytes streamed and
hashed here, its size and time read again, the sha256 held to `sha256`, ONE file removed (`del`, the
empty folder by `rmdir`) and looked for again - answering the same tokens. The host block must state
`smb_min_protocol` (`NT1`), or the request is refused before anything is reached; no session is held
for a list. This is how the Oracle 8i exports' dumps are released once their encrypted copy is proven.

### `encrypt-file` / `verify-encrypted-file` — age at the repository (0.37.0)

`encrypt-file` `{host, path, file_name, size_bytes, sha256, must_be_under, recipients, key_id,
key_expires_at, timeout_seconds}` → `{path, encrypted_path, size_bytes, sha256, encrypted_size_bytes, encrypted_sha256,
key_id, age_version}`. ONE file, on a Linux host with the `age` tool: the plain file held to its
stated name, bytes and sha256 before anything is written; a key at or past `key_expires_at` refused
(an expired key only decrypts); `<path>.age` written through a partial with `mv -n`, never replacing
one; the plain file left - it goes only after the proof. A link, a missing file, no `age`, a pattern,
a relative or `..` path, a list or an unknown field is refused. `timeout_seconds` is required since 2.1
(3600 was its own) - the offload's `hash_timeout_seconds`; so is `decrypt-on-host`'s (a restore's
`staging_copy_timeout_seconds`).

`verify-encrypted-file` (stdin: it carries a private key) `{host, path, size_bytes, sha256,
plain_size_bytes, plain_sha256, identity, transfer, timeout_seconds}` → `{..., proven: true}`. The
`.age` is streamed the way `transfer` says (`cat`, a channel of its own and the faster, or `sftp`;
required, as `copy-files`' is),
measured as it passes and decrypted on the way (never written anywhere); a wrong key, a damaged
file, or bytes that differ from either set of facts are refused. Its `timeout_seconds` - and
`fetch-decrypted-file`'s - is required since 2.1 and held: the whole read of the `.age` stops at it and is
refused as having run past it (until then the field was accepted and never read). The offload sends its
`hash_timeout_seconds`, a restore its `staging_copy_timeout_seconds`.

### `list-files` — every entry under a folder, its kind and bytes, no hash (0.37.0)

```jsonc
{"host": {...}, "folder": "/mnt/nas/SRV-01", "max_files": 200000,
 "timeout_seconds": 600,   // required: the caller's entry's
 "with_folders": false}
// data: {"folder", "folder_found", "files": [{"path", "type", "size_bytes", "mtime_utc"}], "listed", "truncated",
//        "folders": [path, ...]}   // folders only when with_folders was asked (0.38.0)
```

What the repository check reads on every offload pass: `file-checksum`'s folder form would hash
terabytes each time. GNU `find -printf` on POSIX (each entry NUL-terminated, so a name with a newline
is one entry; a `find` that could not read part of the tree fails the call - a listing with a hole is
not a listing), `Get-ChildItem -Recurse -Force` on Windows, `os.walk` + `lstat` here. Every entry that
is not a folder is listed with its kind - `file`, `link` (never followed), `other`. A folder that is
not there is `folder_found: false`; more than `max_files` is `truncated`, never cut silently.
`with_folders: true` (0.38.0) also answers every folder under it, as `folders` - `files` stays what it
was, so the repository check reads the same answer - which is how a restore's staging cleanup names
the folders an emptied backup set left behind (a linked folder is a link in `files`, never walked).

### `read-file` — one small file's bytes, proven on arrival (0.37.0)

`{"host": {...}, "path": "D:\\SQLBK\\_cert\\dbabrain_backup_cert.cer", "max_bytes": 1048576}` →
`{"path", "file_name", "size_bytes", "sha256", "base64"}`. For the certificate vault. Runs where
`hostcmd` reaches - inside a container for a containerised SQL Server. The host prints the size and
sha256 beside the bytes and the bytes are held to both here. A link, a missing file, a pattern, a
relative or `..` path, a file over `max_bytes` (at most 16 MiB) or an unknown field is refused. A
backup is never read this way - `copy-files` streams those.

### `delete-file` — ONE stray file, forced; `delete-files` — refused (0.38.0)

A backup file dbabrain wrote or copied is deleted only
by `delete-verified-file` (above). What that cannot remove is a file nobody recorded - a partial of a
killed copy, a file the catalog never knew - because there are no stored facts to hold it to. So the old delete
commands refuse to run without `force`, and with it one stray file goes at a time: two files or more fail outright,
a folder that still holds a file fails, and many files are one call each.

```jsonc
{"path": "/mnt/nas/SRV-01/APPDB/FULL/APPDB_FULL_20261101.bak.age.4411.partial",
 "must_be_under": "/mnt/nas/SRV-01",      // required; the fence itself is never deleted
 "force": true,                           // required - without it the request is refused
 "host": {...}, "dry_run": false, "timeout_seconds": 3600}
// data: {"file": {"path", "file_name", "must_be_under", "size_bytes_found", "sha256_found", "status", "reason"},
//        "deleted", "dry_run", "forced": true}
```

| Request | Answer |
| --- | --- |
| `delete-file` without `"force": true` | refused, naming `delete-verified-file` - nothing reaches the host |
| `delete-file` with it | exactly one regular file deleted, in the one script that measures it; the answer carries its bytes and sha256 - the removal of a file nobody recorded is itself on record |
| `paths`, `files`, or any field it does not know | refused before the host is reached: one command, one file |
| a folder (empty or not), a link, a device | refused by the script; an emptied folder is `delete-empty-folder`'s |
| a pattern, a relative path, `.` / `..`, outside `must_be_under` | refused, as the verified delete refuses them |
| `delete-files`, whatever it carries | read, then refused: one command never deletes two files. A caller with a list calls `delete-file` once for each |

It is `deleteverified`'s script with the two comparisons left out and nothing else: not a link, not
a folder, the bytes hashed, the size and modification time read again around the hash (nothing wrote
to it meanwhile), one non-recursive delete (`rm --` with one operand, .NET `File.Delete`), and a look
to prove it is gone. A file already gone is `not_found` - success.

**Oracle: this removes the file, not RMAN's record of it.** Use `DELETE BACKUPPIECE` / `DELETE
OBSOLETE` for a piece RMAN owns.

The app's cleanups use it only when an operator says so: `backup_restore prune-backups --apply
--force` deletes each file the catalog does not know by its own forced
command; without `--force` such a file is kept and named, and a scheduled run never forces (docs/08).

### `pack-backup` / `pull-file` / `push-file` — one archive, moved and proven

A backup set is thousands of small files, and per-file SFTP across two internet hops measured
10 KB/s in the measured case — eight hours for 362 MB, with the link never the limit. So the set is
packed where it already lives and **one** archive travels.

`format` is `tar` or `zip`, and the command is written in the host's own idiom: `zip` does not
exist on Windows at all (that is `Compress-Archive`), while `tar.exe` ships with Windows 10/2019
and behaves. Picking the wrong verb fails with "not recognized as a cmdlet", which reads like a
broken host rather than a wrong command. On Windows every path is a single-quoted PowerShell string (`lib.powershell`):
a file's name is a name, whatever it is called.

**The sha256 is the result, not decoration.** The archive is hashed where it was made and hashed
again where it landed, and a mismatch is *refused* — never retried, because a retry that succeeds
hides a link or a disk doing this occasionally. Size alone catches a truncated copy and nothing
else, and an archive that arrived corrupted restores and is wrong.

Remote paths use `PurePosixPath`/`PureWindowsPath` chosen by the **target's** runtime, never
`pathlib.Path`: that picks its flavour from the machine executing the code, so a Windows worker
computing a Linux target's parent turned `/b/one.bkp` into `\b` — a directory on neither end.

### `file-checksum` — a sha256 taken where the file is (0.34.0)

```jsonc
{"paths": ["/opt/backup/APPDB_FULL_20261029.bak", "/opt/backup/APPDB_LOG_20261029_0315.trn"],
 "host": {"runtime": "linux", "host": "192.0.2.20", "username": "u", "key_file": "/keys/id"},
 "timeout_seconds": 3600}     // required: the caller's entry's hash_timeout_seconds
// data: {"algorithm": "sha256", "host", "files": [{"path", "sha256", "size_bytes", "mtime_utc"}],
//        "missing": [...], "unreadable": [{"path", "sha256": null, "size_bytes", "mtime_utc", "reason"}],
//        "file_count", "bytes_total"}
```

**A file opened and not readable is that file's, not the batch's.** A USB disk with bad
blocks held one damaged log: `ComputeHash` threw a CRC error and the whole batch failed - every scrub of
that host read nothing, and twelve sound files were said unreadable with it. Each file is hashed on its
own now: a read that fails (`Data error (cyclic redundancy check)`, `Input/output error`) puts the file
in `unreadable` with the host's words in `reason`, and the others are hashed. A file that cannot be
**opened** (access denied, held open by another process) still fails the batch - that is the host's
answer about the login, not about the bytes. A host over WMI is unchanged: its bytes are read over the
share here, and a read that fails there fails its call.

**How long it may take is the request's.** `timeout_seconds` is required: a backup entry, a
script-driven restore that stages and a share-driven restore state `hash_timeout_seconds` (`3600` written, this
command's own default until 2.1), and `backup-database` takes it as `hash_timeout_seconds` for the new files'
hashing over the share.

**The one way this tool takes a checksum (rules R43).** A backup records it, a restore compares the
source before its copy and the copy after it, and the scrub compares it again later - all through
this command. Before it, `pack-backup`/`pull-file`/`push-file` and `pack-files` each built their
own hash command; both now build it from `filechecksum.hash_command`.

**It runs on the host that holds the files.** Streaming a 60 GB FULL here to hash it would cost the
same bytes as the copy it is checking. A batch of paths goes to the host as one command: on Linux
`sha256sum` and `stat`, on Windows one PowerShell script. With no `host` the files are hashed on
this machine.

**Windows hashes through .NET, not `Get-FileHash`.** `Get-FileHash` arrived in PowerShell 4.0, and
Windows Server 2008 R2 ships 2.0. The same script runs on every version, so there is no fallback to
get wrong. A batch is cut to stay under cmd.exe's 8191 characters once encoded; on Linux a batch
stays under 60,000.

**A host reached over WMI is hashed here, over its drive's share.** Windows Server
2003 - the Oracle 8i hosts - has no PowerShell and no SHA-256 a script can call (`certutil` is SHA-1
there, .NET is 1.1). So `access: wmi` reads each path through the drive's administrative share
(`D:\x\y.dmp` is `D$` and `x\y.dmp`; `lib.wmi_run.admin_share`) with `smbclient` held to the
host block's `smb_min_protocol` (`NT1` - the instance's `cmd_access.smb_min_protocol`; a wmi host that
states none is refused by name), streamed into the hash: nothing is written on this node. The folder is listed
first and the bytes read must match the size listed - a file still being written is an error, not a
checksum. The login is the host block's own.

**A missing file is an answer.** It is listed under `missing`, and the caller - a restore gate, the
scrub - decides what a missing backup means. A host that cannot run the command at all (no
`sha256sum`, a dead container) is an error, so "gone" and "could not ask" never read the same.

**Or a whole folder.** `folder` in place of `paths` hashes every file under it, which is what
a catalog backfill needs.

- The folder is listed on the host in one command: `find` on Linux, `Get-ChildItem -Recurse` on
  Windows. PowerShell 2.0 has no `-File`, so folders are filtered out by `PSIsContainer`.
- `include` keeps the names matching its patterns, case-insensitively.
- With a `container`, the folder is a path inside it, read on the host through the container's
  mounts. The longest mount wins; it is the translation `restorestep.postgresql` already asks
  docker for.
- At most `max_files`; more is answered as `truncated`, never cut silently.
- The answer adds `folder`, `host_folder` (the paths in `files` are under it), `folder_found` (a
  missing folder is an answer) and `listed`.

### `copy-files` — named files host to host, nothing removed (0.34.0)

`timeout_seconds`, the whole copy's limit, is required since 2.1 (six hours was its own): the offload's
`copy_timeout_seconds`, a script-driven restore's `staging_copy_timeout_seconds`. So is `stall_seconds` (300 was its
own), how long one read or write may stop moving before its file fails: the offload's `offload_stall_seconds`, a
restore's `staging_stall_seconds` - which `fetch-decrypted-file` requires too.

```jsonc
{"source": {"host": "192.0.2.20", "port": 22, "username": "u", "key_file": "/keys/id"},
 // or, for a Windows source: "source_share": {"host", "share", "username", "password", "domain"?}
 "target": {"host": "192.0.2.40", "port": 22, "username": "u", "key_file": "/keys/id"},
 "overwrite": false,                                // required: false leaves an existing target as it is
 "files": [{"source": "/opt/backup/APPDB/FULL/APPDB_FULL_20261029.bak",
            "target": "/repository/SRV-01/APPDB/FULL/APPDB_FULL_20261029.bak",
            "file_name": "APPDB_FULL_20261029.bak",  // required: the last part of source and target
            "size_bytes": 104857600,                 // required
            "sha256": "<64 hex>"}],                  // required
 "encrypt": {"recipients": ["age1..."], "key_id": 2,          // optional
             "key_expires_at": "2027-02-09T04:00:00Z"},
 "transfer": "cat",                                 // required: cat | sftp - how the bytes travel over SSH
 "timeout_seconds": 21600,                          // required: the whole command
 "stall_seconds": 300}                              // required: one read or write that stops this long fails its file
// data: {"source_kind": "sftp|smbclient|unc", "transfer", "files": [{"source", "target", "file_name",
//        "size_bytes", "sha256", "ok", "bytes_copied", "sha256_streamed", "error", "exists"?,
//        "warning"?}], "copied", "failed", "bytes_copied", "encrypted"}
```

**`transfer` is required, never assumed**: `cat` - a plain `cat` channel with a large window, the
source read ahead in a thread, the faster - or `sftp`, which a Windows source over SSH needs. A
request without it is refused before a byte moves.

**The transport of the repository copy.** It was not `copy-backup-dir`, because that command
**mirrored** until 0.38.0: it deleted from the target whatever the source no longer had. Pointed at
a repository, it would have deleted the only copy left on the day the server is wiped. This command
copies exactly the files it is named, and removes nothing on either side. Since 0.38.0 it is also
how a restore's staging is filled: `copy-backup-dir` is refused.
`prepare-staging` in turn never selects a `<name>.dbabrain_partial` - this tool's name for a file not
yet whole - so a copy that died half way is never staged as a backup.

- **Streamed, never staged.** The bytes cross this machine as one stream per file. An SSH source is
  read with SFTP read-ahead. A Windows source is read by `smbclient` into a FIFO that this process
  reads, so a 500 GB FULL never lands on the worker's disk; on a Windows node the share is its UNC
  path. The password reaches `smbclient` through its `-A` file, never a command line.
- **Whole or not at all** (`send-file` and `pack-files` too: a full disk keeps no part of the file, nor half an archive). Each file is written as `<name>.dbabrain_partial` and renamed over its
  name (OpenSSH's posix-rename, in one step) only when every byte has arrived. A read shorter than
  the source's size is a failure, not a smaller file, and its partial is removed.
- **One file's failure is that file's line**, and the rest are still copied. A source or target that
  cannot be reached at all is the command's error. A read or write that stalls for `stall_seconds`
  (the offload passes its entry's `offload_stall_seconds`) gives up its file.
  `timeout_seconds` bounds the whole command: a file not started in time says so.
- **The exit is asked before the rename.** A FIFO has no size of its own, so a `smbclient` that died
  half way ends the stream like a whole file. Its exit is read first, and a failed read never takes
  the file's name.
- **Every line carries its file's facts, and lands only when they hold** (0.37.0). A line missing `file_name`, `size_bytes` or `sha256`, with an unknown field,
  or with a name that is not the last part of both paths refuses the whole request before a byte
  moves. A source of another size than stated is not read; the bytes are hashed as they stream (no
  second read) and the partial takes the real name only when the count and the hash are the stated
  ones.
- **`overwrite` is required** (0.37.0, the operator: *required, and 0 - do not overwrite - is the
  default*). `false`: a name that already holds a file is left exactly as it is, the source is not
  read, the line fails with `exists: true`; the copy lands only by SFTP's plain `rename`, which
  refuses an existing name, so a file that appears meanwhile is not replaced either. `true`: the name
  is replaced in one step (posix-rename).
- **The copy's proof is still the caller's.** The streamed hash is the copier refusing to land a file
  that is not the one asked for; the caller proves each copy with `file-checksum` on the repository.
  A copier that certified its own copy would be the one witness the copy gate exists not to trust.

**Encrypted on the way** (0.38.0). With `encrypt`, each file lands as `<target>.age` and its
plain bytes never reach the target: hashed as they stream (held to the line's facts, as always),
encrypted by pyrage in the same stream for the public key only (`encrypt_io`, 8 KB reads - measured
at 370 MB/s through hash + age + hash, far above the network), the ciphertext hashed as it is written.
The line answers `encrypted_path`, `encrypted_size_bytes`, `encrypted_sha256`, `key_id`,
`age_version`. A key at or past `key_expires_at` is refused before anything is read. `overwrite`
applies to the `.age` name. An age stream cannot resume in the middle: a cut copy leaves only its
partial (removed) and starts again from its first byte. The proof that the `.age` decrypts back to
the backup stays the caller's (`verify-encrypted-file`).

### A remote path is stated whole (0.29.0)

`fetch-file`, `send-file` and both ends of `relay-file` refuse a remote path that is not absolute
for its host - `/...` on Linux, a drive or a share on Windows - before a session is opened. A
relative path is resolved by the SSH server against the login's home, so it always names *some*
place and the copy succeeds: Git Bash rewrites `/opt/...` into `C:/Program Files/Git/opt/...`, and
a `send-file` given that would create the tree under the login's home and answer `COPIED`. The
refusal says when a path carries that shell's mark.

### Over WinRM (0.37.0)

`fetch-file` and `send-file` work to a host whose `access` is `winrm`, which has no SFTP. Over WinRM
the file crosses the remoting channel
(pypsrp's copy / fetch - base64 in chunks, so a host with OpenSSH is still the faster way for a
large file; the local-PowerShell fallback cannot copy, and says so); it is staged under the
partial name and moved onto its own (`replace_mode` `move-item`), and since WinRM gives no cheap
stat it is proven by **bytes and SHA-256 read on the host**, not by size alone - a same-content
destination is skipped, a different one refused without `overwrite`. Any other SFTP use against a
WinRM session (`WinrmSession.sftp`) raises a message naming what it needs.

### `relay-file` — one file, from one host straight to another

`fetch-file` then `send-file` already moves a file between two hosts, and that is exactly why
this exists: the two-command form stages the bytes on the orchestrator's disk, and verifies each
hop separately. A Windows master relaying a docker image bundle then has to have several GB free
for a file it never reads, and a sha256 that disagrees names the *second* hop, leaving the
operator to work out which of the two copies is the bad one.

`relay-file` opens both sessions, hashes the source **before** the stream (a file still being
written would otherwise hash one set of bytes and send another, and the network would get the
blame), pipes `cat` into `cat >` in 256 KB chunks, hashes the destination, and only then renames
the `.dbabrain_partial` onto the real name. A mismatch discards the copy — it does not retry, for
the same reason `pack-backup` does not. The stream itself is `ssh_relay.py`, which takes two open
sessions and nothing else, so `move-db-docker` streams through the same code with the sessions it
already holds instead of launching this command.

```json
{"source":      {"access": {...}, "target": "ACME-192-0-2-249-HOST", "path": "/tmp/bundle.tar.gz"},
 "destination": {"access": {...}, "target": "ACME-192-0-2-11-LABSQL-1433", "path": "/tmp/bundle.tar.gz"},
 "overwrite": false, "make_dirs": true}
```

Each side states its own login in an inline `access` block, like every other host command here
(rules R09), so the request carries passwords and goes on stdin.

**Linux/SSH on both ends, and a Windows end is refused** rather than half-supported: the stream is
`cat`/`sha256sum` and the PowerShell equivalents do not compose into a pipe the same way. Use
`fetch-file` + `send-file` there and accept the staging.

**Both stderr streams are drained on their own threads for the whole transfer.** Nothing reads
them until `recv_exit_status()`, which cannot be reached while the copy is running — so a command
that complains on every chunk fills its stderr window, blocks on the write, stops reading stdin,
and the pipeline seizes with no error anywhere.

**The target does not pull from the source directly**, though it would be faster: the two hosts
are not assumed to reach each other, and an SSH trust created between two database hosts to serve
one file move is a permanent widening of access for a temporary need. The orchestrator already
holds both credentials.

### `create-db-docker` / `move-db-docker` — a lab database built or moved, from a request

The bot's `/spbot_create_db_docker`, `sre`'s commands of the same names and the lab drills all run this path. The request
carries the resolved password and the resolved SSH logins, and `containers_dir` - **where the stack is made on that host;
stated, or the request is refused**. The answer carries what the caller needs to register: `sre` stores, resolves, calls and
writes the record ([10](./10_sre_app.md)).

**stdin only**, like `secret-set`: a database password and one or two SSH passwords travel in the
request, and inline they would be on the command line, in a file plaintext on disk. **Progress on
stderr** - and for the length of the work file descriptor 1 *is* stderr, because a local
`docker compose up` writes to fd 1 directly and a Python `redirect_stdout` does not reach it.
`transport.common_cli.run(..., stream_stderr=True)` lets the caller show that progress as it happens.
Every command's answer leaves as **UTF-8 when stdout is a pipe** (set once, in `cli.py`'s entry
point): its one client decodes UTF-8, and a Windows pipe defaults to the ANSI code page, where every
non-ASCII character of an answer arrives as U+FFFD.

```json
{"name": "lab01", "engine": "postgres", "version": "18", "mode": "single", "containers_dir": "/opt/containers",
 "password_ref": "LAB01_PASSWORD", "password": "<resolved>",
 "backup_mount": "/opt/db_ops/backup",
 "remote": {"host": "192.0.2.249", "port": 22, "username": "labuser", "password": "<resolved>"},
 "install_docker": false, "force": false, "dry_run": false}
```

**Every service runs under Docker's init (`init: true`)** - in every template, guarded by
`tests/common/test_docker_db_templates.py`. With the database as PID 1, a command run in the container that
outlives its caller (a `docker exec` whose SSH call timed out) is re-parented to the database, and
stopping it makes the database treat it as a crashed child and restart the whole instance. The init
reaps such a process instead. Containers built before 0.37.0 keep their own PID 1 until they are recreated.

**`data_host_dir` / `run_as`** (PostgreSQL single only): the data in a stated host folder
instead of a named volume, the container run as `uid:gid` - an NFS share that squashes every client to
one owner is writable only as that owner.

**`timezone`** (a single instance of any engine): the container's `TZ`, an IANA name such as
`Asia/Ho_Chi_Minh` - the clock the database reads its own time in. Empty: the image's own, UTC. An
`ha-lab` is refused it.

An `ssh_login` (`remote`, and `source`/`destination` for a move) is `host`, `port`, `username` and
a resolved `password` or an absolute `key_file` - never a ref. A **dry run connects to nothing**
for `create-db-docker` and never installs Docker; `move-db-docker`'s reads the source to say what it
would move. The fields are in the reference (`input_create_db_docker`, `output_create_db_docker`,
`input_move_db_docker`, `output_move_db_docker`).

### `run-sqlcmd` — one script, run by the engine's own client where the database is

The SMB SQL Server restore's statements (`sqlcmd_run.py`, with `cli_sqlcmd.py` in front). The
`backup_restore` app decides what to run and what the answer means; this runs it - `via` `local`, `ssh` (a Linux host) or `winrm` (a
Windows host) - with every value in the request, on **stdin only** because it carries a SQL password
and a host password. **It builds the command and `remote_exec` runs it** (R44): the same
Linux PATH, `-C -b` and timeouts as the app's own command; over WinRM a script that prints sqlcmd's
exit code last (`DBABRAIN_SQLCMD_EXIT=`), because pypsrp reports only whether the error stream was
written, and that hands sqlcmd the batch in a file of the login's own temp folder, removed with the run: Windows PowerShell
breaks an argument at its double quotes. No host password means the node's own Windows identity.
Every stdout line is echoed to stderr as it arrives, including the ones a quick batch leaves for
the final drain; a run past `timeout_seconds` comes back `timed_out: true` with what was read,
because a RESTORE LOG cut off mid-way must be inspected rather than retried. The fields are
`input_run_sqlcmd` / `output_run_sqlcmd`.

**`container`** runs the batch with that container's own `sqlcmd` (`docker exec`), for a
host that has none - a VM with only Docker on it. A `sqlcmd_path` left at `sqlcmd` then means the
image's `/opt/mssql-tools18/bin/sqlcmd`.
`via` `ssh` or `local` only: a Windows host runs its own, and a container there is refused.

**PostgreSQL, MySQL and Oracle (MCP `run-sql-script`).** `db_type` names the engine
(SQL Server when absent); its client runs the script, which it reads **on stdin**:
`psql -X -v ON_ERROR_STOP=1 -d <database_name> -f -` (`-X` so a DBA's `~/.psqlrc` changes nothing),
`mysql --batch` (which stops at the first error by itself; `--protocol=TCP` once a port is named), and
`sqlplus -S -L /nolog` reading `WHENEVER OSERROR EXIT FAILURE`, `WHENEVER SQLERROR EXIT FAILURE`, its
`CONNECT`, the script and `EXIT`. Each stops at the script's first error with a non-zero exit code -
the answer is `run-sqlcmd`'s. `instance` is `host[:port]` (Oracle: Easy Connect `host:port/service`);
empty, the client takes the local socket, or Oracle's `/ AS SYSDBA` when there is no login either
(`role` names another privilege). **A password is never a word on a command line**: `PGPASSWORD` and
`MYSQL_PWD` are read from stdin's first line over SSH (as `SQLCMDPASSWORD`), set in the environment
locally, and passed to `docker exec -i -e NAME` by name; sqlplus reads none, so its `CONNECT` is in
the script it reads - and a password holding a double quote is refused, since sqlplus cannot take it.
Over WinRM the script is piped in as UTF-8 (Windows PowerShell 5.1 pipes ASCII to a program).

### `restore-key` — the certificate an encrypted backup needs, by thumbprint

A backup written `WITH ENCRYPTION` is readable only by an instance holding its certificate, and SQL
Server finds that certificate by **thumbprint**. The batch is `lib.sqlserver_certificate.import_batch`,
and the SMB restore and the script restore's shell send the same one: the thumbprint is the SHA-1 of
the `.cer` file, read by the instance itself (`OPENROWSET(BULK ...)`); a certificate already there is
left alone (its private key added if it had none); a requested name that belongs to a different
certificate becomes `<name>_<first 8 hex digits>`. **Nothing is ever dropped**: one default name
(`dbabrain_backup_cert`, `lib.sqlserver_certificate`) serves every server, and a target dbabrain also
backs up holds a certificate of that name that is its own. The answer names the certificate
that holds the thumbprint now; `imported` false means it was already there. `target` connects over
a driver (with `os_login`, on the host as its Windows account); `sqlcmd` (as `restore-full` takes it)
runs it where the SQL Server is. `dry_run` answers the statements and changes nothing.

**Oracle - the TDE keystore (`common/restorekey_oracle.py`).** With `db_type: oracle`
the step places the source's keystore (`ewallet.p12` and/or `cwallet.sso` from `keystore_dir`, on the
host the `host` block names - `docker cp` into a container, owned like its folder, mode 600) in
`<WALLET_ROOT>/tde`, where the instance looks, and opens it. A target with no `WALLET_ROOT` gets
one in its spfile (`wallet_root`, or `$ORACLE_BASE/admin/<sid>/wallet`): static, so it is in effect
from the next start - `restart: true` makes that now, and `TDE_CONFIGURATION` is set after it
(in the spfile ahead of the start it is ORA-46693). A password keystore is opened with
`keystore_password` (`CONTAINER=ALL` on a CDB) and closes at every start, the duplicate's
`STARTUP NOMOUNT` included: `auto_login: true` makes `cwallet.sso` from it. **Another
`ewallet.p12` already there is the target's own and is never replaced** - merging keystores is a
DBA's call. `ok` is the keystore open with keys in it: `OPEN_NO_MASTER_KEY` is the normal state of a
target before its restore - the keys are the source's (`key_ids`), its own database has none yet.
Each command may take `timeout_seconds` (300 when absent). The host block's `runtime` is `docker` or
`linux`. PostgreSQL and MySQL are refused, saying why: their backups carry no engine key.

### `smb-list`, `smb-get`, `smb-delete`, `smb-credential` — a Windows share (0.24.0)

`common/smb.py`, with `cli_smb.py` in front, is the one way to a Windows share (rules R10) - `smbclient` on
Linux, the UNC path on Windows. The app keeps what is its own: which files, which window, what is obsolete.

| Command | What it does |
| --- | --- |
| `smb-list` | every file under a folder of the share, recursively unless `recurse` is false; `suffixes` keeps only some. `data.files`: `{path, name, size_bytes, modified_epoch}`, `path` relative to the folder listed and backslash-separated |
| `smb-get` | one file to `local_path`; `bytes` is what arrived. A non-zero `exit_code` is an answer - with a file still being written the code says nothing reliable, so the caller compares `bytes` with the listing |
| `smb-delete` | **forced, one file** (0.38.0): refused without `"force": true`, refused for two paths or more, never a pattern. A share has no host to hash a file on, so a file dbabrain recorded is deleted through its host (`delete-verified-file` over WinRM or SSH); this clears ONE stray file. `DELETED` or `FAILED` in `results` |
| `smb-credential` | stores the login Windows uses for a host's UNC paths (`CredWriteW`, as `cmdkey /add` stored it - never a program with the password as its argument). Off Windows it answers `registered: false` - `smbclient` takes the login with every call - and that is not a failure |

**One answer shape, two ways in.** `backend` is `unc` on Windows (the share's own path, after the
login in the request is stored) and `smbclient` elsewhere; either may be named. The listing parser
makes every path relative to the folder listed whatever its separators.

**`min_protocol`** is the oldest dialect `smbclient` may speak: `NT1` for a Windows
Server 2003 host, which speaks SMB1 only - Samba 4.x starts at SMB2 and times out on one.
Absent keeps smbclient's own minimum; a value it does not know is refused by name. The offload sets
it on the source share from the server's `cmd_access.smb_min_protocol` (never assumed from `wmi`).

**`io_timeout_seconds` (2.1.0)** is how long `smbclient` waits for each SMB request (its `-t`), a whole
number 5 to 3600; absent keeps smbclient's own 20 s. Over a slow link one parallel read can outwait 20 s, and
smbclient then fails the whole transfer with `NT_STATUS_IO_TIMEOUT`. The offload states it on the source share from the entry's `offload_smb_timeout_seconds`; the `unc`
backend ignores it.

**All four are stdin only**: every request carries the share's password. It never reaches a command
line - `smbclient` reads it from an auth file this module writes 0600 and deletes after the call, and
on Windows the login is written by `CredWriteW` in this process (`cmdkey /pass:` put it on a
command line - rule R56). The fields
are `input_smb` and `output_smb_list` / `_get` / `_delete` / `_credential`.

### `prepare-staging`, `finish-staging` — a restore's staging, step by step (0.38.0)

A cross-machine restore stages its backups on the target, one step a command, and **no command of
this module copies a byte or deletes a file**. The app resolves the two logins and calls, in order:

| Step | Command |
| --- | --- |
| which files, and the staging made ready | **`prepare-staging`** - the files are the path prefixes `include` states (`[]` or absent: everything). That is how a PostgreSQL or SQL Server chain arrives: the restore reads it by LSN from the backup catalog and states it, never from the folder's names, stamps or file times. `chain` (read only when `include` is absent) asks RMAN at an Oracle source instead - `RESTORE DATABASE PREVIEW` plus the catalog, in `container` or on the host itself with `oracle_home` / `oracle_sid`; with `point_in_time` the whole directory travels, RMAN deciding what the moment needs. A `chain` whose `db_type` is `postgresql` or `sqlserver` is refused, and so is `chain.databases` - an RMAN directory holds a whole instance. For `copy_selection: window`, `window_hours` adds every other file the source wrote in that many hours, so a window is never less than the chain. **A certificate or key (`_cert/`, `.cer`, `.pvk`) is never selected** - a restore imports it from dbabrain's vault - nor a copy's or an encryption's partial file. With `make_readable` (the default) a source folder holding something its login cannot read gets `sudo -n chmod -R a+rX` first: it never asks for a password, and what stays unreadable is named by the listing. It makes the target folder, proves it writable, marks it (a file named by `staging_marker`, `.dbabrain-staging` when absent), recreates every folder including the empty ones, and answers `files` (everything selected), `pending` (what still has to travel: a file the target holds at the same size and no older is skipped, unless `replace` names it), the room it measured for them, and `absent_at_source` / `folders_absent_at_source` - staged files and folders the source no longer has, named and never removed. A target folder that holds files, none of them at the source, and no marker is refused. `plan_only` answers the selection and opens no target. **`incoming`** instead of a source: the files the caller already knows (`{path, size_bytes}`, relative to `target_dir`) - the target half alone, for a restore that decrypts each `.age` on its way: the folder made, proven writable and marked by the same rule, every parent folder made, and the files not there yet at that size held to the room; a source, chain, include, window, replace or `plan_only` beside it is refused. With `dry_run` it reads only: whether the folder is there and whose (`staging`, `refused`), and whether the rest fit (`pending_bytes`) |
| the bytes | **`copy-files`** (above) - each pending file with the size and sha256 its source was just hashed to, written under a partial name and put in place only when they hold; `overwrite: true`, since `prepare-staging` decided each must travel |
| the files' times, the engine's access | **`finish-staging`** - each landed file given its source's time (the skip rule of the next run reads it, and PostgreSQL dates a backup by its manifest's), and `chmod -R a+rX` on the staging for the engine's own uid (on a Windows target nothing: the folder's ACL - below) |
| what the source no longer has | `delete-verified-files` / `delete-empty-folders`, by the restore, with the staged copy's recorded facts - one left behind stops the restore (`docs/08`) |
| the listing | `list-backup-files` |
| instance metadata | `sqlserver-replay-instance`, before the databases and after them. By hand, `restore-metadata` applies named `.sql` files of a bundle (`files`, in the caller's order, split on `GO`) to the instance `target` names - read on this machine, or on `host` when the request names one - each file's failure reported on its own; `dry_run` plans |
| the restore | `restore-full` / `restore-diff` / `restore-log`. Without `overwrite_existing: true` a restore replaces nothing, on every engine and in any state: a SQL Server full starts its batch with a guard that raises when the target holds the database **in any state**, naming the state, and carries no `REPLACE`; a PostgreSQL full / diff reads the target's data directory first (`common/restorestep/target_holds.py`: a cluster with a database or relation of its own, OID 16384 and up) and an Oracle full asks the open database for segments owned by its own schemas - each stops before the target is touched, and what cannot be read is refused. The answer says what the target held (`target_held`) |
| the check | `verify-restore` - its message names each unusable database and why (*cluster: ... pg_amcheck did not finish within 3600 s ...*), not only a count. Each SQL Server row also carries `restored_to` - what the target's own `msdb.dbo.restorehistory` recorded of that database's last restore (`stop_at`, `last_backup_finished`, `last_backup_type`, `restored_at`; the source's clock), absent for a database never restored there |
| the cleanup | `backup_restore` itself: `list-files` on the staging, then one verified delete per file a proven copy recorded (`delete-verified-files`) and `delete-empty-folders` for an emptied set - **after** the verify |

**Every limit is the request's.** None of these commands waits on a number of its own where the
request can state it: an Oracle or PostgreSQL `restore-full` / `-diff` / `-log` requires `timeout_seconds`
(60 and up - RMAN, the rebuild or combine, a copy into the container and the PostgreSQL swap), PostgreSQL with `wal_dir` also
`recovery_timeout_seconds` (into a container, or onto the host itself, where the step stops the cluster,
rebuilds it with its recovery configuration and the request's `port`, starts it with `pg_ctl` and waits; Oracle there
takes `oracle_home`, exported before `sqlplus` / `rman`); an Oracle import requires `timeout_seconds`, `length_semantics` and
`default_tablespace`; `verify-restore` requires `timeout_seconds` for the Oracle / PostgreSQL state query
and, with `consistency`, `consistency_timeout_seconds` (and `consistency_jobs` on PostgreSQL);
`list-backup-files` requires `timeout_seconds` on Oracle and PostgreSQL. A request without one is refused
by name. `restore-by-id` hands each from its entry (`restore_timeout_seconds`,
`recovery_timeout_seconds`, `verify_timeout_seconds`, `checkdb_timeout_seconds` / `checkdb_jobs`,
`listing_timeout_seconds`, the `IMP_*` env - `docs/08`). A PostgreSQL step also takes the entry's `source_jobs_enabled`: `false` holds the
source's subscriptions, `pg_cron` jobs and WAL archiving on the copy, before its first start. The short probes inside a step (`docker inspect`, stop / start, a state read,
the PDB's own SQL) keep their bounds as the command's.

**The three old names are refused.** `backup-chain`, `copy-backup-dir` and `prune-staged-backups`
read their request - a malformed one is still said to be malformed - and answer a failure naming
what replaces them; no host is reached.

**What the split costs.** A PostgreSQL base backup is thousands of small files, and a copy per file
pays the link's latency per file. That is the price of every staged file being held to its bytes and
sha256 as it lands.

Both are **stdin only**: their requests carry SSH passwords. A login is `host`, `port`, `username`
and a resolved `password` or an absolute `key_file` - never a ref. The work is
`dbabrain/common/backup_copy.py`. The fields
are `input_`/`output_prepare_staging` and `_finish_staging`; the refused ones keep their input
entries and answer `output_refused_command`.

### A Windows target over SSH: `"platform": "windows"` in the login (0.39.0)

A restore onto SQL Server running natively on Windows (`docs/08`) stages its
backups on a Windows host reached over Windows OpenSSH. The logins `prepare-staging`, `finish-staging`,
`copy-files` and `fetch-decrypted-file` take say which kind of host they reach - `"platform": "linux"`
(what a login that says nothing still means) or `"windows"` - stated by the caller, never guessed from a
path (`filecopy.login_platform`; any other value is refused). On a Windows login:

- **The folder is a drive path** - `target_dir`, a file's `target`, `target_path` - with either
  separator (`C:/dbabrain_restore/X`, `C:\dbabrain_restore\X`); SFTP is handed it as Windows OpenSSH
  names it, `/C:/dbabrain_restore/X`, an absolute POSIX path, so the walk relates every file to it as on
  Linux, and the drive itself is never made. A POSIX path on a Windows login, and a drive path on any
  other, is refused before a host is reached (`lib.restore.windows`).
- **The free space** `space_check` is held to is asked of the drive in PowerShell
  (`restore_space.windows_free_space_script`: `DriveInfo.AvailableFreeSpace`, the room this login has,
  PowerShell 2.0 and up), sent as `-EncodedCommand` because a command over Windows OpenSSH reaches
  cmd.exe, where `df` answered nothing.
- **Nothing is made readable**: no `sudo -n chmod` at a Windows source, and `finish-staging`'s
  `open_for_engine` changes nothing - SQL Server's service account reads the staging through the
  folder's ACL, granted once by the operator; the answer is `opened_for_engine: false`, and the reason
  is said on stderr. The files' times are still set over SFTP.
- **Every file is written over SFTP**, whatever `transfer` says: a Windows host has no `cat` to write a
  channel into. `transfer` still says how the source is read (the repository's `cat` stream, for one).
  The partial is put in place by `posix-rename` (replacing) or a plain `rename` (which refuses an
  existing name) exactly as on Linux.

**Or over WinRM:** a target login may say `"method": "winrm"` (with `"platform": "windows"`, or
it is refused) - a Windows host reached by WinRM alone. `prepare-staging` (`incoming`), `finish-staging`
and `fetch-decrypted-file` then open PowerShell remoting: the staging's SFTP calls are answered by
`remote_exec.WinrmFiles` (`listdir_attr`, `stat`, `mkdir`, a small file written whole, `remove`, `utime` -
one PowerShell command each; no bulk bytes), the free space by the same PowerShell script, and the
plaintext streamed by `WinrmSession.put_stream` into its partial name, never through a local file or the
host's %TEMP%. A winrm login as a copy's **source** is refused (a source is read over SFTP). `push-file`
to a host block with `access: winrm` streams the file the same way and holds the host's count to what was
sent.

The host blocks the other steps take are `runtime: windows` with `access: ssh` (or `winrm`) - `file-checksum`,
`list-files` (which answers Windows' own paths, `C:\...`), `delete-verified-file(s)`,
`delete-empty-folder(s)`, `push-file` - and speak PowerShell there. `push-file` finds the parent
folder of a Windows path written with either separator, and quotes the folder it makes.

### A fallback in *how* is reported, and can be pinned (0.26.0)

The no-fallback rule is about *which* thing is acted on: that is stated, or the
command does not run. *How* it is done may still step down to a second way - the second way is what
reaches a 2008 R2 instance or a host without `tar` - but the answer **always says which way ran**,
and where there is a choice the way **can be pinned**: a pinned way that cannot be used is an error,
never a reason to try the other.

| What steps down | The answer says | To pin it |
| --- | --- | --- |
| a SQL Server connection: ODBC, then pymssql | `run-sql` -> `tool.actual`: `driver`, `encryption`, `fell_back`, every attempt | `sqlserver_driver` on the instance - a named ODBC driver that fails is an error; `pymssql` goes straight there |
| a staged file taking its name: `posix-rename`, then remove + rename | `relay-file` and `send-file` -> `replace_mode` (`posix-rename` / `remove+rename`) | none - a server without the extension has no first way. The second is not atomic: between its two steps the destination does not exist |
| a command over WinRM: `pypsrp`, else a local PowerShell driving `Invoke-Command` | `run-cmd` -> `backend` (`pypsrp` / `powershell`; over WMI `powershell` from a Windows node, `impacket` from a Linux one), absent over SSH and locally | the install: `pypsrp` is used whenever the `[winrm]` extra is there. The second cannot authenticate to a WORKGROUP host and says so (`_name_the_missing_backend`) |
| `docker`, then `sudo docker` | **not reported yet** - the host's own shell decides, at the moment of use (`lib.shell.docker_cli`), and no answer reads it back | `"sudo": false` on the host block: plain `docker` only |

The copy between two hosts does not step down. A restore entry's `copy_mode`
(`dbabrain/lib/restore/copy_mode.py`) names `copy-files`' transfer: `cat` and `sftp` are pinned, `auto`
is the cat stream, and a way that fails is tried again as itself. An entry still saying `tar` is
refused by name.

### `metric-batch` — one target's metrics, run one after another (0.24.0)

The metrics app's execution (`metric_batch.py`, with `cli_metric_batch.py` in front). `metrics` decides what is due, which file fits the target, the
environment a script gets, the password and the argv of a local script; this runs the items, in
order, and answers for each - and `metrics` grades the answers (the JSON-rows contract, severity,
overrides, the stored row).

**One process per target, not per metric.** A process for each metric would spend longer starting
interpreters than the interval between passes. So a target's due metrics go out together, except that a windowed metric - CHECKDB, an index scan, a
restore validation - runs in a batch of its own and never holds the quick ones back from the store.

Three item kinds: `sql` (the driver connect - SQL Server to `master`, the metric does its own
`USE` - PostgreSQL with `pg_catalog` alone for its `search_path`, so no function of a database's own is run
by a metric, and its per-database walk - or the legacy-Oracle bridge), `script` (shipped over SSH
or WinRM with its environment prepended) and `local` (run on this machine with the argv the request
states). **A failure is data, never a stop**: an item answers with `error` - its message, the phase
the raiser declared (`connect`/`execute`, empty when it could not tell) and whatever output there
was - and the batch still succeeds. **Every item is timed** (0.30.0): `duration_seconds` is its wall
time - for `sql` the connect, the statement and the close, which is what a client of that server
waits - on a failure too, inside `error`; a script keeps the time it states itself. `metrics` stores
it as the row's `execution_time`. **A clock reading** (2.1.0): a `sql` or `script` item with `clock: {reference: [NTP
servers]}` answers `clock: {sent_at, received_at, around, reference}` - the instants around the statement alone, the
connection already open (`around: statement`), or around the whole call - a script's remote session, the 8i
bridge's login and statement (`around: call`) - and this node's offset from the first reference that answered
(`ntp_client`, SNTP; its `tried` list says why each earlier one did not). The metric's grader, a `local` item the
metrics app sends next with that reading, turns it into `INSTANCE_CLOCK`'s and `OS_CLOCK`'s rows (docs/04,
*Graders*). **Stdin only**: the request carries the target's password and
the secret refs its configuration names (never the whole store). The fields are
`input_metric_batch` / `output_metric_batch`.

What `metrics` stores for each outcome is held by `tests/metrics/test_metric_outcomes_survive_the_batch.py`:
23 scenarios - rows, empty, connect and execute failures, a
missing credential, a per-database cluster with one database refused, ssh rows, a non-zero exit,
non-JSON stdout, auth rejected, a command and a connect timeout, env secrets, a local script and
its timeout, a docker container, the 8i bridge up and down.

#### The standing form: `metric-batch - --standing`

A collect pass does not start this command once a batch. It keeps a few processes of it and hands
them its batches one after another (docs/04, *A pass keeps a few `metric-batch` processes*;
docs/15, *Processes that stay*). The command that stays is the same command, asked for with one word
after the `-`:

```bash
python -m dbabrain.common.cli metric-batch - --standing
```

It is **not a new command** and has no entry of its own in the reference: every request on its
stdin is a `metric-batch` request, held to `input_metric_batch` before it runs (R49), and every
answer is the response `metric-batch -` prints, held to `output_metric_batch` - the same function
builds both (`cli_metric_batch._answer`), on one line here (`lib.response.one_line`). By hand, the
one-shot form is the one to use.

`common/cli_standing.py` is the loop around it, written for any command (`serve(command, answer)`):

| It | How |
| --- | --- |
| says when it is ready | its first line, after its imports: `{"standing": {"pid", "served": 0, "retire": "", "detail": ""}}` (`lib.standing_form`) |
| answers a request | one line of JSON in; the response on one line out, then a state line - `served` so far, and `retire`: why it must be given no other request, empty while it may |
| ends | when its stdin ends. A last line with no newline is a request its owner did not finish writing: never run |
| answers a line that is no request | as the one-shot does - `error_kind: request`, the same words - and goes on |
| remembers nothing | each request runs in a copy of the context the process started with; after each, the environment, the working directory and the socket default timeout are compared with what the process started with and **put back** |
| says when it cannot promise that | `retire` = a request changed the environment (`detail` names the variables, never a value), the working directory or the socket default timeout, or left a thread running (a WinRM call abandoned at its timeout). Its owner ends it and starts another - what every request got before |
| keeps its pipes to itself | the request and answer pipes are moved to descriptors nothing inherits; 0 and 1 are the null device and stderr for the life of the process. A script a batch starts reads the end of stdin - never the next request, another target's, with its password - and what it prints goes to stderr, never into an answer |
| does not finish for nobody | the end of stdin while a request is running means its owner closed the pipe or died: it ends what it started (`lib.process_liveness.stop_own_children`) and itself, exit 3 |

What a batch could have left in a process that used to end, read along its path: the batch's connect
failures (a ContextVar, reset by the batch and dropped with the request's context); connections
(each closed where it was opened, success or failure); **pyodbc's connection pool** -
`open_sqlserver_odbc` sets `pyodbc.pooling = False` before every connect, because with pooling a
closed connection stays logged in at the driver manager for its next user (always on Windows; on
unixODBC when `odbcinst.ini` says so), and a kept process would hold a login on every SQL Server it
had asked; Oracle's thick mode, which switches the whole process and is never asked for by a batch.
A secret arrives on the stdin pipe, lives in the request's objects and goes with them: no argv, no
file, no log.

**It opens no store.** A metric does not read dbabrain's store: the
earlier results a metric declares as `store_reads` are read by the pass and travel **in the
request**, in the item's `env` (`DBABRAIN_STORE_READS`), as they reach the one-shot. The process
that stays holds no module of `dbabrain.db` (R04) and reads no `store_config.json` (R09); the
collector is started with a copy of the process's environment plus the item's, so the rows are
never in the process's own environment and are not there for the next request
(`test_stored_rows_reach_a_batch_in_its_request_and_the_process_opens_no_store_and_keeps_none`).

**It has no number of its own.** No wait, no size: a request and an answer are a line of any
length, as a one-shot's stdin and stdout are, and the three numbers of the kept processes are the
pass's, read from its node's catalog (docs/04).

Tests: `tests/common/test_a_standing_process_remembers_nothing_of_a_request.py` (the loop, with a
stand-in command; the store's rows, with the real one), `tests/common/test_metric_batch_standing_answers_as_the_one_shot_does.py` (the
real command: field for field as the one-shot, two different targets in a row),
`tests/common/test_a_metric_connection_that_is_closed_is_closed.py`.

### `table-info`, `object-source`, `db-activity`, `query-plan` - inside a database, and what it runs now (1.1.0)

What an agent reads before it writes a query. `common.db_inspect`, one SQL of its own per engine, run through `sql_run` like the catalog
commands, with the rights of the login the request states; an app (MCP, the bot) fills it from a `server_id`.

| Command | Answers | Engines |
| --- | --- | --- |
| `table-info` `{"object": "dbo.Orders"}` | `columns` (type, length, nullable, identity, computed, default), `indexes` (keys, included, filter, unique, primary, disabled), `row_count`, `reserved_mb` | SQL Server, PostgreSQL, Oracle, MySQL |
| `object-source` `{"object": "dbo.usp_x"}` | `objects`: each definition of that name - procedure, function, view, trigger (Oracle: package, type, from `ALL_SOURCE`) | the four |
| `db-activity` `{"view": ...}` | `requests` running now, `blocking`, `waits` now, `top_queries` since the plans were cached, `deadlocks` (SQL Server 2017+, an older one is refused with its version: the last `max_rows` from system_health, a row per process with its statement, the locks held and waited for), `errorlog` (SQL Server: `sp_readerrorlog` - not the xp, which `VIEW ANY ERROR LOG` does not open - newest line first - `log_number` 0 the current log to 99, `search` a substring; run-sql refuses it as an EXEC, so this is an agent's only way to the log; 2022+ needs `VIEW ANY ERROR LOG`, earlier `securityadmin`, and the refusal says so; PostgreSQL the newest log file but `log_number` in `pg_ls_logdir()`, its last 1 MiB read by `pg_read_file` - `logging_collector` must be on, and when it is off the answer says where the log goes instead; needs `pg_monitor` + `pg_read_server_files`; Oracle 12.2+ `V$DIAG_ALERT_EXT`; MySQL 8.0.22+ `performance_schema.error_log` - those two keep one log, `log_number` 0 only; each refusal names the grant); `max_rows` 1-1000 (50). PostgreSQL and Oracle have no `deadlocks` view: refused, naming the views they have | SQL Server, PostgreSQL (`top_queries` needs `pg_stat_statements`), Oracle - and Oracle 8i behind its bridge (`requests`, `blocking` from `V$LOCK`, `waits` from `V$SESSION_WAIT` with the idle events named, `top_queries` by logical reads and hash value; `errorlog` answers that 8i keeps the alert log as a file only and names `background_dump_dest`); MySQL every view (`blocking` from `sys.innodb_lock_waits` - row locks, a metadata lock shows in `waits`; `waits` from the process list, InnoDB's `LOCK WAIT` named - `performance_schema.events_waits_current` ships switched off; `deadlocks` the latest one `SHOW ENGINE INNODB STATUS` keeps, a row per transaction, the victim first - `blocking`, `waits` of others and `deadlocks` need `PROCESS`, and the refusal says so) |
| `query-plan` `{"sql_text": ...}` | the estimated plan - **compiled, never run** (SQL Server `SHOWPLAN_XML`, with `estimated_cost`, `top_operators`, `missing_indexes`; PostgreSQL and MySQL `EXPLAIN` without `ANALYZE`; Oracle `EXPLAIN PLAN` under a statement id of its own, read back through `DBMS_XPLAN.DISPLAY` and `PLAN_TABLE` for the cost and operators, then rolled back - `PLAN_TABLE` is a session-private temporary table; one statement only, a `GO` line refused) | the four |

A name is checked to be a name (letters, digits, `_ $ # @ -`, spaces, dots, and `[ ] " \`` around a part) and
written in as a literal. `query-plan` refuses a GO line and a `SHOWPLAN` / `NOEXEC` / `PARSEONLY` / `FMTONLY` in
the statement on SQL Server - a batch that switched the showplan off would run what follows - and a second
statement after an `EXPLAIN`. Over MCP they are tools that read.

### `compare-databases` - two databases side by side, read only (2.1)

What a restored copy holds that the live database lost - the answer an incident restore owes its requester.
`common.database_compare` (CLI face
`cli_compare.py`) reads both and answers `tables` (`source_rows`, `destination_rows`, `difference` = destination
minus source), `only_in_source`, `only_in_destination`, `same_count`, `differing_count`:

```bash
python -m dbabrain.common.cli compare-databases "@request.json"
# {"source": {"target": "<server_id>", "database_name": "SALES"},
#  "destination": {"database_name": "SALES_restored"}, "tables": ["dbo.Order*"], "exact": false}
```

- **One instance or two.** Each side carries its `connection`; an app fills it from the side's `target`
  (`request_fill`, per side as for `copy-schema`). A destination with neither is the source's instance.
- **The catalog unless `exact`.** SQL Server's `sys.partitions` is current; PostgreSQL's `reltuples`, MySQL's
  `table_rows` and Oracle's `num_rows` are statistics, and `rows_from` says so. `exact: true` counts each table
  with `COUNT(*)` on both sides - every table read, so on a production database a by-hand choice.
- **A table whose count runs its owner's code is not counted**, and is named in `not_counted` with what it runs: a security policy that
  filters it, and on PostgreSQL what an index, a partition key or statistics call while the statement is planned. It would run with the
  rights of the login of the comparison. `run_source_code: true` counts it; over MCP it is not offered.
- **One engine on both sides**, and a table named differently only in case is one table. Nothing is written; a
  side that names no database, or the same database twice, is refused before anything connects.

### Where the layer does not meet this yet

Stated plainly so packaging is not a surprise. What still resolves against `data/` here is the
resolver tier and nothing else: the 9 modules of `READS_LOCAL_CONFIG`, each a command whose subject
is the configuration (R09). `rotate-password` and `check-secret` fill their own targets the way the
apps do (`lib.data_sources.request_fill`) and read the store through `lib.data_sources` /
`lib.secret_text`. New code takes
parameters and lets the app do the lookup. `sqlserver_instance.load_policy` reads nothing either:
it takes the policy the request states (`policy`, filled by `request_fill.instance_policy`) and
refuses a request without one.

---

## Modules

| Module | Responsibility | Key public API |
| --- | --- | --- |
| `cli.py` and what it was split into | `cli.py` is the entry point: `main` (every failure answered in the envelope, with its kind), `_dispatch` (every command name, in one place - two guards read it there), and the commands that read or write configuration (the registrars, `secret-set`, `rotate-password`, `check-secret`, `check-identifiers`, `check-secret-literals`, `metric-severity`, `list-targets`, `inventory-summary`, `self-status`, and `lift-example` beside `secret-set`). What reads nothing but its request moved out: `cli_usage.py` (the help text), `cli_request.py` (the request reader; `refused()` is the refusal alone, which a command's standing form holds each of its requests to), `cli_sql.py` (`run-sql`, `trace-session`, `db-status`), `cli_host.py` (`run-cmd`, the four file transfers, `probe-host`), and `cli_gate.py` (the gated operations, `authorize`, `ask`). Those five are named config-free in `tests/tree/test_common_layers.py`; `cli.py` re-exports every name they hold. `main` names the command it answers (`cli_request.COMMAND`), and the reader holds every request to that command's reference entry before the command sees it - a wrong value or a missing required field is refused with `error_kind` `request`, the field named (rules R49, `lib/request_check.py`). | `main`, `_dispatch`, `_read_json_request` |
| `cli_standing.py` | A command's standing form: the process stays and answers one request a line, remembering nothing of one for the next. Today `metric-batch - --standing`; the section *The standing form* above. | `serve` |
| `sql_execution.py` | SQL Server connection helpers: driver selection (ODBC 18/17/…), TLS-error fallback (pyodbc's connection pool switched off before every connect - closed means closed), the pymssql cursor adapter, output converters for types pyodbc cannot decode (`datetimeoffset`, a `sql_variant` holding an integer), batch splitting, and credential/secret loading. It executes nothing: `sql_run.execute_capture` is the one batch reader (rules R11). | `connect_sqlserver`, `build_sqlserver_conn_str`, `choose_sqlserver_driver`, `sqlserver_driver_candidates`, `register_output_converters`, `decode_timestampoffset`, `split_sql_batches`, `resolve_password`, `load_credentials_file`, `load_secret_text`; `MAX_RESULT_ROWS`, `SQL_SS_TIMESTAMPOFFSET`, `SQL_VARIANT_INTEGERS` |
| `sql_run.py` | **Single source of truth** for *running SQL against one database target*, on **any** engine (sqlserver / postgresql / mysql / oracle): take the login the request states (`connection`, required - nothing is looked up), connect (via `db_connect`; **SQL Server always lands in `master`** unless the request names a database — scripts `USE` themselves), run the batches, capture the first result set with a row cap, and roll back unless `commit` is asked for. **Input is a JSON object** — the same shape a config file, a Telegram command, or the CLI passes through untranslated. See [the section below](#running-sql-on-one-database-sql_run). | `run_sql`, `SqlRunRequest.from_json`, `json_safe_result`, `connect_target`, `execute_capture_first`, `query_rows` / `query_value` (the one way a module holding a connection reads rows, rules R11); `SqlRunError`; `DEFAULT_MAX_ROWS`, `DEFAULT_TIMEOUT_SECONDS`, `QUERY_ROWS_CEILING` |
| `sql_on_host.py` | **`run-sql` on the database's own host** (`sql_access.method` `host`): in over SSH or WinRM, or into the container, the engine's own client there - SqlClient (through `hostsql`), sqlplus, psql, mysql - signed in as the host's OS user (`login: "os"`) or the connection's login; the output read back into `run-sql`'s `result_sets`, the batch rolled back unless `commit`. The client never gets a command of its own from the SQL. See [the section above](#on-the-databases-own-host-as-its-operating-system-user-sql_accessmethod-host). | `plan`, `run`, `execute`, `read_answer`, `check_client_text`, `csv_records`; `HostSqlError`; `LOGINS`, `CLIENT` |
| `hostsql.py` | A SQL Server reached **as the host's OS account**: `connect(target)` answers a DB-API connection whose cursor runs each statement on the host - one PowerShell script over WinRM, .NET `SqlClient` to `localhost,<port>` with Integrated Security, the SQL base64 inside the script - and reads back every result set with its types (int, Decimal, float, datetime, bytes, bool, text, NULL) and SQL Server's own errors (`Msg <n>`). Taken when a restore step's `target` carries `os_login` (the host login, `runtime: windows`, `access: winrm`); without it, `db_connect.connect_engine` as before. `list-backup-files`, `restore-key`, `restore-full`/`-diff`/`-log`, `verify-restore` and its CHECKDB connect through it. No `?` parameters, no transaction across statements; an SSH login refused (rules R56). `batches_script` / `read_batches` are the same reading for `run-sql` on the host: GO batches on one connection, in one transaction rolled back unless asked to commit, in the database named, each set cut at `max_rows`, with who signed in. | `connect`, `HostSqlConnection`, `HostSqlCursor`, `script`, `read_answer`, `batches_script`, `read_batches`; `HostSqlError`; `NO_LIMIT_SECONDS`, `ENDS` |
| `db_connect.py` | **Single source of truth** for *opening a connection to one database*, on every engine dbabrain supports (sqlserver / postgresql / mysql / oracle) — what `remote_exec` is for reaching a VM. Owns driver import (lazy, per engine), default port and database per engine, and the in-server statement timeout each engine spells differently (`statement_timeout` / `call_timeout` / `read_timeout` / `command_timeout`). Running the SQL is separate (`sql_run.execute_capture`). | `connect_engine`, `normalize_db_type`, `default_database`, `parameter_style`; `DbConnectError`; `SUPPORTED_DB_TYPES`. Whose names a statement is read by: `login_names`, below |
| `ssh.py` | **Single source of truth** for the SSH *connection*: opening a paramiko client (key or password, no silent agent/interactive fallback unless asked). Connect failures are classified where the paramiko exception type is still available, so callers never pattern-match a message to tell "wrong password" from "host unreachable". Auth **resolution** is `lib.data_sources.ssh_auth`'s — `resolve_ssh_key` (a bare name resolves inside **`data/ssh_keys/`**) and `resolve_ssh_password` — and the exception names are `lib.ssh_errors`'s. Only the exception names are re-exported here: the caller hands over a key path and a password (R09). | `open_ssh_client`, `open_key_file`; re-exported from `lib.ssh_errors`: `SshError` + `SshAuthError` / `SshConnectError` / `SshTimeoutError` / `SshHostKeyChanged`; `KNOWN_HOSTS_ENV` |
| `remote_exec.py` | **The one executor** (rules R44): *everything run on a host* - a command, a script, a stream piped between two hosts, a file over SFTP - over `ssh` (paramiko), `winrm` (pypsrp, or a local `Invoke-Command` wrapper), `wmi` (the session is `common.wmi`'s) or `local` (subprocess). A script is placed as a file and run with stdin closed; output can be handed on line by line. **Input is a JSON object** — the same `cmd_access` shape stored in `db_instances.json`, optionally plus a `remote_credentials` entry — so config travels into the API untranslated; output is a `RemoteResult` that is JSON-shaped too. The `Invoke-Command` *builders* are `lib.powershell`'s, re-exported here. See [the section below](#reaching-a-vm-remote_exec). | `open_session`, `run_command`, `run_script`, `SshSession.open_stream` / `.sftp`, `stream_on` / `channel_on` / `sftp_on` / `raise_rekey_limits` (a session's connection, for the file copy), `RemoteAccess.from_json`, `RemoteResult`, `shell_prelude`, `script_file_command`, `windows_path`, `build_invoke_command_script` / `build_invoke_command_argv`, `resolve_secret_value`; `RemoteExecError` and its subclasses `RemoteAuthError` / `RemoteConnectError` / `RemoteTimeoutError` (and its `RemoteCommandTimeoutError`) |
| `run_as.py` | As whom a host's metrics are read (`cmd_access.run_as`, 2.10.0): asks the host once a batch whether its login may be root or is an administrator, and runs a script through `sudo`, the password on stdin. Read by `metric_batch.py` alone; opens its sessions through `remote_exec` |
| `wmi.py` | `cmd_access.method: "wmi"`: a Windows host with neither SSH nor WinRM - Windows Server 2003, the Oracle 8i hosts - reached over WMI (DCOM, port 135). `WmiSession` runs a command under `cmd.exe` and answers its exit code and its output (stdout and stderr together); `query()` reads WQL rows and starts nothing on the host. The round trip stays inside WMI because 2003 speaks only SMB1 and Windows 11 has that client off: the script goes into `HKLM\SOFTWARE\dbabrain\run\<id>`, one `Win32_Process.Create` echoes a VBScript runner into `%SystemRoot%\Temp` and starts it under `cscript`, the runner takes the script out of the key, writes output and exit code back into it and deletes its files, and the session deletes the key. A run past its deadline is stopped with `taskkill /T` and its files removed; a runner gone without an exit code is an error, never a 0. Two backends, chosen by the node: a local PowerShell kept open for the session on Windows (nothing installed), impacket (the `wmi` extra, never on Windows - Defender quarantines it) on Linux. No stdin: a value handed as `env` is in the registry key until the runner starts, then in a `.cmd` file only the login reads while the run lasts. The text of each step is `lib.wmi_run`. | `WmiSession` (`run`, `run_script`, `query`, `windows_directory`), `WMI_BACKEND_POWERSHELL`, `WMI_BACKEND_IMPACKET` |
| `session_trace.py` | Every open transaction on a SQL Server, with the **application user** behind it. On a three-tier estate every session reads `login=<service account> host=<app server>`, naming nobody; Dynamics AX writes the caller into `sys.dm_exec_sessions.context_info` and this decodes it, then resolves the id through `USERINFO`. Returns age, log bytes written, locks held and who is blocked — `log_bytes_used` is what separates "a client walked away mid-transaction" from "work in progress", which need opposite responses. Runs through `sql_run`, so it is read-only by construction. **PostgreSQL, Oracle and MySQL** answer the same question from their own views, one statement each in the same shape - `pg_stat_activity` where `xact_start` is set (its `application_name`), `v$transaction` joined to `v$session` (`CLIENT_IDENTIFIER`, `MODULE`, `ACTION` as `app_user` / `app_module` / `app_action`, undo records), `information_schema.innodb_trx` (rows locked and modified; the last statement from `performance_schema`) - with the same filters, a blocker listed whatever its age; the `context_info` decoding and the `USERINFO` lookup are SQL Server's alone. **`sql_id` 18 runs a similar query as a SQL task, and that is deliberate, not duplication** — see `docs/05_sql_task_runner.md`. | `trace_sessions`, `describe` |
| `secret_check.py` | **Single source of truth** for *proving a secret still logs in somewhere* — the read-only sibling of `password_rotation`, sharing its target resolution so an audit and a rotation can never disagree about where a secret lives. Resolves a ref by walking **every** config that can name it (`db_instances` database login or `cmd_access`, `docker_db_connections` — which carries the published non-default port — `restore_config`, `users.json` `remote_credentials`) and never reads a host from the ref's own name. When `cmd_access` does not state a method the protocol is **probed** (SSH 22, then WinRM 5985/5986) rather than assumed. Distinguishes the four things that all used to read "unreachable": `UNREACHABLE` (nothing answers), `NO_MANAGEMENT_PORT` (host is up on RDP but has no scriptable way in), `AUTH_FAILED` (the credential is wrong), `NOT_A_LOGIN` (key material or a service token). **Input is a JSON object**; `{}` checks the whole store. | `check`, `check_ref`, `resolve_check_target`, `oracle_service_for_host`; `SecretCheckError`; `NOT_A_LOGIN`, `HTTP_LOGINS`, `SSH_PORT`, `WINRM_PORTS` |
| `password_rotation.py` | **Single source of truth** for *changing a database login's password* — on the server **and** in the secret store, as one operation. A rotation done as two steps drifts: an `ALTER LOGIN` nobody records leaves dbabrain authenticating with a dead password; a store edit nobody applies leaves a password the server never accepted. Fixed order per target: connect with the current password (a target whose current password already fails is **skipped**, never guessed at), issue the engine's change statement, **re-authenticate on a new connection** (the session that issued the change stays valid, so checking on it proves nothing), then store. A failed verify is rolled back inline with the value the process still holds. Every target gets its **own** generated password. **Input is a JSON object**, like `sql_run` and `remote_exec`. See [the section below](#rotating-a-login-password-password_rotation). | `rotate`, `rotate_ref`, `persist_rotated`, `strip_secrets`, `generate_password`, `build_change_statement`, `select_refs`, `resolve_ref_target`, `target_from_ref_name`; `PasswordRotationError`; `SUPPORTED_ENGINES`, `DEFAULT_PASSWORD_LENGTH = 28`, `MIN_PASSWORD_LENGTH = 12` |
| `evidence.py` | The **gate model** every runbook-style operation reports through, and its JSON evidence file. One named check, a verdict (`OK` / `WARN` / `FAIL`), a sentence an operator can act on, and two independent flags: `blocking` (a failure stops the run) and `override` (a blocking failure an operator may accept deliberately). Gates are echoed as they run — a 30-minute restart that speaks only at the end is indistinguishable from a hung one — and written to `runtime/evidence/<operation>/<run_id>.json`, one file per run, never overwriting an older one. | `GateReport` (`add`, `note`, `say`, `blockers`, `passed`, `status`, `to_dict`, `write`), `Gate`, `new_run_id`; `OK`, `WARN`, `FAIL`, `SKIP`, `DEFAULT_EVIDENCE_ROOT` |
| `confirm.py` | **The one place dbabrain asks a human before doing something it cannot undo.** Every dangerous operation — restart, service stop, cumulative update, and whatever is added next — calls `require_confirmation`, so the control behaves identically everywhere. Two locks that answer different questions: `"confirm": true` is *intent* (this payload means to change a machine), typing `yes` at the prompt is *presence* (a human is reading **this** target now). The prompt names the target and the consequence — "are you sure?" with no content trains people to answer without reading. With no terminal the run is refused unless the request declares `"assume_yes": true`. A refusal that names what `confirm` takes says `CONFIRM_FORMS` - `"confirm": "yes"` (the answer, which the MCP schema offers) or `true` with yes typed - the reference's `true | "yes"`. See [the section below](#asking-before-something-irreversible-confirm). | `require_confirmation`, `banner`, `is_interactive`, `open_terminal`, `read_answer`; `CONFIRM_WORD = "yes"`, `CONFIRM_FORMS`, `ANSWER_DEADLINE_SECONDS = 120` |
| `instance_principals.py` | The same three commands for **PostgreSQL, Oracle and MySQL**: their physical backups carry their logins, but a logical copy (`copy-schema`, a dump, a lab built from nothing) does not. Each login travels with its password hash - PostgreSQL's verifier from `pg_authid` (superuser), MySQL's from `SHOW CREATE USER` printed as hex; Oracle's only for a login that reads `SYS.USER$`, so a user exported by `system` is created `NO AUTHENTICATION` and the report says a DBA sets its password. Artifacts in replay order, each with its phase: PostgreSQL `roles`, `memberships`, then `role_settings`; Oracle `roles`, `users`, `role_grants`, `system_grants`, then `object_grants`, `user_quotas`; MySQL `users`, then `grants` (a table grant needs its table) and `default_roles`. A login already on the target is left as it is; which logins were the target's own is recorded at the first replay onto it (`replay_state.json` in the bundle) because the post-database phase is a later call. An Oracle user whose tablespace the target lacks lands on its default, a quota on one is left out, both said. Verify names each login of the bundle the target lacks and, on MySQL, every routine, view, trigger and event whose definer is no account (error 1449 when it runs). | `export_principals`, `replay_principals`, `verify_principals`, `fit_to_tablespaces` |
| `sqlserver_instance.py` | **Single source of truth** for *what a SQL Server backup leaves behind*. Oracle and PostgreSQL are backed up physically — RMAN `DUPLICATE` rebuilds from the datafiles and users live inside the database; `pg_basebackup` copies the cluster and roles live in `pg_authid` — so a restore answers as the source did. SQL Server is backed up per user database (`WHERE database_id > 4`), so `master`/`msdb`/`model` and everything in them are absent after a restore: logins, server roles and permissions, credentials, linked servers, endpoints, `sp_configure`, Database Mail and the whole of SQL Agent. This exports them as deterministic, guarded SQL and replays them onto a newly installed instance, including a newer major version. **Input is a JSON object.** See [the section below](#sql-server-instance-metadata-sqlserver_instance). | `export_instance`, `replay_instance`, `verify_instance`; `load_policy` (the `policy` the request states - the app fills it from `sqlserver_instance_policy.json`; a request without one is refused), `read_bundle`, `resolve_secrets`, `major_version`; `SqlServerInstanceError`. The bundle's *shape* — `PRE_DATABASE`, `POST_DATABASE`, `SERVER_DIR`, `MANIFEST_NAME`, `artifacts_in_order` — is `lib.instance_bundle`: `backup_restore` reads all five while validating config, before there is anything to connect to |
| `host_ops.py` | **Single source of truth** for *operating on a host* — read its state, control its services, restart it and prove it came back — on **Windows and Linux alike**. `remote_exec` reaches a machine; this is what maintenance actually asks for on top. `cmd_access` resolution is `lib.cmd_access` — pure functions over a config block that `metrics` reads while loading its target list; the names are re-exported here because operating on a host is where callers look for them. A host reached over WMI (`over_wmi`, Windows Server 2003) has no PowerShell: its facts are WQL queries plus one `cmd` script (`net session` for admin rights, `reg query` for a pending reboot), printed as the PowerShell 2.0 script's records and read by the same parser; services go through `net start` / `net stop /y`, every privileged command through `cmd`. **Input is a JSON object**; output is a `GateReport` dict. See [the section below](#operating-on-a-host-host_ops). | `over_wmi`, `host_facts`, `service_control`, `restart_host` (the JSON entry points); `resolve_host`, `open_host_session`, `read_facts`, `service_states`, `wait_for_services`, `wait_for_port`, `is_service_up`, `check_maintenance_window`, `maintenance_policy` (built-in defaults < the `policy` the request states < `wait`), `parse_json_output`; re-exported from `lib.cmd_access`: `resolve_cmd_access`, `resolve_cmd_credential`, `resolve_platform`, `SUPPORTED_CMD_ACCESS_METHODS`, `SUPPORTED_PLATFORMS`; `HostTarget`, `HostOpsError`; `DEFAULT_POLICY` |
| `db_catalog.py` | **Single source of truth** for *what is in a server*: its databases and their state, and the schemas inside one database. Each engine answers in **its own vocabulary** rather than a flattened common one: SQL Server's `state_desc` and recovery model, PostgreSQL's owner/encoding/`datallowconn`, Oracle's **containers** (a CDB reports root + seed + every PDB with its `open_mode`; `kind` says which is which). Oracle has two shapes and the caller must not care: `v$containers` is 12c+, so a non-CDB falls back to `v$database` — and that query is itself tried richest-first, because `database_role` is 9i+ and an 8.1.7 host answers ORA-00904 for it. Oracle's upper-cased column names are folded so `row["name"]` reads the same on every engine. System objects are hidden unless asked for. **Input is a JSON object**; resolution and connection are `sql_run`'s, not this module's. **`databases(cursor, engine)`** is the same listing for a module of `common` that already holds a connection (rules R11): the instance export, the patch gate, the restore check and the PostgreSQL metric fan-out filter its rows (`is_system`, `state`, `has_access` - SQL Server's `HAS_DBACCESS` - `allow_connections`). SQL Server, PostgreSQL, MySQL; not Oracle, whose containers need `list_databases`' fallbacks. | `list_databases`, `list_schemas`, `databases`; `DbCatalogError` |
| `table_load.py` | **Single source of truth** for *building a table from an uploaded file and loading it*, on any engine — an `.xlsx` **or** a delimited text file, decided by the file's first bytes and never by its name (a workbook is a zip; a renamed attachment is routine), then read through `xlsx_import` or `delimited_import` so nothing below this point knows which arrived. The file key is `file_base64` / `file_path`; `xlsx_base64` / `xlsx_path` still mean the same thing, because that is what the shipped Telegram command config and every saved shell payload say. Owns exactly three things `sql_run` does not: quoting an identifier per engine, binding values per driver, and the create-then-load transaction. **Every column is text** (`NVARCHAR(4000)` / `varchar(n)` / `VARCHAR2(n CHAR)` / `TEXT`) — a type guessed from the first twenty rows is wrong on row two thousand in a way nobody notices until a join returns nothing. Two hazards it exists to contain: a **column name comes out of a file somebody was emailed** and cannot be a bind parameter, so quoting with a doubled closing quote is the whole defence; and the **placeholder depends on the process, not the engine** — pg8000 reads `paramstyle` from a module global that `db/backend.py` sets to `qmark`, so PostgreSQL wants `?` in the daemon and `%s` in a bare CLI run (asked of `db_connect.parameter_style`, never assumed). An existing table is **never** overwritten unless `if_exists` says so, and an over-long value is refused naming its row and column rather than clipped. | `create_table_from_xlsx`, `read_source`, `quote_identifier`, `placeholder_style`, `build_placeholders`, `two_placeholders`, `build_create_table`; `TableLoadError`; `BATCH_SIZE`, `IF_EXISTS_CHOICES`, `DEFAULT_TEXT_LENGTH` |
| `schema_copy.py` | **Single source of truth** for *reproducing one SQL Server schema on another instance*. `table_load.py` covers a file into one table; this covers "make schema `X` on instance B look like schema `X` on instance A". Nine phases in dependency order — partition function/scheme, change tracking on the database, tables, change tracking per table, indexes, checks, data, modules, foreign keys — with **FKs after data**, so load order cannot violate them. Every phase is **idempotent** (`IF OBJECT_ID(...) IS NULL`, `IF NOT EXISTS`, `CREATE OR ALTER`), because a run that dies in phase 4 has to resume by being run again rather than by being repaired. `plan` prints counts and statements and writes nothing; `apply` takes an `sp_getapplock` around the whole operation, because the "already has rows" guard is read-then-write and two appliers really did run against one target. Data moves **through the client** in batched `executemany` with `IDENTITY_INSERT` per table — `INSERT ... SELECT FROM [OtherDb]...` only works when both databases share an instance. **Input is a JSON object**, like `run-sql` and `rotate-password`. See [the section below](#copying-a-schema-between-instances-schema_copy). | `copy_schema`, `build_plan`, `apply_plan`, `plan_steps`, `verify_copy`, `copy_table_data`, `select_tables`, `select_modules`, `assert_destination`, `application_lock`, `format_plan`; `SchemaCopyError`; `SchemaCopyRequest`, `Endpoint`, `Step`; `PHASES`, `DEFAULT_BATCH_SIZE = 2000`, `DEFAULT_TIMEOUT_SECONDS = 900`, `DEFAULT_LOCK_TIMEOUT_SECONDS = 300`, `DEFAULT_MODULE_PASSES = 4` |
| `schema_catalog.py` | **Single source of truth** for *what SQL Server's catalogue views say a schema contains* — the read half of `schema_copy`, kept apart because reading a catalogue and writing DDL fail differently and are worth testing separately. Also owns the answer to the question the feature request called worth as much as the copying: **`unsupported_features` lists what a copy will silently drop**. Scripting from `sys.tables` alone loses partitioning (a UAT hop shipped 0 of 32 partitioned indexes), change tracking (a `CREATE PROCEDURE` failed with Msg 22105 mid-deploy), filegroups, compression, temporal tables, extended properties and permissions. Reporting them is not the same as carrying them, and saying which is which is the point. | `unsupported_features`, and the per-object readers `schema_copy` plans from |
| `backup_copy.py` | A restore's **staging** on its target, which **moves no byte and deletes nothing**: which parts of a backup directory the restore needs (`chain_include` - Oracle by asking RMAN only; a PostgreSQL or SQL Server chain is refused: the restore reads it by LSN from the catalog and states it as `include`), the staging made ready and what still has to travel (`prepare_staging`; `prepare_target` for an `incoming` list), the same selection read from the source alone (`plan_backup_dir`), the room the files to copy must find first (`check_room`, the entry's `space_check`), and the files' times and the engine's read access afterwards (`finish_staging`, `open_for_the_engine`). The bytes travel by `copy-files`. SSH clients arrive open, from values the caller resolved; the CLI face is `cli_backup_copy` (`prepare-staging`, `finish-staging`; `backup-chain`, `copy-backup-dir` and `prune-staged-backups` are refused). | `prepare_staging`, `prepare_target`, `finish_staging`, `chain_include`, `plan_backup_dir`, `check_room`, `open_for_the_engine`; `TransferResult`, `CopySpaceError`, `StagingDirError` |
| `file_transfer.py` | **Single source of truth** for *moving one named file* between this host and a remote one, and for *packing a set into one archive* so it can be moved as one - "put **this** file **there**". Every transfer is size-verified and a short copy deletes what it wrote; overwriting must be asked for and lands atomically; a same-size destination is skipped; mtime is preserved (the restore log-chain filter reads it). `pack_files` builds the archive **on the host that already holds the files** and returns its `sha256` — size catches a truncated copy, not a corrupted one. **Not** for staging a backup set: that is `copy-files`, each file held to its stated bytes and sha256. **Input is a JSON object.** | `fetch_file`, `send_file`, `pack_files`; `FileTransferError`; `STATUS_COPIED` / `STATUS_REPLACED` / `STATUS_SKIPPED_EXISTS`, `PARTIAL_SUFFIX` |
| `sqlserver_patch.py` | The SQL-Server-specific half of a cumulative update: the "is this instance safe to patch" gate set, the unattended `setup.exe /Action=Patch` contract with its exit-code rules (**3010 = applied, restart required — never re-run**), and the build verification that reads `SERVERPROPERTY` first and registry **`PatchLevel`** (not `Version`) as corroboration. Everything platform-generic underneath is `host_ops`. See [the section below](#patching-a-sql-server-instance-sqlserver_patch). | `precheck`, `apply_cu`, `verify_build` (the JSON entry points); `patch_arguments`, `patch_exit_verdict`, `sqlserver_service_names`, `sqlserver_registry_key`, `setup_log_root`, `version_tuple`; `SqlServerPatchError`; `EXIT_SUCCESS_RESTART_REQUIRED = 3010` |
| `oracle_bridge.py` | **Single source of truth** for *reaching a legacy Oracle (8i / 8.1.7)*, which no driver dbabrain can install speaks to — `oracledb` thin needs 12.1+, an 11.2 client refuses 8.1.7. The one combination that works (Oracle Client 10.2 + `cx_Oracle` 5.1.2 + Python 2.7 32-bit) lives apart as a self-contained tool — installed beside the project rather than shipped inside the package — that takes one JSON request on stdin; this module is everything that decides *what the tool is asked to do*. Two transports, per target via `sql_access.method`: **`subprocess`** runs the tool here (nothing to keep running, request never leaves the host — the request goes on **stdin**, never in argv, because an argument is readable in the process table) and **`api`** POSTs to the HTTP bridge that runs it on another host, sending `connect + mode + minute + nonce` as a short-lived (~90s) HMAC-signed token instead of the password. **The connect string is assembled per run** from the login stated with the request, which an app fills from `users.json` and the encrypted store — never stored (`connect_ref` still overrides). `schema_prelude` issues `ALTER SESSION SET CURRENT_SCHEMA` so an application's unqualified script runs under a DBA login instead of ORA-00942. | `run_query`, `run_bridge_query`, `normalize_sql_access`, `is_legacy`, `build_connect_string`, `resolve_connect`, `resolve_secret`, `connect_mode`, `schema_prelude`, `prepare_sql`, `subprocess_argv`, `encrypt_token`; `LegacyOracleError`; `SUPPORTED_SQL_ACCESS_METHODS`, `DEFAULT_TTL_SECONDS = 90`, `DEFAULT_TOOL_DIR` |

The table holds the modules other code builds on. A command's own module - `<name>.py` behind its
`cli_<name>.py` face - is described in its command's section: the registrars (`instance_admin`,
`remote_credential_admin`, `sql_task_admin`, `app_command_admin`, `config_admin`), the restore steps
(`restorestep/`, `verifyrestore`, `restoremetadata`, `restorekey`), the file commands (`filecopy`,
`filetransfer`, `filechecksum`, `listfiles`, `readfile`, `deleteverified`, `repoencrypt`), the
emergency operations (`sqlserver_emergency`, `job_control`), `docker_db/`, `field_migration`
(`standardize-field-names`) and `secret_literals` (`check-secret-literals`).

Modules that sat here once and moved are documented with their package. To `dbabrain/lib/`
([`14_lib.md`](./14_lib.md)): `shell`, `secret_text`, `data_sources` (a package - the config
metric-target loaders are its `metric_targets`), `time_window`, `listing`, `policy_engine`,
`event_policy`, `target_flags`, `json_io`, `telegram_severity`, `backup_policy`,
`capacity_forecast`, `interval_rates`, `health_model`, `state_transition`, `report_archive`,
`inventory_render`, `xlsx_import`, `delimited_import`, `result_format`. To `dbabrain/db/`
([`01_runtime_store.md`](./01_runtime_store.md)): the stores and the row shapes they persist -
`metric_store`, `sla_store`, `backup_restore_history`, `telegram_queue`, `ops_status`, `job_runs`,
`metric_results`, `metric_definitions`, `sla_results`. `common` imports no `db` module (R04).

---

## Reaching a VM (`remote_exec`)

Reaching a machine dbabrain does not run on is three questions — *how do I authenticate*, *how do I
open the session*, *how do I run a command and read back rc/stdout/stderr*. `remote_exec` answers
them once.

**It is the only executor** (rules R44). `hostcmd`, `sqlcmd_run`, `backup_copy` / `cli_backup_copy`
and `ssh_relay` build what to run and hand it here;
`tests/common/test_one_executor_runs_everything_on_a_host.py` holds the SSH primitives to this file and
`ssh.py`.

### The JSON input

The access object is the `cmd_access` block already stored in `db_instances.json`, so a
caller passes its config straight through. Everything except `method` (and `host`, for a
remote method) has a default:

```jsonc
{
  "method": "ssh",            // ssh | winrm | wmi | local
  "host": "192.0.2.5",
  "port": 22,                 // default: ssh 22, winrm 5985 (5986 when ssl), wmi 135
  "username": "ubuntu",       // may instead come from the credential object
  "platform": "linux",        // decides the default shell
  "shell": "bash",            // bash | powershell | cmd
  "auth_type": "key",         // ssh: key | password
  "key_file": "/keys/worker.key",  // an absolute path; a bare name is refused (R09)
  "password_ref": "vm_pw",    // or password_env (its old spelling), or password (literal)
  "timeout_seconds": 30,      // opening the session
  "command_timeout_seconds": null,  // running a command; null = unbounded
  "output_after_exit_seconds": 5,   // ssh: output still read after the exit status (0 - 600)
  "ssl": false                // winrm
}
```

**An SSH command is over at its exit status**, in `run()` and in the streaming run alike - one
loop, `SshSession._collect`. It does not wait for stdout and stderr to end: their end comes only
when every process holding the channel lets go, and an Oracle instance that RMAN restarted inside the session keeps a
descriptor on its stdout for as long as it runs. After the status, what sshd still sends is read for `output_after_exit_seconds` (sshd may send
the status before the last of the output) and no longer than the channel's EOF, which an ordinary command
sends at once - so it costs nothing there. The channel is closed either way. The command's deadline
(`timeout_seconds=` or `command_timeout_seconds`) is its whole run, not a gap between two reads.

**`timeout_seconds` and `command_timeout_seconds` are different questions and never share a
number.** Opening a session to a reachable host takes seconds; the command it then runs may
legitimately take an hour (`docker compose up` pulling a 1.5 GB image, an RMAN duplicate, a
restore). So a command is **unbounded by default**, like a plain `ssh host cmd`. A caller
that wants a bound passes `timeout_seconds=` to `run()`/`run_script()` — metrics does, per
metric — or sets `command_timeout_seconds` on the access object for the whole session.

**Over WinRM too.** The
connect timeout bounds one HTTP round trip (pypsrp's `connection_timeout`, never longer than the
command's own deadline), and the command runs until it ends or until the deadline its caller set.

A second JSON object — a `remote_credentials` entry — can carry `username` and the
password fields; the access object wins on any key both define.

### Using it

```python
from dbabrain.common import remote_exec

# one command, connection opened and closed for you
result = remote_exec.run_command(access, "systemctl is-active docker", secrets=secrets)
result.exit_code, result.stdout, result.stderr, result.duration_seconds

# several commands over one connection
with remote_exec.open_session(access, credential=credential, secrets=secrets) as session:
    session.run(["docker", "compose", "up", "-d"], cwd="/opt/db_ops/containers").check()
    session.run_sudo("systemctl restart docker", sudo_password=pw)
    session.write_text("/opt/db_ops/containers/pg_01/.env", env_text)   # SFTP, ssh only

# ship a whole script (text or a local file) and run it there
remote_exec.run_script(access, Path("dbabrain/metrics/collectors/os/windows/005_os_service_status.ps1"), env={"OS_SERVICE_NAMES": "W32Time"})

# a long command's output, line by line as it arrives (local, ssh; winrm when it ends)
with remote_exec.open_session(access) as session:
    session.run(restore_command, timeout_seconds=7200, on_output=print)

# a stream the caller pipes itself - a tar read on one host, written into another
src_in, src_out, src_err = source_session.open_stream("tar -cf - -C /backup .")
```

Rules worth knowing:

- **`result.check()`** turns a non-zero exit into a `RemoteExecError` carrying the output;
  without it a non-zero exit is data, not an exception.
- **Errors are typed.** `RemoteAuthError` (credential rejected) vs `RemoteConnectError`
  (host unreachable) vs `RemoteTimeoutError` — different fixes, so no caller has to
  pattern-match a message.
- **`RemoteAccess.to_dict()` redacts the password**, so an access object is always safe to
  put in a log line or an event payload.
- **Env vars travel with the script; their values on its stdin** (2.0.0). SSH does not forward
  the environment and WinRM starts a fresh session. For bash - a script, or one command over SSH -
  the text holds the names and a reader (`ENV_READER`: `read`, `export`, `printf`, `base64 -d` on a
  pipe), and the values go first on the run's stdin, base64, ending at an empty line
  (`env_on_stdin`); a caller's own `stdin` follows them. Written into the text, a value - a
  backup's database password - sat in the script file on the host's disk, or on the remote
  shell's argv for a single command. PowerShell and cmd keep the prelude (`shell_prelude`), each value
  quoted for its shell - one with a `"`, a `%` or a line break is refused by name for cmd, whose command line cannot carry it:
  a `-File` script's stdin is not dependable over Windows OpenSSH, and WinRM has none.
- **`run_script(..., stdin=...)`** hands the script something to read on stdin - how a secret
  reaches a script without being written into it. Over SSH and locally; WinRM refuses one rather
  than drop it. `run-cmd` takes it as `"stdin"` (not with `sudo`, whose stdin is the password).
- **`local` is a method**, not a special case — an app that may or may not be remoting
  writes one code path.
- **A script is a file, never the shell's stdin** (0.25.0). `run_script` places it in the login's
  home - created exclusively, `0600` before a byte is written, since a PowerShell prelude can still
  hold a value - runs it with stdin closed (`bash <file> < /dev/null`, a `trap` removing it; open
  only when the run has env values or a `stdin` to read, which then end;
  `powershell -File` with a UTF-8 BOM), and removes it again. Fed to `bash -s`, any command in it
  that reads stdin - `docker compose exec` does by default - swallows the rest of the script, and
  the run ends with exit 0 and its tail never run. `-EncodedCommand` runs out of command
  line past ~8 KB. A `cmd` script is one joined line.
- **A command cut off at its deadline raises `RemoteCommandTimeoutError`**, a `RemoteTimeoutError`
  that carries what it printed. A connect that timed out is the plain one: never started, safe to
  retry - a RESTORE LOG cut off is neither.
- **WinRM with no username and no password runs as this process's own identity** (no
  `-Credential`; pypsrp's implicit login) - how a node reaches a Windows host it holds no password
  for.

### Who uses which face

Only `common` calls it; an app never imports it (rules R03).

| Caller | Face used |
| --- | --- |
| `common.metric_batch` (a `script` item of `metric-batch`) | `run_script` — the metric contract (JSON stdout → rows) stays in the metrics app |
| `common.docker_db.remote_host.RemoteUbuntuHost` | `SshSession` for run + SFTP, opened from a resolved login (an absolute key path - `remote_exec` looks no name up); the class adds the `CompletedProcess` shape the provisioner expects |
| `common.hostcmd` (`run`, `run_script`, `open_session`) | `run` / `run_script` on a session from the host block (`access_for`); `hostcmd` keeps naming the host and stepping into its runtime (`wrap`) |
| `common.sqlcmd_run` (`run-sqlcmd`) | `run(on_output=...)` for `local` / `ssh`; `run_script` over WinRM |
| `common.backup_copy` / `cli_backup_copy`, `common.ssh_relay` | `sftp()` for walking a tree, `run` for one-line commands; `open_stream` for the relay's `cat` pipes between two sessions |
| `common.filecopy` (`copy-files`), `common.filecopy_source`, `common.repoencrypt` | the session's connection handed to `channel_on` (a `cat` on a channel with a large window, its stall limit set before the command starts; `None` on a connection with no transport, and the caller uses `stream_on`), `stream_on` (the `stat` before a `cat`), `sftp_on` (a reader's own SFTP client) and `raise_rekey_limits` |
| `common.host_ops`, `common.secret_check`, `common.sql_on_host` | `open_session` from the request's access block |
| an app (`backup_restore`, `control`) | none - it holds a `lib.remote_host.RemoteHost`, whose every call is `common.cli run-cmd` / `push-file` / `pull-file` |

---

## Asking before something irreversible (`confirm`)

Restarting a host, stopping a database service and applying a cumulative update are different
operations with the same failure mode: **the right command aimed at the wrong machine**. They
therefore share one control — `confirm.require_confirmation` — rather than one each. A safety
control that is spelled differently per command is one an operator cannot rely on.

### Two locks, and they are not the same lock

| Lock | What it proves | Who provides it |
| --- | --- | --- |
| `"confirm": true` in the request | **Intent** — whoever composed this payload meant to change a machine | the caller |
| Typing `yes` at the prompt | **Presence** — a human is reading *this* target, right now | the operator |

A payload is a file, a shell history entry, a Telegram action: it can be replayed, copied, or
written for another host. A person cannot. That is why intent alone is not enough at a terminal.

```
========================================================================
  DANGEROUS OPERATION — this changes a live system
========================================================================
  Operation : host-restart
  Target    : ACME-192-0-2-250 (windows, ssh) — 192.0.2.250
  Effect    : APPDB-DB will be REBOOTED now
              every session, service and running job on it is interrupted
              services that must come back: MSSQL$APPDB, SQLAgent$APPDB
              it has been up 281.2 days
  Reason    : clear PendingFileRenameOperations before CU26
========================================================================
  Type "yes" to proceed (anything else aborts):
```

The prompt names the target and the consequence on purpose. A bare "are you sure?" carries no
information, so people learn to answer it without reading — which is the behaviour a
confirmation exists to prevent. `apply-cu` adds the one fact that decides whether the night is
recoverable: *a cumulative update cannot be uninstalled; rollback means restoring a snapshot.*

### The rules

- **The whole word `yes`.** Not `y` — that is what a hand types while reading something else.
  Case is ignored, surrounding whitespace is stripped, everything else aborts.
- **Ctrl-C, EOF or a closed stdin mean no.** There is no input that means "carry on".
- **So does silence.** The prompt waits `ANSWER_DEADLINE_SECONDS` (120) and then refuses, saying
  that nothing was reading it. Generous because a person is meant to read the banner; finite
  because **on Windows nothing here distinguishes a human from a scheduler**: a fully detached
  process with a null stdin reports `sys.stdin.isatty()` true *and* opens `CON`, and without a
  deadline a backgrounded run waits for ever on an answer nobody can give.
- **`dry_run` is never asked to confirm.** Rehearsing is not performing.
- **Automation must declare itself.** With no terminal to ask on, the operation is **refused**
  unless the request carries `"assume_yes": true`. A scheduled job that forgot to say "no human
  will be asked here" fails loudly instead of quietly rebooting production at 03:00.
- **An answer may arrive in the request.** `"confirm": "yes"` is a person's answer carried by the
  caller - the bot asks its prompts and puts the replies there, and an MCP tool takes only this form -
  and it passes with no terminal. `"confirm": true` stays intent only: a terminal run still asks.
- **Some operations cost two answers.** The ladder says how many (`emergency_operations.json`, sent as
  the request's `rules`, which may make an operation harder to confirm and never easier). The second
  answer is the target's own id, typed exactly or carried as `confirm_target` - a payload written for
  one host fails against another. An operation the ladder does not list costs two.
- **A piped request is not the unattended case.** `... host-restart - < request.json` leaves
  stdin exhausted, so the question is asked on the controlling terminal (`/dev/tty`, or `CON` on
  Windows) — which the pipe did not take away. `/dev/tty` failing *is* proof there is nobody
  there; `CON` opening is **not** proof that there is, which is what the deadline above is for.
- **The authorization is recorded**, on the gate and in `facts.authorization`: a typed
  confirmation and an unattended one are different facts and must not read the same afterwards.

New dangerous operation? Call `require_confirmation` — do not write a second prompt.

### The emergency operations on other engines

`kill-spid` kills on every engine `db-activity` reads, under the same look-first banner and gate:
`session_id` is SQL Server's spid, PostgreSQL's pid, Oracle's SID or MySQL's connection id (`spid`,
its former name, is still answered; both naming two sessions is refused). PostgreSQL runs
`pg_terminate_backend` and a `false` answer is a failed kill; Oracle runs `ALTER SYSTEM KILL
SESSION 'sid,serial#' IMMEDIATE` with the serial# the look read - a SID is reused, the pair is not -
and ORA-00031 (marked, gone when its call returns) is a kill; MySQL runs `KILL CONNECTION`. The look
never finds the session asking, and the engine's own sessions are refused (PostgreSQL anything but a
`client backend`, Oracle a `BACKGROUND` session, MySQL `system user` / `event_scheduler`). SQL
Server's "50 and under is the system's" is its own: a MySQL connection id may be 9.
`start-job` and `shrink-log` whose connection drops once the statement was sent read the server again on a new one, and answer what it
shows: the job started, the log's size now - or that it is not known.

`shrink-log` reads the engine from the request before connecting and refuses any but SQL Server in a
sentence, saying why there is no counterpart: WAL, redo, binary logs. `start-job` serves SQL Server
(its Agent) and Oracle (its scheduler, below) and refuses the others the same way.

Jobs (`common/job_control.py`): `list-jobs` reads MySQL events too (`schema.event`, the
schedule as the category, the definer as the owner) and `disable-job` disables one with
`ALTER DEFINER = <its definer> EVENT ... DISABLE` - a bare `ALTER EVENT` makes the login running it
the definer, and a login without
`SET_ANY_DEFINER` is told so. Oracle's scheduler calls name the owner (`'"APP"."JOB"'`): a bare
name is resolved in the login's own schema, so a DBA login got ORA-27476 for every other schema's
job. `start-job` on Oracle is `job_control.start_job`: a job running now is refused (ORA-27478
otherwise), a scheduler job goes through `RUN_JOB(..., use_current_session => FALSE)` - handed over,
not waited for - and a `DBMS_JOB` entry through `NEXT_DATE(n, SYSDATE)`, which the
queue runs within seconds (`DBMS_JOB.RUN` would hold the call for the whole run); a disabled
scheduler job runs once and stays disabled, a broken `DBMS_JOB` entry is refused. On 19c and later a
`DBMS_JOB` entry is also a scheduler job (`DBMS_JOB$_n`), so `list-jobs` shows it twice.

### `authorize` — the gate for work this CLI does not perform

Every other gate belongs to the operation it guards: `kill-spid` confirms and then kills. A forced
SQL task run is the first case where the *operation* lives in an app — `sql_tasks` runs it — and
only the authorization belongs here. An app may not import `common` (ORD 13), and the alternative
to a command of its own is a second prompt written app-side, which is the thing this module exists
to prevent.

```bash
python -m dbabrain.common.cli authorize "@data/request.json"
```

```json
{"operation": "run-sql-task", "target_id": "24",
 "target_label": "sql_id 24 payroll engine",
 "effects": ["runs on 1 target: ACME-192-0-2-115", "the active flag is skipped"],
 "confirm": "yes", "reason": "asked over telegram",
 "authorized_by": {"channel": "telegram"}}
```

`operation` is the row in `emergency_operations.json` that prices it — an operation the file does
not list costs **two** answers, not none. `effects` is what the caller knows and this layer does
not: which targets, which task, whether it is inactive. Exit 0 means authorized, and the gate
report is the JSON on stdout; the caller then performs the work itself.

One detail the caller does not see: the prompt is written to the controlling terminal rather than
to stderr, because `dbabrain.transport.common_cli` captures both streams. A question written into a
captured pipe is invisible until after the answer was due, which is indistinguishable from a hang.

### `ask` — one question, for a caller that cannot ask it (0.24.0)

The deploy's config-drift gate asks *adopt / keep / abort* - not a yes that authorizes an
operation, so not `authorize`, but the same terminal, the same two-minute deadline and the same
rule that silence is no answer.

```json
{"prompt": "  adopt / keep / abort ? ", "choices": ["adopt", "keep", "abort"], "tries": 3}
```

`data` is `{"interactive", "answer", "source"}`. No terminal is `interactive: false` and an empty
`answer` - the caller decides what nobody-to-ask means (the drift gate aborts). An answer not in
`choices` is asked again up to `tries`; an empty or late one ends the asking with `""`, never with a
choice made for the person. `answer` in the request is a reply the caller already collected, held
to `choices` exactly like a typed one - which is also how the command runs unattended.
`deadline_seconds` states another wait than the two minutes.

---

## Operating on a host (`host_ops`)

`remote_exec` answers *how do I reach a machine and run a command*. `host_ops` answers the
next question — *what state is this host in, are its services up, and can I restart it and
know it came back* — and answers it the same way for **Windows and Ubuntu/Linux**.

### The three capabilities

| Entry point | CLI | What it does | Platforms |
| --- | --- | --- | --- |
| `host_facts(request)` | `host-facts` | Read-only. Uptime, disks, services, pending reboot, identity (`whoami`, the login the facts were read as) — **one fact shape on both platforms**. The last boot of a Linux host is told by its journal (2.11), by the last line of the boot's first ten minutes: a clock is set as a host starts. `uptime -s`, which moves whenever the clock is set, answers only where no journal can be read | Windows + Linux |
| `service_control(request)` | `host-service` | `status` (read-only) / `start` / `stop` / `restart`, then wait for the end state | Windows services + systemd units |
| `restart_host(request)` | `host-restart` | Restart and prove it came back: state before → wait down → wait up → wait services → state after | Windows + Linux |
| `host_updates.host_updates(request)` | `host-updates` | The OS updates a host waits for: `list` (read-only) or `install`, then what is left and whether a reboot is needed (`restart: true` hands it to `host-restart`) | Windows (WinRM / SSH, PowerShell 3+) + Linux (apt, dnf, yum) |

### Two behaviours that are not the caller's business

- **Waiting for the transport to answer is not waiting for the host to be ready.** `sshd` is
  back long before SQL Server is, and services sampled once when the port opens read as down.
  `wait_for_services` polls to a budget and, on timeout, says how long it actually waited.
- **Without a down-wait, "it's back" is indistinguishable from "it never left."** A host that
  has not begun shutting down answers exactly like one that already returned, so `restart_host`
  waits for the port to close first (a miss is a warning, not a blocker — a very fast restart
  looks the same from here).

### Safety contract

One contract for every operation that changes a host, so there is nothing per-command to learn:

- **`confirm: true` *and* a typed `yes`** — see
  [the confirmation control](#asking-before-something-irreversible-confirm) above. An
  unauthorized change is refused with a gate, not silently downgraded to a dry run.
- **`dry_run: true`** resolves the target, runs every check, and prints what it *would* do —
  and is never asked to confirm, because rehearsing is not performing.
- **`window`** gates the operation on its approved maintenance window — either
  `{"start": "...", "end": "..."}` (the change-request form) or any `time_window` block, which
  is evaluated by `time_window` and nothing else. `ignore_window: true` still records the
  breach: the evidence shows both that the operation ran outside its window and that someone
  chose to.
- **`overrides`** accept a *named* blocking gate (`allow-stale-backup`, `allow-pending-reboot`,
  `allow-ha`, `ignore-window`). Overriding changes the verdict, never the record.
- **Timing budgets are config**, in [`data/maintenance_policy.json`](../data/maintenance_policy.example.json):
  built-in defaults < file `defaults` < `servers.<server_id>` < the request's `wait` block. The app
  reads the file and sends it as the request's `policy`; `common` reads none.
- **Every run leaves its gate report as a file** under `runtime/evidence/`, named in the answer's
  `evidence_file`; `"evidence": false` writes none, a path writes it there.

### Using it

```bash
# what state is this host in (read-only)
python -m dbabrain.common.cli host-facts "@facts.json"
# {"target": "ACME-192-0-2-250", "services": ["MSSQL$APPDB"],
#  "access": {"method": "winrm", "host": "192.0.2.250", "port": 5985, "platform": "windows",
#             "username": "svc_dbops", "auth_type": "password", "password": "..."}}

# restart it and wait for its services — Windows or Ubuntu, same request
python -m dbabrain.common.cli host-restart "@restart.json"
# {"target": "ACME-192-0-2-250", "services": ["MSSQL$APPDB", "SQLAgent$APPDB"], "access": {...},
#  "reason": "clear PendingFileRenameOperations before CU26", "confirm": true}
```

**`access` is the host's login**: `common.cli` reads no configuration, so the request
states it, the password included - no secret store and no environment is read, and a `password_ref`
with no `password` beside it opens nothing. So the request goes in a file or on stdin, never on a
command line. The bot and the apps fill it in from `server_id`
(`lib.data_sources.request_fill.host_access`).

Progress goes to **stderr**, the JSON gate report to **stdout**, so an operator can watch a
30-minute restart while a caller still pipes the result into `jq`. Exit 0 unless a blocking
gate failed.

### OS updates (`host-updates`)

`operation: "list"` (the default) reads the pending software updates - each with its KB, size
and whether it asks for a reboot on Windows, each package and version on Linux. `install` is
priced like `host-restart` (level 100 on the ladder, `confirm`, `reason`, the maintenance
`window`), and `dry_run: true` lists what it would install. On `apt` the list is what the host's own package index holds;
an install refreshes that index first, so it may bring more than the list said.

On **Windows** the Windows Update Agent refuses to install from a network logon
(`E_ACCESSDENIED` over WinRM), so the install runs as SYSTEM in a one-off scheduled task,
`dbabrain_wu_install`, which writes one line a step to `C:\Windows\Temp\dbabrain_wu\<run>.log`;
the command polls it every `policy.poll_seconds` until DONE or `policy.patch_timeout_seconds`,
reports each update's result as a gate (succeeded OK, with errors WARN, failed / aborted FAIL),
removes the task and keeps the log. Past that limit it answers FAIL and names the log: the install may still be running on
the host. Drivers are left out (`Type='Software'`). A PowerShell 2.0
host and a WMI-only login are refused. On **Linux** it runs `apt-get upgrade` (or `dnf` /
`yum upgrade`) through the privileged path (sudo, password on stdin).

After an install it lists what is left - a cumulative update often brings one that waits for the
reboot - and reads the pending-reboot state. A reboot needed is WARN and named; with
`restart: true` the request is handed to `host-restart`, which asks its own question. From a
terminal: `sre run-filled host-updates {"target": "<server_id>", ...}`; over MCP:
`manage-host` `install-updates`.

---

## Patching a SQL Server instance (`sqlserver_patch`)

The Windows/SQL-Server-specific half. Everything under it — reaching the host, reading its
state, restarting, waiting for services, the gate/evidence model — is `host_ops` + `evidence`,
so a task that only needs a restart does not drag a patcher in. The full CU is a composition:

```
sqlserver-precheck -> host-restart -> sqlserver-precheck -> sqlserver-apply-cu -> host-restart -> sqlserver-verify-build
```

| Entry point | CLI | What it does |
| --- | --- | --- |
| `precheck(request)` | `sqlserver-precheck` | Read-only. Host gates (admin rights, disk, pending reboot, no setup running), installer gates (present, Authenticode, SHA-256, ProductVersion), SQL gates (standalone, sysadmin, databases ONLINE, recent full backup, running jobs, sessions), maintenance window |
| `apply_cu(request)` | `sqlserver-apply-cu` | Runs **every precheck gate again**, then the unattended patch, then reads setup's `Summary.txt` |
| `verify_build(request)` | `sqlserver-verify-build` | Read-only. `SERVERPROPERTY` first, registry as corroboration, services, databases |

Three rules are encoded here rather than left to the next operator:

- **`SERVERPROPERTY('ProductVersion')` is the verdict; the registry corroborates it — and the
  registry value is `PatchLevel`, not `Version`.** `Version` is the build *originally installed*
  and never moves when a CU is applied, so an RTM instance patched to CU26 keeps
  `Version = 16.0.1000.6` forever, and comparing it against the target build fails every
  successful CU.
- **Exit code `3010` is a success with one outstanding action**: the patch was applied and the
  host must be restarted. Reported as a failure it invites a second setup run on an
  already-patched instance; reported as a bare warning it invites skipping the restart.
  `patch_exit_verdict()` says both halves in one sentence.
- **The pending-reboot gate is a real blocker.** SQL Server setup evaluates
  `PendingFileRenameOperations` in its `RebootRequiredCheck` rule and refuses to patch while it
  is populated. `precheck` catches it read-only, before anything is written.

`installer` is the update's `.exe` on a drive of the host itself (`D:\cu\setup.exe`): a share is refused,
because opening one signs the host's login in to the machine it names. `installer_sha256` holds the file to
its published hash; left out, the gate is a warning. A clustered or availability-group instance fails
`sql.standalone` unless `overrides` names `allow-ha`: nodes are patched one by one, which this does not do.

`apply_cu` re-running every gate is deliberate and must not be relaxed: a precheck from an hour
ago proves nothing about a host that has since started a Windows Update, and the gates are cheap
compared to a half-applied CU.

---

## Running SQL on one database (`sql_run`)

`remote_exec` answers "reach this VM and run a command"; `sql_run` is its database twin —
"connect to this one database, run this SQL, hand me the rows": the driver fallback, the row cap
and the rollback contract, once for every caller.

### The JSON input

```jsonc
{
  "connection": {"db_type": "sqlserver", "host": "192.0.2.115", "port": 1433,
                 "username": "...", "password": "..."},   // required - the login
  "target": "ACME-192-0-2-115",   // the label the answer carries; nothing is looked up by it
  "sql_text": "SELECT TOP 10 * FROM sys.objects",   // or "sql_file": "assets/tasks/query.sql"
  "database_name": "SALESDB",          // optional; SQL Server default is master
  "max_rows": 50000,                // optional; the result is truncated past this
  "timeout_seconds": 30,            // optional; the statement's budget - and the connect's, unless:
  "connect_timeout_seconds": 10,    // optional; opening the connection only
  "read_only": false,               // optional; true = the engine refuses every write (PostgreSQL, MySQL); not beside commit / autocommit
  "commit": false,                  // optional; default false = the batch is rolled back; a COMMIT in the SQL is then refused
  "autocommit": false,              // optional; true = no transaction at all
  "params": [505, "SALESDB"],          // optional; BOUND to the placeholders in the SQL
  "prelude": "DECLARE @spid int = ?;",   // optional; prepended to EVERY batch
  "named_params": {"job_no": "AA1"},  // optional; Oracle / PostgreSQL: bound where the SQL says :job_no
  "capture": "first",               // optional; first (default) | all
  "max_result_sets": 20,            // optional; capture:all only, 0 = no cap
  "define": {"JOB_NO": "AA2503/00818"},  // optional; SQL*Plus &substitutions
  "sql_access": {"method": "api", "bridge_url": "..."},  // optional transport override
  "secrets": {"<ref>": "..."}       // optional; the refs that sql_access names (an 8i bridge)
}
```

Rules worth knowing:

- **The request states the login, complete** (`connection`, required - rules R09).
  `run-sql` opens no inventory, no `users.json` and no secret store. The app that holds the `server_id`
  finishes the request from its own `data/` - `lib.data_sources.request_fill` picks the login
  (the named `credential_name`, else the instance's
  `default_credential_name` - see [Credentials](#which-login-a-target-runs-as-credentials)) and
  puts its password in the block, so the request goes on stdin. That default is frequently a
  **DBA** account, so a read-only caller should name a least-privilege credential. The
  `credential_name`/`username` the block carries come back in the result, so a log line can
  record who connected. An 8i bridge's signing secret travels the same way, in `secrets`.
- **Values are bound, never pasted** (`params`). The list goes to
  `cursor.execute` as a sequence, so the placeholders in the SQL must be the ones that target's
  driver reads — `?` for pyodbc, `%s` for pg8000 and pymssql. An **object is refused by name**:
  named binding is `:name` on Oracle, `%(name)s` on pg8000 and unsupported on pyodbc, and a dict
  silently coerced to a list would bind by insertion order and swap the moment somebody reordered
  the JSON. A request with no `params` still reaches the driver as `execute(sql)` with one
  argument — an empty list is "do not bind", not "bind nothing", because pg8000 raises on the
  latter. `prelude` is SQL prepended to **every** batch, for the T-SQL reason that a variable does
  not survive a `GO`; build it with `lib.sql_text.build_parameter_prelude`, which validates every
  name and type before either reaches the text. Neither works through the legacy Oracle bridge,
  which binds nothing — such a request is refused rather than run with the values dropped.
- **Values by name on Oracle and PostgreSQL** (`named_params`). Their SQL names a value
  `:name` and reads no `DECLARE`, so the prelude cannot serve them. `run-sql` finds each `:name` outside a string or a comment - not a `::int`
  cast, not PL/SQL's `:=`, not `'HH24:MI'` - and writes it as a positional placeholder:
  Oracle's `:1`, `:2` one per occurrence (the same meaning in SQL and in PL/SQL, where oracledb
  counts a repeated name differently), PostgreSQL's own `$1` one per *name*, so the server types
  `:d IS NULL OR day = :d` from `day = $1`. pg8000 passes `$n` through in either of the styles
  its module global takes here (`db_connect.parameter_style`). The caller writes one shape; the
  driver-specific spelling that made named binding unportable stays inside `run-sql`
  (`lib.sql_text.bind_named_values`). Values are bound statement by statement, so a
  PostgreSQL script is still split. Refused, before connecting: a name no statement says, another
  engine, the legacy bridge, and `named_params` together with `params` / `prelude`. On pg8000's
  `qmark` style a statement with a `?` of its own (a jsonb operator) cannot also take named values,
  and says so - pg8000 has no escape for it.
- **Inside `common`, rows are read one way** (rules R11). A module that holds a connection
  of its own - the instance export and the patch gate, the backup file lister, the schema
  catalogue, the certificate import, the table loader - reads with `query_rows(cursor, sql,
  params=, db_type=)`: the first result set *with rows* as dicts, every value as the driver
  returned it (a SID stays `bytes`), every row - it refuses past `QUERY_ROWS_CEILING` (a million)
  rather than cut, since a catalogue read that large is reading the wrong thing. `query_value` is
  its first column of the first row. Both run on `execute_capture`, so a batch is split and bound
  as `run-sql` does it; `tests/common/test_rows_are_read_one_way_and_the_databases_listed_once.py` holds
  `common` to it.
- **One result set by default, all of them on request** (`capture`). The
  default keeps the first and **drains** the rest — their rows are never fetched, only their
  rowcounts counted into `affected_rows` — because an export has one sheet and fetching a set
  nobody asked for is the unbounded read `max_rows` exists to prevent. `"capture": "all"` keeps
  them, and the answer carries `"result_sets": [{columns, rows, row_count, truncated}, ...]`.
  That key is **always present**, holding the single set under the default, so a caller reads one
  shape either way; `columns`/`rows`/`row_count`/`truncated` at the top mean the first set.
  Both caps report themselves: `truncated` per set for `max_rows`,
  `result_sets_truncated` at the top for `max_result_sets`. How many sets exist to keep is the
  **driver's** answer — `nextset` is probed, so three `SELECT`s come back as three sets through
  pyodbc and as one through pg8000, which has no `nextset`.
- **A SQL Server warning is not a failure**. pyodbc can raise a warning - SQLSTATE
  class `01`, e.g. `01003` / 8153 *Null value is eliminated by an aggregate* - out of `nextset()`.
  When every SQLSTATE in what it raised is class `01`, reading stops there and the warning is put
  in `data.warnings`, with the message saying so. pyodbc closes the
  statement at that point and the driver runs the rest of the batch to its end on the server, but
  **nothing after the warning reaches the client - its result sets, and any error raised after it**.
  So with `autocommit` (every statement already committed) the run succeeds with the warning; under
  a wrapping transaction it is **rolled back**, with the reason, because all-or-nothing cannot be
  checked past that point. A warning mixed with a real error is an error.
  `lib/driver_warnings.py` is the rule; a metric reads through the same `execute_capture`, and
  keeps the rows that came before the warning.
- **Rollback is the default, not a sandbox.** With `commit: false` the whole batch is undone,
  so `SELECT ... INTO #tmp` + a final `SELECT` works and a stray write to a real table is
  reverted (SQL Server rolls back DDL too). It does **not** undo non-transactional side
  effects — `xp_cmdshell`, `sp_configure` + `RECONFIGURE`, `BACKUP`/`RESTORE`, linked-server
  writes, `sp_send_dbmail`, `KILL`. The real control is the login you connect with.
- **A batch that returns no result set is counted**: its rowcount is summed into `affected_rows`
  (reported, not rejected).
- **`GO` splits batches** (`split_sql_batches`), so a script pasted out of SSMS runs as-is.
- **A PostgreSQL script runs one statement at a time**, split on `;` outside strings,
  quoted names, comments and `$$` bodies by `lib.sql_text.split_postgresql_statements`: pg8000
  returns one result set per execute, and a whole script would merge every SELECT's rows into one set
  and lose the row counts. With `params` the script is not split: the values are numbered for the
  whole script, not for each statement.
- **A PostgreSQL statement may run past the connect timeout.** pg8000's `timeout` is
  the socket's for the connection's whole life, not a connect timeout. `db_connect` keeps the short
  deadline for the connect, then gives the socket the statement timeout plus `PG_SOCKET_GRACE_SECONDS` (60): the
  server cancels a statement at its `statement_timeout` and says so, and the socket's deadline
  is only for a server that can no longer answer.
- **An Oracle batch loses its trailing `;`, unless it is PL/SQL** (`lib.sql_text.oracle_statement`).
  The SQL parser refuses the `;` (ORA-00911); the PL/SQL parser requires the one after `END`
  (PLS-00103). A block is a `BEGIN` / `DECLARE`, or the `CREATE` of a procedure, function, package,
  trigger, type or library, after any leading comments. A SQL*Plus `/` line after a block is not
  sent. Separate Oracle statements with `GO`: an Oracle batch is one statement.
- **`rows` holds native driver values** (`datetime`, `Decimal`); `json_safe_result()` returns
  a serializable copy.
- **`database_name` beats `USE <db>;`** — pin the database in the request instead of opening the
  SQL with a `USE`, so the run is one batch and the target is visible in the request object.
- **An Oracle 8i target is not connected to at all.** When the instance (or the request) sets
  `sql_access.method` to `api`/`subprocess`, the SQL goes to the legacy tool via
  [`oracle_bridge`](#modules) and comes back in this same result shape, plus `transport`
  and `db_version` — so an export does not care which path answered it. `committed` is False
  and `affected_rows` 0 because there is no connection to commit, not because they went
  unmeasured. On this transport **`database_name` means *schema*** (Oracle connects to a service):
  it issues `ALTER SESSION SET CURRENT_SCHEMA`, which is what lets a DBA login run an
  application's unqualified script instead of hitting ORA-00942.
- **`define` expands SQL*Plus `&substitutions`.** An archived `.sql` opens with
  `DEFINE JOB_NO = '...'` and refers to `&JOB_NO`; both are *client* syntax SQL*Plus resolves
  before the server sees the statement, so any driver fails on the literal `&`. The file's own
  `DEFINE` lines are the defaults and `define` overrides them, so the stored script stays the
  shipped one. A variable nobody defined is left as-is, so the error names it rather than the
  query silently changing meaning.

### Using it

```python
from dbabrain.common import sql_run

result = sql_run.run_sql({"connection": connection, "target": "ACME-192-0-2-115",
                          "database_name": "SALESDB",
                          "sql_text": "SELECT query_id, last_execution_time FROM sys.query_store_query"})
result["columns"], result["rows"], result["row_count"], result["truncated"]
```

```bash
python -m dbabrain.common.cli run-sql "@request.json"     # or - to read the object from stdin
# request.json: {"connection": {...}, "target": "ACME-192-0-2-115", "sql_text": "SELECT 1 AS x"}
```

The CLI prints the response envelope with the result under `data` and exits 0; a failure prints
the same envelope with `success: false` and `error` and exits 1, so a shell caller reads both
outcomes from the same JSON. `format` in the request asks for a rendering instead of the envelope -
`txt`, `csv`, `xml`, `raw`, or `xlsx` (the workbook written to `output_path`).

**Reproducing a metric: pass `"autocommit": true`.** By default the batch runs in a transaction
and is always rolled back. Metric SQL catches per-database errors inside a cursor, and inside a
transaction one caught error dooms the whole thing — error 3930, *"the current transaction cannot
be committed"* — so every later statement fails. `dbabrain.common.metric_batch` (the metrics app's
`metric-batch`) connects with `autocommit=True` for exactly that reason. Without the flag, running
a metric's `.sql` here reports a failure the collector would never have hit, which sends the reader after the wrong bug.
Nothing is rolled back in this mode, so use it for read-only SQL:

```bash
python -m dbabrain.common.cli run-sql "@request.json"
# {"connection": {...}, "target": "ACME-192-0-2-245", "autocommit": true, "timeout_seconds": 240,
#  "sql_file": "dbabrain/metrics/collectors/sqlserver/legacy_2008r2/069_sqlserver_linked_server_status.sql"}
```

### Whose names a statement is read by

A login's path decides which schema answers for a bare name, and PostgreSQL takes the function or operator whose types fit a call
most closely from any schema of it. The path ends in `public`, where PostgreSQL 14 and before lets every login create: an
operator `||` for two names made there was called by a statement of the tool, as the login of the tool.

- **SQL of dbabrain's own** - the catalog commands, `db-activity`, `trace-session`, `kill-spid`, `compare-databases`, `copy-schema`,
  the instance's principals, a password's rotation, a metric - **looks in the server's catalog and nowhere else**.
  `connect_engine` sets it when it opens a connection; that is its default, so a caller that forgets it fails at the first table it
  names. A statement asked through `psql` on a host, by a backup, a restore or a check, carries it as `PGOPTIONS` (`lib.pg_names`).
- **SQL a person wrote** is read as they wrote it: `run-sql` - and with it `run-select`, `run-sql-write`, a SQL task, the bot's
  exports - and the statement `query-plan` explains open their connection with `login_names=True`, the login's own path.
- **A name a person gives a command** - `table-info` `orders` - is looked for where their login looks, in a statement whose own names
  all say whose they are; what is then read of it is read by the catalog.
- **On the Oracle 8i bridge** the schema a request names (`database_name`, `sql_access.schema`) is `CURRENT_SCHEMA` for a person's SQL
  alone: under it a schema's own `ALL_TABLES` answers for the server's.

### On the database's own host, as its operating-system user (`sql_access.method` `host`)

`sql_on_host.py`. The direct path opens a driver from the node, so it needs a database
login with a password and a port the node can reach: SQL Server's Windows authentication and Oracle's
`/ AS SYSDBA` - how a DBA signs in on the machine itself - are not within its reach.
`run-sqlcmd` (`run-sql-script`) reaches both but answers with the client's printed text. The host route
goes in over SSH or WinRM (or into the container), runs the engine's own client there, and reads the rows
back - **the same answer as the direct path**: `columns`, `rows`, `result_sets`, the `max_rows` cap,
`capture`, and the batch **rolled back unless `commit`** (or `autocommit`).

```jsonc
{
  "target": "ACME-ORA-01",
  "sql_access": {"method": "host", "login": "os", "run_as": "oracle"},
  "database_name": "ORCLPDB",            // Oracle, login os: the PDB to open (ALTER SESSION SET CONTAINER)
  "sql_text": "SELECT name, open_mode FROM v$pdbs"
}
```

| Engine | Runs | `login: "os"` | `login: "database"` |
| --- | --- | --- | --- |
| SQL Server | `hostsql.batches_script`: .NET `SqlClient` at `localhost,<port>` over **WinRM**, the batches on one connection in one transaction | Windows authentication - the WinRM session's account | refused: a SQL login takes the direct path |
| Oracle | `sqlplus -S -L /nolog`, `SET MARKUP CSV ON` (sqlplus 12.2+), dates in ISO NLS formats | `CONNECT / AS SYSDBA` (or `role`), `oracle_sid` if the host has several | over the host's own listener, `127.0.0.1:<port>/<service_name>` |
| PostgreSQL | `psql --csv`, each statement its own `-c` | the local socket as the OS user - peer or trust (`run_as postgres`) | over `127.0.0.1` with `PGPASSWORD` |
| MySQL | `mysql --xml` | the auth socket as the OS user (`run_as root`) | over `127.0.0.1` with `MYSQL_PWD` |

- **The way in** is the request's `access` (a `remote_exec` access block); a node fills it from the instance's
  `cmd_access`, and for `login: "os"` it looks up **no** database credential (`request_fill`). The
  route may be the inventory's (`db_instances[].sql_access`) or the request's own, over the inventory's
  `direct`: the login goes to the very host the inventory records for that server_id. A `container` on this
  machine needs `access` `{"method": "local"}`.
- **Values:** sqlplus, psql and mysql print them, so they come back as **text** (numbers too), NULL as null -
  psql's NULL is marked (`-P null=...`), mysql's is `xsi:nil`, sqlplus's is an unquoted empty field. SQL
  Server's come back typed, as a driver gives them. `affected_rows` is counted on SQL Server only. On sqlplus a
  query that finds no rows prints nothing, so it gives no result set.
- **The SQL never reaches the client as the client's own commands.** psql runs `\!`, sqlplus `HOST` (and any line
  opening with `#` inside a statement), mysql `system` - a shell on the host, from a request that asked for
  SQL. psql gets each statement in its own `-c`, which it sends to the server whole without reading it for
  meta-commands (`SELECT 1 \! id` comes back as the server's syntax error). sqlplus's text must open
  with SQL or PL/SQL and hold no lone `/`, `.` or `#` line; mysql's no backslash outside a string and no
  client command at a line's start. `client_path` must name the engine's client.
- **No password is a word on a command line:** `PGPASSWORD` / `MYSQL_PWD` from stdin's first line over SSH,
  by name into a container; sqlplus's `CONNECT` is on stdin. `run_as` (sudo) with a database password is
  refused - sudo drops the variable.
- **Refused:** `params`, `prelude`, `named_params` (the clients bind nothing, as on the 8i bridge); SQL Server
  over SSH; `container` or `run_as` on Windows.
- **Only `run-sql` takes the route.** Metrics, SQL tasks and the other commands still open a driver, so an
  instance set to `host` in the inventory still needs a database login for them.
- The answer adds `transport: "host"`, `via`, `login`, `client`; `credential_name` is `os` and `username` is who
  SQL Server says signed in (empty on the others) when the OS signed in.

### Which tool runs it, and who chose it

The engine alone does not choose the tool: python-oracledb speaks Oracle 12.1 and newer, and an
8.1.7 instance handed to it fails with `DPY-3010`. The rule is
[`lib/target_profile.py`](./14_lib.md), and both `run-sql` and `run-cmd` read it.

**The request states the facts.** Every field is optional and empty means *what the connection
states*. The facts of the target stand in `profile`; the three that choose a tool by name stand beside the command:

| Field | For | Effect |
| --- | --- | --- |
| `profile.major_version` | run-sql | the field that decides a driver |
| `driver` | run-sql (SQL Server) | name the driver — the counterpart `sql_access` already gave the transport |
| `oracle_client_mode` | run-sql (Oracle) | `thin` (default) / `thick` — thick is how a pre-12.1 server is reached without the bridge |
| `profile.platform`, `.os`, `.os_major`, `.os_minor` (`platform` beside the command too, run-cmd) | both | which OS, and how old — `Get-CimInstance`/`ConvertTo-Json` are PowerShell 3.0 (NT 6.2) |
| `profile.runtime` | both | `host` (default) / `docker` / `k8s` |

**The answer says what they selected.** `run-sql` returns `target_profile` (the merged profile, with a
`sources` map naming request-vs-config per field) and `tool` — `{tool, chosen_by, reason}` — on
*both* the direct and the legacy-bridge path, so one shape reads either transport. `run-cmd`
returns `host_profile`, `shell` and `shell_dialect`. `chosen_by` is `request | config | rule |
default`: it names where to go and edit when the choice surprises someone - pyodbc and pymssql
bind parameters differently.

**The precedence is one line**: explicit request → per-target config → profile rule → engine
default. What the caller states wins, because the caller is looking at the server and
`db_instances.json` is a file somebody typed.

**Unknown is never a guess.** An instance that states no `major_version` gets no version rule.
What is refused is what is *known* to be impossible — Oracle below 12.1 in thin mode, with
both ways out named in the message:

```bash
python -m dbabrain.common.cli run-sql "@request.json"
# {"target": "ACME-192-0-2-136", "major_version": 8,
#  "connection": {"db_type": "oracle", "host": "192.0.2.136", "port": 1521, "service_name": "LEGACY",
#                 "username": "dbops", "password": "..."},
#  "sql_text": "select * from v$version"}
#
# Oracle 8 cannot be reached by python-oracledb in thin mode (it speaks 12.1 and newer).
# Either route this target through the legacy bridge with sql_access {"method": "api", ...},
# or install an Oracle client and set "oracle_client_mode": "thick".
```

A target already carrying `sql_access.method: "api"` is never asked the driver question at all —
it opens no driver, and refusing an 8i instance for being 8i is exactly what its bridge config
exists to avoid.

**`tool.actual` is what really answered**, next to the plan. On SQL Server the plan is `auto` and
only the connection knows whether Driver 18 opened it first time or Driver 17 picked it up after a
TLS refusal — with every attempt and every loser's error kept:

```json
"tool": {"tool": "auto", "chosen_by": "default",
         "actual": {"driver": "ODBC Driver 18 for SQL Server", "encryption": "yes",
                    "fell_back": false, "attempts": [...]}}
```

**Every byte is encrypted first** (2.11): the walk begins with `Encrypt=yes;TrustServerCertificate=yes`. `optional`, which it began with, is the
driver's name for the old `no`: the login packet is encrypted and nothing after it, unless the server forces it. The handshake is the same one, so
it costs nothing: 25 instances from 2008 R2 to 2025 took it in the time they took before. A server that cannot is reached as before and asked
once a process. **`"sqlserver_encrypt": "require"`** on an instance (`db_instances.json`) never steps down - encrypted, or an error - so nobody on
the way can talk the connection into plaintext; `pymssql`, the last resort, is then not used, for it may be asked to encrypt and not do it. Whom
one talks to is proven by `sqlserver_tls_verify` alone. The driver order does not change with the version.

**`target_profile.observed_version`** is what the *server* said, read off the open connection at no round
trip, and `target_profile.version_drift` appears when it disagrees with the `major_version` somebody typed.

### A request that reads nothing at all

That is every request (rules R09). The **`connection` block** is required
([`lib/connection_spec.py`](./14_lib.md)), no inventory file is opened, and `target` is only a label:

```bash
python -m dbabrain.common.cli run-sql "@request.json"
# {"connection": {"db_type": "sqlserver", "host": "192.0.2.5", "username": "monitor",
#                 "password": "...", "major_version": 16, "label": "lab-mssql"},
#  "sql_text": "SELECT 1"}
```

The block carries the password itself: a `connection.password_ref` is refused, since neither a
secret store nor the environment is read here - the app that calls resolves the ref from its own store.

`run-cmd` and the file transfers (`fetch-file`, `send-file`, `pack-files`, `relay-file` per side)
take the host the same way: an inline **`access`** block, required - a `username` with
a `password`, or a key login (`method: ssh`, `auth_type` other than `password`, and an absolute
`key_file` or none, for the agent's keys). Every way the block could still send the command to the
data folder is refused rather than followed: a `credential_name` without a `username` (a
`users.json` entry), a `password_ref` with no `password` (the secret store), a
`key_file` given as a name (`data/ssh_keys`). The R09 guard runs each of them on a root whose every
file is unreadable. `probe-host` takes its `host` the same way, with the OS facts that change the
verdict.

**`runtime`: `host` (default) | `docker` | `k8s`.** `run-cmd` can put the command *inside* a
container. It wraps only when the **request** states
the runtime: a `container_name` on the instance is enough to describe the target and is deliberately
not enough to redirect a command, or every existing `run-cmd` against a containerised instance would
silently move off the host. A **Windows** host composes the same `docker exec` / `kubectl exec` under
PowerShell quoting instead of `shlex`, with `container_shell` (default `sh -lc`) naming the shell
inside — that is a property of the image, not of the host, so a Linux container on a Windows Docker
host still wants `sh`. On a Windows container host the guarantee is the command text: it is not
verified against a live one.

```bash
run-cmd "@request.json"   # {"access": {...}, "target": "ACME-192-0-2-249-PG-5433", "profile": {"runtime": "docker"},
                        #  "command": "psql --version", "confirm": true, "assume_yes": true}
#   -> psql (PostgreSQL) 18.4          … stated runtime: inside the container
# without "runtime": bash: psql: command not found   … the host, unchanged
```

### Which PowerShell the host has

`host-facts` picks its script from the OS version, not from hope. `Get-CimInstance` and
`ConvertTo-Json` arrived with PowerShell 3.0 / NT 6.2; below that the modern script does not return
less, it fails at cmdlet lookup with a message that reads like a permissions problem. The `wmi`
variant (`_WINDOWS_FACTS_PS2`) uses `Get-WmiObject` and `Win32_Service`, and emits **line records
rather than JSON** for the reason already written above the Linux script: a hand-rolled JSON
printer breaks on the first value containing a quote, and PowerShell 2.0 has no `ConvertTo-Json`.
One parser reads both, so the two shapes cannot drift.

The PowerShell 2.0 script is **not verified against a live host of that vintage**: the guarantee is
the script text and the parser, pinned by tests.

`host-facts` has a **`host.os_matches_inventory`** gate. The `os` caption is not
decoration: it decides the dialect above and the "can this host be managed at all" verdict below.
It is compared on the NT version rather than the caption text, because `Windows NT 6.2 (Build
9200)` and `Microsoft Windows Server 2012 Standard 6.2.9200` are one machine and a textual diff
would cry wolf on every host.

### `probe-host` — what a machine listens on, and what that rules out

```bash
python -m dbabrain.common.cli probe-host '{"host": "192.0.2.236", "target": "ACME-192-0-2-236",
  "os": "Windows Server 2003"}'
# interactive_only - answers on RDP 3389 and no management port, and none is possible:
# Windows Server 2003 ships no WinRM and cannot run the OpenSSH server.
```

The verdict is the point, not the port list: `manageable` / `interactive_only` / `service_only` /
`unreachable`, and with a known OS the detail says whether a missing WinRM is even fixable. Each
port reports `open` / `refused` / `timeout` separately, because on a live host a refusal means the
service is off and a timeout means a filter.

### `sql-command-add` / `sql-target-add` — what a SQL task runs, and where

`add-sql` writes a file, a command and one target in a single call - and, like `sql-target-add`,
refuses a request that names no `credential_name`. These two cover what it cannot
express: a task fed by a Python program, an array or folder of scripts, and additional targets for
a task that already has one.

```bash
# WHAT runs. The script may already exist, or arrive as text and be written here.
python -m dbabrain.common.cli sql-command-add '{"display_name": "Drain the queue",
  "db_type": "sqlserver", "input_type": "python",
  "script_path": "assets/tasks/sqlserver/030_summary.sql",
  "input": {"script": "assets/tasks/python/drain.py",
            "args": ["--target", "{target_server_id}", "--database", "{target_database}"]},
  "parameters": [{"name": "payload", "type": "nvarchar(max)"}]}'

# WHERE it runs. One call per server; three calls is a task on Testing, UAT and production.
python -m dbabrain.common.cli sql-target-add '{"sql_id": 30, "server_id": "ACME-192-0-2-111",
  "database_name": "PAYROLL_Test", "credential_name": "sqlserver_payroll_task",
  "time_window": {"repeat_interval": 60, "timeout": 600}, "logging_on_run": false}'
```

`credential_name` is required: the login the task runs with, named on the target. A request without
it is refused and nothing is written - no instance's `default_credential_name` stands in for it.

`sql_text` in place of an existing `script_path` writes the file, so a task registered from Telegram
and one registered from a checkout take the same path.

A target writes the chats its request names and no other: `logging_on_run` / `alert_on_error`
switched on with no `logging_chat` / `error_chat` (or `notify` block) is written with a blank chat,
not sent, and listed in the answer's `warnings` - never routed to a level the request did not name.

Both refuse before writing anything: a script that does not exist, an `input.parameter` with no
matching entry in `parameters` (the runner writes the `DECLARE` from it), a `{name}` in
`input.args` that is neither a declared parameter nor one of the reserved `{target_server_id}` /
`{target_database}`, a `target_no` already taken, and a target whose `sql_id` has no command.

### `remote-credential-add` — the OS login, and the block that names it

`instance-add` registers a database. The machine it runs on needs a *second* login — the OS
account a collector opens an SSH, WinRM or WMI session with. Without it a host-only record registered
with `instance-add` is a target nothing can log in to.

```bash
# the credential and the cmd_access block that points at it, in one call
python -m dbabrain.common.cli remote-credential-add '{"server_id": "ACME-192-0-2-50",
  "username": "ACME\\svc_monitor", "password": "...", "method": "winrm", "platform": "windows"}'

# an existing secret instead of a new one, and no block yet
python -m dbabrain.common.cli remote-credential-add '{"server_id": "ACME-192-0-2-50",
  "username": "admin", "password_ref": "REMOTE_192_0_2_50_ADMIN"}'

# a Windows Server 2003 host (no SSH, no WinRM): method wmi writes shell cmd, port 135 and
# auth_type password; its local account is named MACHINE\user
python -m dbabrain.common.cli remote-credential-add '{"server_id": "ACME-192-0-2-35",
  "username": "ORACLE\\administrator", "password_ref": "REMOTE_192_0_2_35_ADMINISTRATOR",
  "method": "wmi", "platform": "windows"}'
```

It writes `users.json` `remote_credentials`, the encrypted secret, and — when a `method` is given
— `cmd_access` on that `server_id`'s inventory record. `host` comes off the record when it is not
given, so the two cannot disagree; the credential is replaced **inside** its group rather than the
group being replaced, because a machine legitimately carries an admin account and a service
account and adding one must not delete the other.

**Run again with `replace`, it changes what the request names.** Everything else stays: `cert_validation`, `winrm_auth`,
`smb_min_protocol`, the time limits, the host's own port, address and shell, `enabled: false`, and in the login its
`password_ref`, role, owner and note. Three things go with the change that makes them untrue: the fields only the old `method` read
(with its port and shell), a `shell_version` when the shell is another, and a login written in the block itself. Each value that
went is in `replaced_fields` - `record`, `field`, `was`, `now` - and in the message. An address given without a `method`, on
a host whose block names another, is refused: a login is found under the address of the block.

Three refusals, and they are the reason this is a command rather than a documented hand-edit:

| Refused | Because |
| --- | --- |
| `method: "local"` on a remote host | It runs inside the dbabrain container and reports the **container's** CPU, disk and uptime under that host's name. A wrong answer, not a failure — `remote_exec.assert_local_host` catches it later, at collection time |
| a password on `method: "ssh"` with no explicit `auth_type` | `auth_type` **defaults to `key`**, and a key-auth block resolves to *no credential at all* (deliberately — the node's own key is the login). The password would be encrypted, stored, and never read |
| `platform` written inside `cmd_access` | It belongs on the record. `resolve_cmd_access` copies it into the resolved block, so one inside the raw block is either redundant or a second, disagreeing answer |

A request with no `method` is answered honestly rather than as a success: `cmd_access_written`
is false and `next` says nothing reaches the host yet. A `method` for a `server_id` the inventory does not hold is refused.

**A refusal writes nothing** (2.9), here and in `instance-add`: every check stands before the first write, and the last thing
that may refuse is the secret store, which a wrong passphrase does not open. Then the secret, `users.json` and the
inventory are written, in that order.

### `instance-add` - a registration states its `site` and its `environment` (0.39.0)

A request states `server_id`, `db_type`, `ip`, `site` and `environment` (the legacy spelling `env`
counts); one without `site` or `environment` is refused with every missing field named, before
anything is written. It is judged from the request alone (rules R09). Nothing defaults - which site a
machine belongs to and whether it is production are its owner's to say, and a restore onto a target
whose record states no environment is refused (`lib.integrity.production_target_refusal`, docs/08) -
and `upgrade-config` writes neither into an existing record. Any other field of an inventory record
(`db_instance` in the reference: `system`, `note`, `metrics` ...) is passed through to the record. A
`keep_default` request (below) writes no inventory field, so it carries neither.

### `instance-add` - what a server may be called (2.9)

`server_id` is letters, digits, `.`, `_` and `-`, at most 64 characters; `ip` an address or a host's name; `instance_name`, `server_name` and `service_name` are one line of at most
128, with no quote, backtick, `<` or `>`. Anything else is refused by the field's name, the text not repeated: `list-targets` answers these
names to every reader as the node's own words. A record written before is read as it was, and `check-objects` names it.

### `instance-add` - each engine's own required fields (2.2, rules R59)

Which fields a record needs depends on its `db_type`, and the reference says so for every field: `describe-object
db_instance` gives each one's `required_by` - per engine `required`, `required_on_host` (an engine on the host
itself: no `container_name`), `optional` or `not_used` - and `lib.instance_fields` holds the same table. Every
engine states `os`, `platform` and `owner`; SQL Server its `server_name` and `instance_name`; Oracle its
`instance_name`, `service_name` and, on the host, `oracle_home`; PostgreSQL its `database_name`, `pg_data_dir` and,
on the host, `pg_bin_dir`; every engine its `port`, `major_version` and `default_credential_name` (so a login - an
engine with no login is refused). A host states `server_name` and `cmd_access`. `instance-add` refuses an active
record with any gap, naming every one at once, before anything is written; a field its engine does not use is
refused too. Only `cmd_access` of a host is left to `remote-credential-add`, which the answer's `warnings` names.
An inactive record is written as given and held again when it is switched on. `check-objects` counts the same gaps
in a file written by hand. The machine's facts are the instance's because a restore reads them there (docs/08).

### A stored password at a new address - `logins_at_new_address` (2.9)

`instance-add` and `remote-credential-add` answer which password stored earlier the node will now send to an address it did not go to
before: its reference, the server, the address - with the port, the route and whether the certificate is checked - and where it went until now (empty for a secret that served no server). A record with a
new `ip` and an old `password_ref` is enough for that, and the next metric pass signs in there. Nothing is refused - one login on many servers is
ordinary - and a password typed in the request itself is not listed. Over MCP the node's own chat is told too ([16](./16_mcp_app.md#what-keeps-it-safe)).

### A second database login on a server - `instance-add` with `keep_default`

A server often carries more than one database login - a monitor account beside the DBA's, an
application user beside `sys` - and only one is its default (`default_credential_name`, the login
metrics and a `run-sql` that names none run as). `instance-add` writes its login as that default;
with `keep_default` it adds another and the default stays.

```bash
python -m dbabrain.common.cli instance-add "@dba_login.json" --key-base64 ...
# {"server_id": "ACME-192-0-2-50", "db_type": "sqlserver", "ip": "192.0.2.50",
#  "username": "dba", "password": "...", "credential_name": "MSSQL_ACME_192_0_2_50_DBA",
#  "role": "dba", "keep_default": true}
```

It writes `users.json` and the secret, and leaves `db_instances.json` as it is. It refuses, before
writing anything: a `server_id` that is not registered; a `db_type` or `ip` other than the
record's (the login would be filed under another machine); no `credential_name` (the derived one
*is* the default's name) or the default's own; any inventory field, `site` and `environment`
included (it would be ignored); and a
login of that name already there, unless `replace`. A run then names it:
`run-sql` with `"target"` and `"credential_name"`.

### Which login a target runs as (credentials)

`lib.data_sources.find_database_credential()` is the **only** answer to "which login does this
target use", shared by metrics, sql_tasks, the Telegram commands and `request_fill` (which finishes
`run-sql`'s `connection`). No login is ever chosen by role or by file order.

**`credential_name` is required.** The caller hands over the name its target states - or, for
metrics and `request_fill`, the instance's `default_credential_name` when the target states none. A
SQL task target states its own: no instance default stands in for it. Unnamed or unknown raises
`CredentialNotFound`, listing the names that server does have. Matching narrows only on the keys the
caller supplies — `server_id` always, then `db_type`/`service_name`/`instance_name` when given
(case-insensitive; an empty value on either side is not a constraint, because inventories fill these
unevenly; on SQL Server `service_name` is a label and never narrows).

Callers keep their own failure shape: metrics leaves `credential=None` so the collector reports
that one target instead of aborting the run; sql_tasks returns `None` and fails the target; the
Telegram command raises, and `request_fill` raises `RequestFillError` naming the server.

Verify the config satisfies this before a deploy:

```bash
python -m dbabrain.common.cli check-credentials   # exit 1 lists every target with no login
```

It checks a legacy-Oracle target too, and by what that target actually needs: the credential its
connect string is built from, plus `sql_access.secret_ref` over `api`. When the secret
store opens — no key is required, and without one this part is simply skipped — a ref that is
*named* and not *in* the store is reported as well — for example a secret present on the master
and absent on the node running the collection.

### `datetimeoffset` and other ODBC types

pyodbc cannot decode `SQL_SS_TIMESTAMPOFFSET` (type **-155**) on its own: one
`datetimeoffset` column — every Query Store view has several — fails the whole query
with `ODBC SQL type -155 is not yet supported. column-index=N type=-155 (HY106)`.
`sql_execution.connect_sqlserver` registers an output converter for it on every
connection it opens, so no caller has to know the type code. A driver without
`add_output_converter` (pymssql) is left untouched.

A `sql_variant` holding an integer - `SERVERPROPERTY('EngineEdition')`, `DATABASEPROPERTYEX(...)`,
`sys.extended_properties.value` - reaches pyodbc under the driver's C type code (**-16** int, **-25**
bigint, **-15** smallint, **-28** tinyint) and fails the same way; `SQL_VARIANT_INTEGERS` names the four,
and each is read as the integer its bytes hold. Every other base type of a `sql_variant` decodes by itself.

---

## Which clock this node is on (`timezone`)

`self-status` says what this installation *is*; `timezone` says what hour it thinks it is, and puts
that on the record. **It is `db.cli`'s command** (rules R43): `common.cli` has none of that name,
and `upgrade-config` points an old command line at `db.cli`, which takes the same JSON request.

```bash
python -m dbabrain.db.cli --config config.json timezone --format txt
```

```
node          : pc-master (master) on DB-MASTER
timezone      : Asia/Ho_Chi_Minh  [config.json]
utc offset    : +07 (420 min)  +07
now (display) : 2026-09-07 08:55:31 +07
now (stored)  : 2026-09-07T01:55:31Z
```

**Asked nothing more, it opens no store.** Like `self-status`, it still answers when the store is
down — "which clock am I on" is exactly the question asked when something is misconfigured — and
with no readable config at all, which it says.

**Putting the answer on the record** is the same command with `--record`:

```bash
python -m dbabrain.db.cli --config config.json timezone --record --list
```

That upserts one row in `runtime_nodes` and lists the cluster. It is the only way to see whether a
master and a worker **sharing one store** agree about the hour — each reads its own `config.json`. A `time_window` firing at the wrong hour on
one node looks exactly like a schedule that was never due. The daemon writes the same row at
start-up, and swallows any failure doing so: turning "could not note the timezone" into "the daemon
did not start" would be worse than the gap in the record. `--set <zone>` writes an IANA name into
`config.json` and reports the clock it resolves to.

The *rule* underneath both — parse a declaration, resolve it, render an instant — is pure and lives
in `dbabrain/lib/timezone.py`, imported by every app.

---

## What state a server is in (`db-status`)

One command answers *"is it up, and can it be used"* for SQL Server, PostgreSQL, Oracle and MySQL, in
one shape, so a caller does not need to know which engine it is talking to. Over MCP it is
`read-instance`'s `status` view.

```bash
python -m dbabrain.common.cli db-status '{"target": "ACME-192-0-2-248", "connection": {...}}'
python -m dbabrain.common.cli db-status '{"target": "ACME-192-0-2-248", "depth": "database", "connection": {...}}'
python -m dbabrain.common.cli db-status '@request.json'
```

`connection` is the SQL login `run-sql` takes (nothing is looked up): `db_type`, `host`,
`port`, `username` and the `password` itself - so the request goes in a file or on stdin.
`database_names` names the databases to ask at depth `database` (none: every one); at depth `schema`,
`schemas` names the schemas and `database` the database they are in, required on SQL Server and PostgreSQL.

### Three depths, and which one is *correct* depends on the engine

| Depth | What it answers |
| --- | --- |
| `instance` (default) | Is the engine up and answering |
| `database` | One named database's own state |
| `schema` | A schema inside a database, and whether the asking login can see it |

**PostgreSQL and Oracle restore at the level of the instance** — `pg_basebackup` plus WAL replay,
RMAN `DUPLICATE` — so for a restore the instance depth is the whole answer there, and walking the
databases asks the same question repeatedly. **SQL Server restores one database at a time**, so each
can fail on its own and the database depth is what that engine needs. The deeper depths exist for
every engine because other callers ask other questions.

### Two rules it exists to enforce

**The instance is checked at every depth.** A verdict about a database on an instance nobody could
reach is a guess, not a verdict — so the instance probe runs first whatever was asked for, and when
it fails nothing deeper is attempted. Asking anyway produces a second, less useful copy of the same
failure.

**A state column is never the whole answer.** A real statement is run on the instance and in each
database asked about, because every engine has a way of looking finished and being unusable (a schema is
`PRESENT` when the asking login can see it):

| Engine | Looks finished | Is not usable |
| --- | --- | --- |
| SQL Server | the restore command returned | the database is `RESTORING`, or reads `ONLINE` and refuses a query while it finishes an upgrade step |
| PostgreSQL | the cluster is up and accepts connections | `pg_is_in_recovery()` is true and every write is refused |
| Oracle | `v$instance.status` is `OPEN` | `v$database.open_mode` is `MOUNTED` — RMAN finished and the database was never opened |
| MySQL | the server answers | nothing it reports alone: it has no recovery mode it answers from. `@@global.read_only` is said as `READ ONLY` beside `ACCEPTING`, and both are usable - a replica, or a server set aside, answers every query (as Oracle's `READ ONLY` is usable). Not `super_read_only`: MariaDB, served as `mysql`, has none |

The Oracle row is why the Oracle probe reads **both** columns: the instance's status alone answers
"up" about a database nobody can query. On MySQL a database is a schema, every one `ONLINE` in
`list-databases`; each asked about is proven by a count of its tables, connected with it as the default
schema (`table_schema = database()`).

### What comes back

```json
{"ok": false, "depth": "database", "db_type": "sqlserver", "server_id": "ACME-SQL01",
 "instance": {"ok": true, "state": "ONLINE", "version": "16.0.1000", "edition": "Developer"},
 "items": [{"name": "SALES", "kind": "database", "state": "ONLINE", "ok": true,
            "detail": "answered; 7 tables visible"},
           {"name": "STAGING", "kind": "database", "state": "RESTORING", "ok": false,
            "detail": "state is RESTORING"}],
 "checked": 2, "failed": 1}
```

A database that was **asked about and is not there** comes back as `ABSENT` with `ok: false` rather
than being left out — silence is how an empty check passes for a database a restore never created.

`success` in the response envelope is whether the *question was answered*; `data.ok` is the
*answer*. A server that is down is a successful call reporting `ok: false`. That split is what lets
a caller tell "it is broken" from "I could not find out", and it is the same one `check-secret`
makes.

### Where it sits

It is the **verdict** layer over `db_catalog`, which is the **listing** layer: `list-databases` and
`list-schemas` say what exists and what state the engine reports, and `db-status` decides what that
means. Kept apart on purpose — a listing that also decides has to be re-read every time the rule
changes.

It is also distinct from `verify-restore`, which asks the same question *in the context of a
restore* and reaches Oracle and PostgreSQL over ssh, because a container-to-container drill is
reachable that way and not through the inventory. `db-status` takes the `connection` an app fills
from the inventory (`request_fill`) and runs on the ordinary SQL path.

---

## Describing this installation (`self_status`)

`self-status` is the process reporting on itself and the machine under it. It is deliberately the
odd one out among the status answers, and the distinction is the whole reason it exists:

| Command | Describes | Reaches |
| --- | --- | --- |
| `db.cli ops-status` | whether the **apps** ran on schedule - answered, with nothing sent, when there is no Telegram group or none at the level asked for | the store |
| `common.cli host-facts` | a **monitored host** | that host, over its `cmd_access` |
| `control.cli worker-status` | the **worker**, from the master | SSH |
| `common.cli self-status` | **this installation and this machine**, and each app command's last run as its caller states it | nothing |

Reaching nothing is the point: it still answers when the store is unreachable, which is one of the
times somebody most wants to know what version they are talking to.

```bash
python -m dbabrain.common.cli self-status '{}'              # JSON envelope
python -m dbabrain.common.cli self-status '{"format":"txt"}' # the chat listing
python -m dbabrain.common.cli self-status "@req.json"          # {"format":"txt","last_runs":{...}} - stated
```

**What this node schedules.** The listing ends with one line per app command from
`data/app_commands.json`, inactive ones and other roles' included, so the list says what exists:
on/off or `<role> only`, `run_mode` with its `max_parallel`, the interval, the hour window and the
weekdays. Whether a command runs here is decided by `dbabrain.lib.node_role.runs_on` — the same rule
the daemon uses, so the report cannot disagree with the scheduler.

The **last run** is in `job_runs`, which `common` may not open (R04) - so it is the request's
(`last_runs`, `{code: {status, started_at}}`, R09). There is one `self-status`, `common`'s (rules
R43), and `/spbot_self_status` states the column: the bot finishes the
request from its node's store (`telegram.command_cli.with_last_runs`, through
`ops_status.latest_runs`, one query for every code) before it runs `common.cli self-status`. The
column is the only part allowed to fail: a store the bot cannot read arrives as `store_error` and
prints `(last run unknown: <why>)`; a request that states nothing prints *not stated* - never
"never ran" - and the rest of the report stands.

**The store is an object**: `data.store` is `output_self_status_store` - `backend`, and `host`, `port`,
`database`, `schema`, `username` on PostgreSQL or `path` on SQLite, never a password - and the listing's `store` line
is drawn from it. Named, never connected to: the command still answers when the store is down.

What it takes care to get right rather than merely report:

- **The product, before the version.** The published `dbabrain` wheel and a private build of this
  tree are the same toolkit under two numbering schemes; both are named `dbabrain`, and the version is
  what tells them apart (`PUBLIC_VERSION`). A tree that was never pip-installed says that instead of
  claiming a name.
- **Memory as *this process* experiences it.** Inside a container `/proc/meminfo` is the host's
  memory, not the cgroup limit; the cgroup is read first, an "unlimited" cgroup sentinel falls
  through instead of reporting 8 EiB, and every figure carries the source it came from.
- **Docker or the OS, and which OS.** `platform.platform()` answers "Linux" to both Ubuntu and RHEL,
  which does not help anyone deciding whether a package name applies.
- **Where its own pages are — built, never recited.** The block lists the
  console, the reports mount and the pages under stable names, with the port taken from the
  webhost entry's own `command_text` (`data_sources.webhost_endpoints`). Stating a port from
  memory in a status report is the same defect the block exists to catch. A node with no webhost
  entry says *not served from this node* rather than inventing a default, and a disabled entry is
  named because nothing is listening on it.
- **Whether the published links still point here.** `report_base_url` is one configured string and
  nothing re-renders a page that is already on disk, so a moved estate keeps publishing links to
  the node it moved off. `self-status` compares that setting against this node's own base and prints
  a `WARNING` naming both when they disagree.

No third-party dependency does any of this — none of the package's is `psutil`. What the
standard library cannot answer on a platform is reported as unavailable rather than guessed.

## API index — what already exists here

**Read this before writing a helper in an app.** If a function below covers what you need,
use it; an app-private reimplementation of anything in this table is a defect, not a style
preference (see *Design rules*). Names are the public API of `dbabrain.common.<module>`. The
pure rules an app imports - `time_window`, `notify`, `notify_route`, `data_sources`, `secret_text`,
`result_format`, `xlsx_export`, `policy_engine`, `listing` and the rest - are `dbabrain.lib`'s, in
[`14_lib.md`](./14_lib.md).

| Module | Public API |
| --- | --- |
| `config_admin` | `add_sql_task()`, `set_metric_toggle()`, `set_metric_severity_map()`, `known_metric_codes()`, `next_sql_id()`, `next_target_no()`, `normalize_time_window()`, `slugify()`; `ConfigAdminError`; `MANUAL_SCHEDULE`. Its CLI face is `common.cli add-sql` / `metric-toggle`, and both answer in the response envelope. `normalize_output()` and `OUTPUT_FORMATS` are `lib.task_output`'s, `resolve_target_from_server_id()` is `data_sources.resolve_sql_target_fields()`: an app needs neither from here |
| `confirm` | `require_confirmation()`, `banner()`, `is_interactive()`, `open_terminal()`, `read_answer()`; `CONFIRM_WORD`, `CONFIRM_FORMS`, `ANSWER_DEADLINE_SECONDS` |
| `evidence` | `GateReport` (`add()`, `note()`, `say()`, `blockers()`, `passed()`, `status()`, `counts()`, `to_dict()`, `render()`, `write()`), `Gate`, `new_run_id()`, `symbol()`; `OK`, `WARN`, `FAIL`, `SKIP`, `DEFAULT_EVIDENCE_ROOT` |
| `host_ops` | `host_facts()`, `service_control()`, `restart_host()`, `resolve_host()`, `open_host_session()`, `read_facts()`, `service_states()`, `wait_for_services()`, `wait_for_port()`, `is_service_up()`, `check_maintenance_window()`, `maintenance_policy()`, `parse_json_output()`; `HostTarget`, `HostOpsError`; `DEFAULT_POLICY`. The `cmd_access` readers — `resolve_cmd_access()`, `resolve_cmd_credential()`, `resolve_platform()`, `infer_platform_from_os()`, `SUPPORTED_PLATFORMS`, `SUPPORTED_CMD_ACCESS_METHODS` — are `lib.cmd_access`, re-exported here |
| `sqlserver_patch` | `precheck()`, `apply_cu()`, `verify_build()`, `patch_arguments()`, `patch_exit_verdict()`, `sqlserver_service_names()`, `sqlserver_registry_key()`, `setup_log_root()`, `version_tuple()`; `SqlServerPatchError`; `EXIT_SUCCESS`, `EXIT_SUCCESS_RESTART_REQUIRED` |
| `file_transfer` | `fetch_file()`, `send_file()`, `pack_files()`; `FileTransferError`; `STATUS_COPIED`, `STATUS_REPLACED`, `STATUS_SKIPPED_EXISTS`, `PARTIAL_SUFFIX` |
| `oracle_bridge` | `run_query()`, `run_bridge_query()`, `normalize_sql_access()`, `is_legacy()`, `build_connect_string()`, `resolve_connect()`, `resolve_secret()`, `connect_mode()`, `schema_prelude()`, `prepare_sql()`, `subprocess_argv()`, `encrypt_token()`; `LegacyOracleError` |
| `remote_exec` | `open_session()`, `run_command()`, `run_script()`, `shell_prelude()`, `resolve_secret_value()`, `build_invoke_command_script()`, `build_invoke_command_argv()`, `encode_powershell_command()`, `quote_powershell()`; `RemoteAccess`, `RemoteResult`, `RemoteSession`/`SshSession`/`WinrmSession`/`LocalSession`; `RemoteExecError` + `RemoteAuthError`/`RemoteConnectError`/`RemoteTimeoutError` |
| `sql_execution` | `connect_sqlserver()`, `build_sqlserver_conn_str()`, `choose_sqlserver_driver()`, `sqlserver_driver_candidates()`, `register_output_converters()`, `decode_timestampoffset()`, `split_sql_batches()`, `odbc_value()`, `resolve_password()`, `load_credentials_file()`, `load_remote_credentials_file()`, `load_database_inventory()`, `load_json_file()` |
| `sql_run` | `run_sql()`, `json_safe_result()`, `resolve_stated_connection()`, `connect_target()`, `execute_capture_first()`, `query_rows()`, `query_value()`, `split_batches_for()`; `SqlRunRequest`, `SqlRunError` |
| `db_connect` | `connect_engine()`, `normalize_db_type()`, `default_database()`; `DbConnectError`; `SUPPORTED_DB_TYPES` |
| `ssh` | `open_ssh_client()`, `open_key_file()`. Re-exported from `lib.ssh_errors`: `SshError` + `SshAuthError`/`SshConnectError`/`SshTimeoutError`/`SshHostKeyChanged` (the key finders are `lib.data_sources.ssh_auth`'s and are not re-exported) |

The shared **JSON config objects** (`time_window`, `notify`, `cmd_access`, `sql_access`), with
the parser of each, are specified in
[Shared config objects](#shared-config-objects-the-json-contracts) below.

---

## Design rules

- **A shared function wins over a private one.** If `common` already answers a question,
  an app must call it — writing an app-private version of something in the *API index*
  above is a defect. Two copies of a rule diverge the moment one of them is fixed, and the
  bug then lives in whichever app nobody looked at. When designing a new app, read the API
  index first and design against it; when you need something `common` almost has, extend
  the `common` function rather than forking it locally. Concretely, this rule has already
  been applied to: SSH connects (`ssh.open_ssh_client`), remote command execution
  (`remote_exec`), and - in `lib`, beside it - notify routing (`notify` + `notify_route`),
  scheduling (`time_window`), data loading (`data_sources`) and crypto (`secret_text`).
- **No cross-app imports.** Apps run `common`'s commands and import `lib`, never each other. New
  shared logic goes here, not into one app that another app then imports.
  - The **add-SQL config-write engine** lives here for exactly this reason:
    `dbabrain/common/config_admin.py` performs the atomic JSON/file writes that register a new SQL
    task (`.sql` file + `sql_commands.json` + `sql_targets.json`). It is shared logic — reached
    by an operator at a shell **and** by the Telegram `add_sql_task` action, both through
    `python -m dbabrain.common.cli add-sql` — so it sits in `common`, not in `sql_tasks` where
    Telegram would have to import it. It connects to no database and imports no execution path.
- **Config-driven, no hardcoded secrets.** A credential reaches a command in its request, filled by
  the app from the data folder and the encrypted secret file (`lib.data_sources` /
  `lib.secret_text`) — never inlined in code.
- **Cross-platform by construction.** Windows-only assumptions (PowerShell path) are
  resolved at runtime via `lib/shell.py`; the same code runs on the Windows host and in the
  Linux container.
- **A one-off you had to write is a command you were missing.** If answering a question or
  performing an operation needed a script — auditing every secret, rotating a password, probing
  what a host actually listens on — that work belongs in a `common` module with a
  `dbabrain.common.cli` face, in the same pass. A throwaway script answers the question once and
  takes its target resolution, its edge cases and its ordering rules to the grave; the next person
  writes it again, slightly differently, and the two disagree about where a secret lives. Both
  `password_rotation` and `secret_check` exist because they were written as scratch scripts first,
  and the scripts got the port, the protocol and the parameter binding wrong.
- **A `common` CLI command takes a JSON object.** Not flags, not positional arguments: one object,
  passed inline, as `@path/to/request.json`, or on stdin (`-`). It is the shape config already has,
  so a `data/*.json` block, a Telegram action and a shell caller hand the same payload through
  untranslated, and adding a field never breaks an existing caller. Every command follows it, and
  `tests/common/test_common_cli_json_contract.py` holds them to it — a new command that invents its own
  flag vocabulary fails there rather than shipping. Parsing is shared: `_read_json_request` in
  `dbabrain/common/cli.py` is the only reader, so every command accepts the same three input forms
  and reports a bad payload identically. Three commands (`add-sql`, `metric-toggle`, `list-targets`)
  predate the rule and still accept their original flag/word form as compatibility;
  `_optional_json_request` tells the two apart; no new command has a flag form. `check-credentials`
  refuses a bare folder with the `{"data_dir": ...}` it is written as.
- **One convention per concern.** `lib.time_window` is the only scheduling authority;
  `lib.data_sources` is the only data-folder loader; `lib.secret_text` is the only crypto path;
  `remote_exec` (over `ssh`) is the only way to reach another machine; `confirm` is the only
  way to ask a human before something irreversible. Duplicating any of
  these in an app is a defect — a second paramiko `connect()` or a second hand-built
  `Invoke-Command` string in an app is exactly the drift this layer exists to prevent.

## Finding this estate's names in files that ship (`identifier_scan`)

`check-identifiers` answers one question: **which of the identifiers this estate actually uses
appear in the files that leave this repository.** It opens nothing — no host, no database, no secret. It reads
configuration to learn what to look for, then reads files. A gate that can *do* something is a gate
nobody lets run unattended.

```bash
python -m dbabrain.common.cli check-identifiers '{}'                       # the shipping surface
python -m dbabrain.common.cli check-identifiers '{"paths": ["dbabrain/sre"]}'
python -m dbabrain.common.cli check-identifiers '{"extra_terms": ["CLOUD"]}'
```

Finding something is the **answer**, not a failure: the command exits 0 and the count is in
`data.hits`. It exits non-zero only when it could not run — the same distinction `check-secret`
makes between "the estate is like this" and "dbabrain could not look". A **refusal** - no identifiers
to search for, or no file to read, either of which would report every tree clean - answers
`data.refused: true`, so a caller can tell "could not look" from "broke" without reading the
message: the export says SKIPPED for the first and stops for the second.

### It reads your inventory instead of maintaining a map

The terms are not a pattern list and not a table in `CONTRIBUTING.md`. They come from
`db_instances.json`, which already names every address, `server_id`, service, database and
credential you run, plus the Telegram files, which name the people. Two consequences, and both are
the reason it is built this way:

- **A hit cannot be a false positive by construction.** Every term is a value this operator uses.
  Except a vendor's constant a lab record repeats - `FREEPDB1`, or `FREE`, Oracle Free's SID, which
  matches every `FREE_SPACE` in a tree - and those sit in `GENERIC_TERMS` with their reason.
- **The answer improves on its own.** A machine added to the inventory is searched for from that
  moment. A hand-maintained map is a second copy of the estate, and the two disagree the first time
  somebody adds a server without updating the map.

### One identifier, three spellings

This project writes an address three ways, and each hid from a different earlier grep:

| Written | Where |
| --- | --- |
| `192.0.2.248` | configuration |
| `192-0-2-248` | inside a `server_id` — `ACME-192-0-2-248-MSSQL-1433` |
| `192_0_2_248` | inside a secret ref — and `\b` in a grep does **not** match here, because `_` is a word character |

All three are one machine. A scan that knows only the dotted form reports the tree clean while two
thirds of it are still there.

Two more places a name hides, and the scan and the showcase scrub (`build-showcase`) read both the
same way:

- **The two-octet shorthand** (`2.248`) counts when a name touches it - a letter or `_` on the left,
  or on the right `_` or a word of three letters or more. A shorter neighbour on the right is a unit:
  `3d 0.2x`, `17.1s`, `4.5ms` are measurements. And a fake's shorthand can be a real machine's - fakes live in
  `198.51.100.0/24`, which reads `100.N` - so where it would be, the scrub writes the whole fake.
- **An instance joined to its database by `_`** in a backup file's name -
  `<server>$<INSTANCE>_<DB>_LOG_...` - counts after `$` and before `_`.

### Three tiers, because the inventory contains ordinary English

An estate has databases called `Export`, `Inventory` or `Maintenance`. Matched as substrings, every
occurrence of the word "inventory" in `inventory_report.py` would be a finding.

| Tier | What it is | How it is matched | Counted in `hits`? |
| --- | --- | --- | :---: |
| `certain` | an address, or a token carrying both a digit and a separator | substring, case-insensitive — it must be found *inside* a `server_id` | yes |
| `likely` | a distinctive token: all-caps, or carrying an underscore | whole word, case-sensitive | yes |
| `review` | an ordinary word that is also a database name | whole word, case-sensitive | **no** |

`review` is reported in `data.review` and deliberately kept out of the number a gate acts on.
Rewriting those mechanically is how a scrub renames a Python function called `export`.

**A person or a chat is never `review`**, whatever its shape. A Telegram user id is digits with no
separator and a username is often plain lowercase, so by shape both read as ordinary words: a term
from the Telegram files is at least `likely`.

**The default surface includes `tests/`**, `CHANGELOG.md` and `.github/`: all three ship, in the
public repository and (the tests) in every sdist.

### Its sibling: `check-secret-literals`

`check-identifiers` finds names; a password is not a name. `check-secret-literals` decrypts the
store and searches the same surface for every stored **value**, reporting the ref and the line and
never the value. It also searches for **the passphrase itself**, as typed and as the
base64 `--key-base64` takes: the store cannot hold its own key, so a search of its values alone
would never look for it.

```bash
python -m dbabrain.common.cli check-secret-literals '{}'      # needs the key; 0 hit(s) is the pass
```

### What is never reported, and why each one is there

Two lists, and every entry carries its reason — an unexplained exclusion is how a scan quietly
stops covering something, and the next reader cannot tell a decision from an annoyance.

- **`ALWAYS_ALLOWED`** — matched against the surrounding text, not the token, because what makes
  `172.17.0.0` allowed is the `/16` after it. It holds the RFC 5737 documentation ranges in all
  three spellings, Docker's default address pool, and the Oracle version numbers `11.2.0.2` and
  `8.1.7.0` that a naive IPv4 regex corrupts.
- **`GENERIC_TERMS`** — configured values that identify nothing: environment labels, engine names,
  system databases, and **vendor defaults**. `MSSQLSERVER` is how Windows registers a default
  instance and `FREEPDB1` is Oracle Free's default PDB; they read as estate names, are identical in
  every install, and scrubbing them would break the code that depends on the vendor's spelling.
  One name is there by decision rather than by that rule: `db_ops_store`, the container
  of the toolkit's own runtime store, which names the tool and is used as the worked example of a
  database in a container. Its host and its credential are still searched for.

The RFC 5737 exclusion is worth its own line: without it the scan **flags its own output**, and a
checker that reports success as failure is one the next person switches off.

### The failure it must never have

`load_db_instances` is best-effort — a missing file yields `[]` rather than raising, which is right
for a collector that must not stop the estate's monitoring over one bad path, and exactly wrong
here. **Zero terms means every tree scans clean.** So `collect_identifiers` refuses an empty
inventory and names the file it expected, because the one failure this checker cannot afford is the
one it would report as success.

## Refreshing an example from your own file (`example_lift`)

```bash
python -m dbabrain.common.cli lift-example '{"source": "data/metric_definitions.json"}'
python -m dbabrain.common.cli lift-example '{"source": "data/sla_policies.json", "write": false}'
```

Every file under `data/` has a `*.example.json` beside it, and **the examples ship** — they are
what a stranger copies to get a working tool root and what the documentation points at. So the two
drift in one direction: your file gains records as the estate grows, and the example does not.

`destination` (`dest` is still read) defaults to the `*.example.json` beside the source. `write: false` reports what would happen
and writes nothing.

### It refuses; it does not scrub

The command copies, then runs `check-identifiers` over what it *would* write. If anything real
would cross it writes nothing and names the terms:

```json
{"identifier_hits": 5, "terms": ["198.51.100.20", "SALESDB", "SALESCLUSTER"], "written": false}
```

(The terms above are the documentation placeholders: an explanation of a pattern must not
contain the pattern.)

That is the design and not a limitation. A tool that quietly rewrote what it found would be a
second scrubber with its own opinions about which spelling of a hostname is which. The fix belongs
in the source - typically a `note` field naming the machine a number was learned on: the reasoning
survives the machine's removal, and the note gets better.

### And it refuses a source that would not load

Every path a record names — `path`, `file`, `script` — is resolved before anything is written, in
**both** vocabularies these files use: `assets/backup/...` through `resolve_tool_path`, and
`sqlserver/001_....sql` relative to the shipped collectors. A lifted catalogue naming a variant that
is not there refuses to load, and it does so on somebody else's machine, at collection time, hours
after the mistake. `blank_keys` names the keys whose values are emptied on the way (`blanked` counts them).

## A dbabrain key (`key-request`, `key-renew`, `key-status`, 1.0.0)

**The key opens no premium feature: it links a node to dbabrain.dev** (`dbabrain mcp connect`, the one
door it holds - `lib.dbabrain_key.link_gate_here`). Reports, backup / restore, SRE, the MCP server's tools that
change something and the assistant need the node's **registration certificate** - its admin runs
`dbabrain mcp register` once the node is linked, and again before each certificate's term ends (14 days at most);
a node without a valid one runs none of them whatever key it holds
([16](./16_mcp_app.md#the-certificate-opens-the-premium-features)). Without either a node keeps its metrics,
SLA and SQL tasks - the instant alerts are reports and wait for the certificate. `common/dbabrain_key_admin.py`:

- **`dbabrain key-request`** - a device sign-in with `{"purpose": "key"}` (the one way a key is asked for; `mcp
  connect` itself links only by the key): a code
  and a link are printed, the person signs in on dbabrain.dev with their email and approves, and the
  signed key arrives once. The order is the point: the **store opens first** (a key handed over and
  then not storable is lost, and it has already replaced the account's earlier one); the key is
  **read before it is kept** (one this release cannot read is refused - upgrade first); it is stored
  as `DBABRAIN_KEY` (on a master also in `secrets/secret_text.json`, or the next deploy drops it) and
  **read back**. With no terminal it is refused unless the request says `"wait": true` (someone reads
  the output - `worker-run`). A key lasts **14 days** (dbabrain.dev's policy); `key-renew` is the same
  command. Request `{server, node, wait}`; answer `{ref, store, replaced, key, state}` - never the key
  itself. **`server` is required**:
  dbabrain.dev's address, an https origin (`https://host[:port]` - no path, query or credentials), with **no
  default** in the code; anything else is refused before anything is asked. The key carries the address it was
  issued for, signed (`srv` in its payload), and a key naming another address than `server` - or none - is
  refused and nothing is stored. `dbabrain mcp connect` links at the key's `srv` and nowhere else
  ([16](./16_mcp_app.md)).
- **`dbabrain key-status`** - the standing offline (signature, term - no grace) and, when the node holds a
  key, dbabrain.dev's answer (`GET /key/status`, the key as its own bearer, **at the address the key names** - its
  signed `srv`; a key without one is not asked about, `online.error` says why and names `key-request`) - **this
  call's alone, never kept** (the key only links the node, and the link itself asks dbabrain.dev, `POST
  /node/link/key`). A check that fails is said under `online.error` beside the offline standing. `{"online":
  false}` reads offline only. Answer `{standing, online, features, how_to_get}` - `features` is
  `{"mcp_link": true|false}`, the key's one door. **It says nothing of the node's certificate**: that, and
  dbabrain.dev's signed word on it (`dbbs1`), live in the node's runtime store (`mcp_node_registration`), which a
  `common.cli` command never reaches (R04) - the scheduler's watch keeps it (`db.node_certificate.keep_status_on`,
  [03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23)), and
  `dbabrain mcp register` / `connect` ask for it.
- Both need `DBABRAIN_SECRET_KEY`; both are configuration commands for R09 (`key-request` writes the encrypted
  store) and run on an empty root (`key-status`: `none`, and dbabrain.dev is not asked).
- **One account, one key**: asked for on the master, it reaches the worker in the secret union of a
  deploy. A key asked for on the worker as well replaces the master's on dbabrain.dev, and differs -
  the next deploy stops at `SecretMergeConflict`.

## Which build this is (`build-digest`)

A node states the build it runs to dbabrain.dev when it registers and at each status ask; dbabrain.dev
records it as stated, and it is compared afterwards with the published release of the stated version: `release`,
`changed` or `unknown_version` - **nothing is refused because of it**. `build-digest` is that measurement
by hand (`common/cli_build_digest.py`, the rule in `lib.build_digest`):

- **What is measured**: every file under the package folder `dbabrain/`, Python's `__pycache__` folders left out,
  each as `dbabrain/<path>\t<size>\t<sha256>` - the bytes as they are on disk (a line ending changed is another
  build) - sorted by the UTF-8 bytes of the path, after the line `dbabrain-build/1`; the digest is the SHA-256 of
  that text. The version is the tree's own `lib/version.py` `__version__`, read without importing it. A symbolic
  link anywhere is refused by name, never followed. The same text and digest are made from a published wheel by
  `lib.build_digest.wheel_files`; both are held to `tests/fixtures/build_digest_vector.json`.
- **Request** `{}` (the package this command runs from) or `{"package_dir": ..., "with_files": true}` (another tree:
  an unpacked wheel, an image's copy). **Answer** `{digest, version, file_count, package_dir[, files]}`.
- It reads nothing but the package's own files - no store, no configuration, no secret - so it answers the same on
  an empty root (R09).
- **What it does not prove**: a `.pyc` inside `__pycache__` is not measured (Python writes those itself), so a
  changed one beside an unchanged source is not seen; and the digest is what the node says of itself - a copy changed
  to state another digest states it. The record makes a change visible and costly to hide, not impossible
  ([security](./security.md#a-changed-build-and-the-data-key)).

## The AI assistant's key (`ai-key`, 0.39.0)

`dbabrain ai-key` - the assistant on the node's **own** Anthropic key. It stores the key in the
encrypted store and switches the assistant to it in `data/ai_assist.json` (`enabled: true`,
`api_key_ref` naming the key, `provider: anthropic`), so `dbabrain telegram ai-ask` answers on it at
once; the assistant still runs on the node's registration certificate (section above). Without a key
of the node's own it answers through dbabrain.dev, for the accounts dbabrain.dev names. Bare on a terminal it asks for the key (`getpass`, not echoed); a script pipes
`{"value": "<key>"}` to `dbabrain common ai-key -` - stdin only, as `secret-set`, listed in
`STDIN_ONLY_COMMANDS`.

- The ref is the request's `ref`, else the `api_key_ref` the file already names, else
  `AI_ASSIST_API_KEY` - and it is written into `api_key_ref`. The file's own ref is the assistant's:
  a new key replaces it (a rotated key). A ref the request names that holds another secret is
  refused unless `overwrite`.
- The key is stored first, then the file points at it: a switched-on assistant never names a key the
  store does not hold. A settings file that cannot be read is said and nothing is stored; a root with
  no file gets one at the shipped values; the file keeps its indent and every other field.
- A key that does not begin with `sk-ant-` is stored with a warning. `init`'s next steps give
  `key-request` and the registration first (step 2), then this command (step 3). Held by
  `tests/common/test_the_ai_key_is_stored_and_the_assistant_switched_on_in_one_command.py`.

## Storing one secret (`secret-set`)

`encrypt-secret` is the bulk path: it encrypts a whole plaintext `secrets/secret_text.json`.
`secret-set` is the single-entry path, with nothing written to disk in clear — the
store is decrypted, the ref added, and the whole of it re-encrypted with the same key
(`lib.secret_text.set_secret_text`, which `instance-add` uses for database passwords).

```bash
python -m dbabrain.common.cli secret-set TELEGRAM_BOT_TOKEN      # on a terminal: asks for the value, not shown
<what gives the request> | python -m dbabrain.common.cli secret-set -      # {"ref": "TELEGRAM_BOT_TOKEN", "value": "<token>"}
```

- **On a terminal the value is asked for.** The first secret of a node asks for the passphrase once more as well: whatever stands
  in `DBABRAIN_SECRET_KEY` becomes the passphrase of the store, and one typed wrong was found at the next shell. `ai-key`,
  `instance-add`, `remote-credential-add` and `key-request` ask the same, and `instance-add` asks for a login's password its request leaves out.
- **A request comes on stdin only**, as every command whose request has to carry a secret's value (rules R14). Still
  one JSON object, but inline JSON puts the secret in argv (readable by every process on the box) and
  `@file` is the plaintext this exists to avoid. Both are refused with the reason; the commands are
  listed and checked on their own in `tests/common/test_common_cli_json_contract.py` (`STDIN_ONLY_COMMANDS`).
- **The value is never echoed**, not in the answer and not in an error.
- **`overwrite`** is required to replace a ref holding a *different* value.
- **Read `plaintext_source` in the answer.** `encrypt-secret` *replaces* the store with the
  plaintext file, so if that file exists without this ref the next `encrypt-secret` drops it — and
  on a fresh node, whose scaffold holds no secrets, it drops every secret `instance-add` and
  `secret-set` stored. The warning says which case applies. **`also_plaintext: true`** writes both,
  for a master whose deploy regenerates the store from that file.
- **`encrypt-secret` refuses that**: a store holding a ref the plaintext file does
  not - put in by `instance-add`, `secret-set` or `key-request` - is refused with the refs named, and so
  is a store the passphrase does not open; `"force": true` replaces it anyway.

## Removing one secret (`secret-remove`, 0.40.0)

The twin of `secret-set`: one secret at a time, and the value must match
(`lib.secret_text.remove_secret_text`).

```powershell
'{"ref": "PROD_DB_PASSWORD", "value": "<the value it holds>"}' | python -m dbabrain.common.cli secret-remove -
```

- **One ref, named and proven by its value.** A store holding a different value under the ref is
  refused and nothing is written: a ref named by mistake, or a password rotated since, is never
  removed by its name alone. No list form. A ref in neither place is refused.
- **The plaintext source too.** Where `secrets/secret_text.json` exists (a master) it is held to the
  same value and the ref removed there as well - deploy regenerates the store from it, so a ref
  removed from the encrypted copy alone would come back at the next deploy. Both are checked, under
  both locks, before either is written.
- **Stdin only**, as `secret-set` (`STDIN_ONLY_COMMANDS`): the request carries the value. It is never
  echoed, in the answer or an error. Answers `{ref, removed, plaintext_removed, store}`.
- **Each node's store is its own.** Removing a ref on the master leaves the worker's; `deploy --merge`
  unions the secrets, so a ref still on the worker comes back with it - remove it there too.
- Refused through MCP like `secret-set` (`lib.mcp_tools.SECRET_VALUE_COMMANDS`). Held by
  `tests/common/test_a_secret_is_removed_only_by_its_value.py`.
- **Refused while a record names the ref**: a login, an entry or a setting in `data/`
  that still names it is said (file and path) and nothing is removed - step 3 of retiring a server.

## Sealing an SSH private key (`seal-ssh-key`, 1.0.0)

A private key lying unencrypted in `data/ssh_keys/` is open to any login on the host and to any copy
of the folder. Sealed, the key stays a file standard tools read, encrypted in OpenSSH's own format
(bcrypt KDF), with a random passphrase of its own in the encrypted secret store (`common.ssh_key_seal`).

```bash
python -m dbabrain.common.cli seal-ssh-key '{"key_file": "/app/tools/dbabrain/data/ssh_keys/repo.key", "passphrase_ref": "SSH_KEY_REPO"}'
python -m dbabrain.common.cli seal-ssh-key "@request.json"   # {"key_file", "passphrase_ref", "generate": true, "comment"}
```

- **In this order**, so a failure leaves the key as it was: read the key (a key already encrypted is
  refused), store a random passphrase under `passphrase_ref` and read it back (a ref holding another
  value is refused), encrypt and prove the result opens - the way `SSHClient.connect` opens it - to
  the same public key, then rename it over the old file (0600) and name the ref in
  **`passphrases.json`** beside the key (names only).
- **`generate: true`** makes a new ed25519 pair there, sealed, with its `.pub`; never over a file.
- **Every login finds the passphrase by the key**: `lib.data_sources.key_passphrase` reads
  `passphrases.json` in the key's folder and resolves the ref; `ssh_login`, `host_access`, the
  backup / restore / offload / prune host blocks and the metrics collector add **`key_passphrase`**
  beside `key_file`, and `common` carries it to paramiko (`open_ssh_client(passphrase=)`): `remote_exec`,
  `hostcmd`, `filecopy`, `cli_backup_copy`, `sqlcmd_run`, `docker_db`. No inventory record changes. A
  sealed key whose ref does not resolve fails naming the key and the ref.
- **The passphrase is never printed or returned.** Needs `DBABRAIN_SECRET_KEY`; `also_plaintext`
  writes the ref into `secrets/secret_text.json` too (a master). Each node's store is its own: a key
  sealed on the master needs the same ref and value on the worker (`secret-set` there) before its
  `data/ssh_keys/` is pushed.
- Held by `tests/common/test_a_sealed_ssh_key_opens_only_with_its_passphrase.py`.

## A tool root's files sealed one by one (`sealed-file`, 2.0.0)

The format and the command (`common.sealed_file`, rules in `lib.sealed_tree`); a worker opens the tree
into memory at unlock and writes through it
([03](./03_app_command_daemon.md#a-sealed-worker-its-files-in-memory-sealed-on-disk-200)).

```bash
python -m dbabrain.common.cli sealed-file '{"action": "init", "root": "/app/tools/dbabrain", "recovery_recipients": ["age1..."]}'
python -m dbabrain.common.cli sealed-file "@request.json"   # {"action": "seal" | "open" | "check", "root", "path", "source", "out"}
python -m dbabrain.common.cli sealed-file '{"action": "seal-tree", "root": "/app/tools/dbabrain"}'
python -m dbabrain.common.cli sealed-file '{"action": "seal-in-place", "root": "/app/tools/dbabrain", "max_bytes": 10000000000}'
```

- **One file, one sealed file**: `data/sql_commands.json` is kept as `sealed/data/sql_commands.json.age`
  - so a deploy of one file stays one file. Sealed: `config.json`, every file under `data/`,
  `assets/`, `runtime/instance_bundles/` and `runtime/evidence/`. **Never** the secret store
  (`data/encrypted_secret_text.json`), which the tree keeps as it is: the passphrase opens it, and it must
  open first.
- **The format**: `age` (X25519) for every recipient of the tree; inside, one JSON line - the format
  (`dbabrain-sealed-file/1`), the file's path in the tree, its SHA-256, size and mode - then the
  file's bytes, any bytes (a `.sql`, a `.py`, the `bin/` executable). Opening holds the bytes to
  the SHA-256 **and the path to the name it is opened under**: a sealed file copied to another name
  is refused, never read as that other file.
- **The tree's manifest**, `sealed/sealed_tree.json`, is public: the store ref of the tree's private
  identity (`WORKER_DATA_AGE_IDENTITY` unless `identity_ref` says), its public half, and **at least
  one recovery recipient** - the operator's offline key, as the certificate vault's
  ([`vault_file`](./14_lib.md)). A lost passphrase loses nothing: `age -d -i recovery.key`, then
  drop the first line.
- **`init`** makes the identity, stores it, reads it back, then writes the manifest - never over a
  manifest. A store that already holds the ref with no manifest there (a migration that stopped) keeps its
  identity, used again (`identity_reused: true`). **`seal`** needs the public halves only, no
  passphrase: a master seals for a worker it could not open for. **`open`** writes the clear file
  to `out` (default: its place in the root) with the mode it was sealed with; **`check`** opens
  without writing. Both take the identity from the store - through the worker's broker there.
  **`seal-tree`** seals every clear file of the root the tree keeps and opens each again against its
  SHA-256 - the clear files stay, for `control seal-worker` to move away; its answer is a count and
  one digest over every `sha256  path` line, never a name list or a file's content.
- **Sealed in place** - the folders too big for memory: every file of `runtime/reports/` and `runtime/sla/`, and
  every archived day of `logs/` (`<name>_YYYYMMDD.log`; the live `<name>.log` stays clear) keeps its name and
  place, and its bytes become one age file (`dbabrain-sealed-in-place/1` header line: path, mode, size),
  for the tree's recipients. Told by its first bytes (`age-encryption.org/v1`); mode, owner and mtime kept;
  streamed, so a log of gigabytes is never in memory. A copy under another name opens too
  (`report_archive` copies a page to its dated name). **`seal-in-place`** is the migration of what a
  worker held before its daemon sealed them (the daemon's pass does it after): public keys only,
  resumable (a sealed file is skipped), `max_bytes` for a run in parts; with the passphrase the first 20
  files sealed are opened again against their SHA-256. Every reader opens through
  `lib.sealed_tree.read_opened` - a clear file, any file on a master, reads as it is.
- **No file's content is in an answer** - its path, SHA-256 and size. Not an MCP tool
  (`lib.mcp_tools.NODE_ONLY_TOOLS`): over MCP it would put a worker's configuration back in clear
  wherever a request said.
- Held by `tests/lib/test_a_worker_file_is_sealed_one_by_one.py`.

## Retiring a server, one record at a time (`entry-remove`, `credential-remove`, `instance-remove`, `report-server-remove`, 0.41.0)

A server never used again comes off the report and off every JSON it is in by commands step by step,
never one command that cascades: the deepest child first, or the parent refuses (`common.config_retire`).

| Step | Command | Removes ONE |
| ---: | --- | --- |
| 1 | `entry-remove {"file", "match"}` | record of a list in a `data/*.json` - a backup / restore entry, a SQL target, a docker connection, a backup policy override - the one whose fields equal `match` |
| 2 | `credential-remove {"credential_name", "server_id"?}` | login of `users.json` (`server_id` names the group where several servers' logins share the name); the server's group goes with its last login; its `password_ref` is said and stays |
| 3 | `secret-remove` (stdin) | secret, by its ref and value |
| 4 | `instance-remove {"server_id"}` | server's record in `db_instances.json`, with every block inside it |
| 5 | `report-server-remove {"server_id", "inventory"?}` | row of the report's canonical inventory (add-only otherwise) - `data_dir`'s `database-inventory.json`, or the node's `runtime/reports/...`; refused while the register lists the server; answers `servers_left`, what the report keeps |

- **Refused while named.** Every `data/*.json` is walked; a value - or a key - equal to the record's
  name anywhere but inside the record is a pointer, and the refusal lists each (file, path, the record
  it is in) - the step to run before. The reference rules (`config_references.json`) are not the list:
  a retired server is named in more places than they know (a login group, a backup policy override, a
  docker connection). One pointer does not count: a login's own server naming it, which goes at step 4. Exact
  values only. A file that cannot be read stops every removal past it. Not
  walked: the secret store, the reference rules, `shared_config_objects*` and `*.example.json`; the
  report's inventory is step 5's, never a pointer for step 4.
- **A plan unless `"apply": true`.** Without it the answer is what would go; nothing is written.
- **The file as it was**: its indent and its line endings, less the record (a CRLF file stays CRLF).
- **What no step removes**: the store's history (metrics, backups, restores, the catalog) and any file
  on a host; the report's old pages and series files beside it are left - nothing links to them.
- Each works from its request alone (R09): `data_dir`, else this node's folder. Configuration changes
  are the master's: steps 1-4 on the master's `data/`, the changed files then deployed to the worker;
  step 5 also on the worker's `runtime/reports/database-inventory.json`.
- Held by `tests/common/test_a_server_is_retired_one_record_at_a_time_the_leaf_first.py`.

## Checking a secret still works (`secret_check`)

The read-only half of the pair. `rotate-password` changes a password; this proves one, and both
resolve a target the same way so an audit and a rotation cannot disagree about where a secret lives.

### "Cannot check this" must be a fact about the estate

An audit that reports a secret as untestable invites someone to delete it, so the burden is on this
module to look everywhere and to ask the right question. Resolution order:

0. `db_instances.json` — `sql_access.secret_ref` / `connect_ref` on a legacy-Oracle target. **First,
   ahead of the name heuristics**: a bridge secret matches the `ORACLE_BRIDGE` fragment and would
   stop there as `NOT_A_LOGIN`, which is true and useless — the instance that names the ref says
   which bridge, which login and which service, so it is provable. Config is evidence; a name is a
   guess;
1. `db_instances.json` — `default_credential_name` (a database login) or `cmd_access` (an OS login,
   which also states `method`, so the protocol is known rather than guessed);
2. `docker_db_connections.json` — carries the **published, non-default port** a container listens on.
   Skipping this source is how a working PostgreSQL secret gets probed on 5432,
   answers nothing, and is written up as unusable;
3. `restore_config.json` — `password_ref` / `sql_password_ref` in a restore's `source` / `target`
   (the old spellings `password_env` / `sql_password_env` are still found here, while a restore refuses them
   and `upgrade-config` writes the new names);
4. `users.json` `remote_credentials` — an OS account no instance references.

**Never the ref's own name.** A host read from a standard key name
(`ORACLE_203_0_113_121_1522_SYS`) is never tried: the command only reads, but it reads by sending the
secret, to whoever holds that address now. A ref nothing names answers `NO_TARGET`
with what to add, and a request that still says `allow_name_host: true` is refused, not ignored.
The one name still read is a web login's (Grafana, InfluxDB): no configuration file names such an
account, so its key is the only statement of where it lives.

When the method is not stated the protocol is **probed** — SSH 22, then WinRM 5985/5986 — because
asking an Ubuntu host over WinRM reports it unreachable when that is only the wrong question.

`server_ids` in the request keeps the check to the logins the inventory gives those servers: no other
server is signed in to, and a ref of another answers `NOT_OF_THESE_SERVERS`.

### Four statuses that used to be one word

| Status | Means | Follow-up |
| --- | --- | --- |
| `UNREACHABLE` | nothing answers on any management port | decommission the entry, or fix the network |
| `NO_MANAGEMENT_PORT` | host answers on RDP 3389 but neither SSH nor WinRM listens | enable WinRM, or accept it is administered interactively |
| `AUTH_FAILED` | the service rejected the credential | rotate it — this is the one that is actually broken |
| `NOT_A_LOGIN` | key material or a service token; there is no session to open | verify through the system that uses it |

A legacy-Oracle secret is the one kind that *is* verified through the system that uses it: the
check signs a token with it and runs `SELECT 1 FROM DUAL` over the target's own transport, so `OK`
means the bridge accepted the token and the login behind it. The verdict covers the **pair** —
token secret and database password — because the transport needs both and neither can be exercised
alone; `field` in the result says which of the two was under test. A bridge nobody started is
`UNREACHABLE` and says where to start it, never `AUTH_FAILED`: reading a bridge that is down as a
bad secret is how a good one gets rotated for nothing.

`NO_TARGET` is separate again: a config names the ref but carries no host — or, for Oracle, no
`service_name` is declared anywhere for that IP, which is reported in those words because a raw
`DPY-6005` sends the reader to the network instead of to `users.json`.

### Using it

```bash
python -m dbabrain.common.cli check-secret '{}' --key-base64 "<b64>"          # the whole store
python -m dbabrain.common.cli check-secret '{"match": "DBA_USER"}'            # one family
python -m dbabrain.common.cli check-secret '{"refs": ["MSSQL_192_0_2_248_DBA_USER"]}'
```

One attempt per secret, no retries, so a wrong stored password never walks an account into a
lockout policy.

---

## Rotating a login password (`password_rotation`)

Changing a database password touches two places that must agree: the server, and
`data/encrypted_secret_text.json`. Doing them separately is how a rotation goes wrong —
and it goes wrong quietly, surfacing hours later as a metric that stopped collecting.
This module does both, and records nothing it has not proven.

### The order, and why it is not negotiable

1. **Connect with the current password.** A target whose current password already fails is
   `SKIPPED`, never guessed at: `ALTER LOGIN ... OLD_PASSWORD` needs it, and a failure here means
   the store was already wrong — a fact worth reporting, not overwriting.
2. **Issue the engine's change statement.** These are DDL and every supported engine rejects a
   parameter marker in this position; SQL Server answers `Incorrect syntax near '@P1'`. So the
   statement is built with literals, and the quoting helpers double any embedded quote.
3. **Re-authenticate on a brand-new connection.** The session that issued the change stays
   authenticated afterwards, so re-running a query on it proves nothing about the new password.
4. **Only then** store the value - each password the moment it is verified, before the next ref is
   touched. A store that cannot be written rolls that change back; when the rollback fails too, the
   answer names the ref under `stranded` and its error begins `LOCKED OUT`: the database holds a
   password nobody has, to be reset on the server by hand.

If step 3 fails, the change is rolled back inline using the new password, which the process still
holds. That is the single window in which a host could be left with a password nothing recorded,
which is why the rollback is not optional and not deferred.

**A password SQL Server has expired.** Step 1 is refused with `18487` (expired) or
`18488` (must be changed): the server names the reason, so the stored password is the right one -
not the "store was already wrong" skip. No session exists for `ALTER LOGIN`, so the change *is* the
login: ODBC's `SQL_COPT_SS_OLDPWD` carries the old password and `PWD` the new one
(`sql_execution.open_sqlserver_odbc(old_password=...)`, never through pymssql, which has no such
login). Then step 3 and the store as always. There is no rollback - the old password is expired -
so a value the server took is **stored even when the verify fails**, and the result says `FAILED`
with why. A dry run answers `READY` with *the current password has expired*.

### A person says yes to the list first

A `match` picks its logins from the store at the moment it runs, and each is changed at once: whatever else signs in with one
of them - an application, a job, a linked server - is refused from then on. So a real run names every login with its server and
asks for a typed `yes` before the first is changed, through the gate `kill-spid` asks through ([the rules](#the-rules)). Nothing is
reached before the answer. Without it the command is refused (`error_kind` `refused`), and its `results` are the logins it would
have changed. `dry_run` is never asked.

What it costs is the row `rotate-password` of the node's `emergency_operations.json`: level 50, one answer, as shipped. A node whose own
file has no such row asks two; the second is the ref when the request picks one, and `<n> logins` when it picks several - read off
the list, so a request written when the `match` picked three is refused the day it picks five.

### The JSON input

```json
{"match": "DBA_USER_DBA", "dry_run": true}
```

| Field | Meaning |
| --- | --- |
| `refs` | list of `password_ref` names to rotate |
| `match` | regex matched against `password_ref` **names** — never values, so choosing a set never decrypts one |
| `dry_run` | connect and report `READY`, change nothing. Do this first. |
| `password_length` | generated length (default 28, minimum 12) |
| `passwords` | `{password_ref: value}` when an external policy dictates the value |
| `host_overrides` | `{password_ref: ip}` to pin which node of a clustered instance to use |
| `allow_name_host` | **removed**: a request carrying `true` is refused. A ref no `db_instance` uses is refused too, with what to add - a password is changed only where the inventory says the login lives, never on a host taken from the ref's name. |
| `timeout_seconds` | connect timeout (default 10) |
| `confirm` | needed by a real run: `true` is asked at the terminal, `"yes"` is a person's answer carried in the request |
| `confirm_target` | the second answer, where the node asks two |
| `assume_yes` | `true` with `confirm`: unattended, and recorded as such |
| `reason` | why; shown above the question |
| `plaintext_store` | the plaintext source written beside the encrypted store when it exists (default `secrets/secret_text.json`) |

**Which store it reads**: `--config X` reads `X`'s own `data/`, and an
`X` that cannot be read is refused - nothing done, never another root's passwords rotated. With no
`--config`, the node's own data dir (`DBABRAIN_HOME` / `DBABRAIN_DATA_DIR`). The same holds for
`check-secret`, `check-secret-literals` and `check-identifiers`.

Statuses: `SUCCESS` · `READY` (dry run) · `SKIPPED` (not attempted, with the reason) ·
`FAILED` (attempted, nothing kept). The answer counts the passwords it stored (`stored`) and says who allowed it
(`authorization`). Passwords never appear in the output, the logs, or the results.

### Why every target gets its own password

Reusing one new value across an estate rebuilds the weakness a rotation usually exists to remove:
with a shared password a leak anywhere is a leak everywhere, and the blast radius of the next
incident is the whole estate rather than one host. The generator draws from an alphabet with no
quote, semicolon, backslash or brace — the characters that turn a password into a truncated
connection string or a syntax error weeks later, on one unlucky draw.

### Both stores, or the next deploy undoes it

Each password is written into the encrypted store **and**, where it exists, the plaintext source
(`plaintext_store`). The deploy regenerates the store from the plaintext, so updating only the
encrypted file is silently reverted the next time anyone deploys.

### Using it

```bash
# always dry-run first: proves reachability and that the stored password still works
python -m dbabrain.common.cli rotate-password '{"match": "DBA_USER_DBA", "dry_run": true}' --key-base64 "<b64>"

# then rotate: it lists the logins and asks for a typed yes
python -m dbabrain.common.cli rotate-password '{"match": "DBA_USER_DBA", "confirm": true, "reason": "quarterly rotation"}' --key-base64 "<b64>"

```

After rotating, **deploy without `--merge`** (master -> worker is the default; `--no-merge-worker`
is a no-op kept for old runbook lines): `--merge` unions the worker's secrets first, and a rotated
ref then differs on the two sides - the deploy stops at `SecretMergeConflict`.

---

## Publishing real pages safely (`showcase`)

`build-showcase` copies the published HTML reports into a folder with every identifier this estate
owns replaced by a stable fake one. The folder (`examples/showcase/`) is served at
[dbabrain.dev/reports/](https://dbabrain.dev/reports/). The reports are the best documentation
dbabrain has - real fleets, real fragmentation, real verdicts, over real days - and every page names
its operator.

Three properties, in the order they matter:

1. **The terms are not guessed.** Addresses, `server_id`s, credentials and people come from
   `identifier_scan.collect_identifiers`, which reads the operator's own inventory and knows all
   three spellings of an address. **The names of a user's objects** - procedures, functions, views, triggers, tables, columns,
   indexes, constraints, jobs, certificates, tablespaces, linked servers, locks, a company's own services, the folders
   backups are kept in - no configuration holds, and they are the more revealing half: a
   table called `OvertimeByWorker` says more about a customer than an IP does. `showcase_names` reads them off the capture as
   data: from the field that has one (a statement's object, a job, an index item, a linked server's sample, the `table=` of a
   message, the *Index* column of a page's table); from SQL text read as SQL, where what follows `FROM` is a table and what
   follows `EXEC` a procedure, in a field or at the end of a message; and by their form where they stand in prose (`usp_`, `PK_`, and `sp_`, `xp_`, `fn_` where the
   name is not one of SQL Server's own, which is asked of the product's list, `lib.sqlserver_objects`). A comment written for people goes whole, whoever signed it, and a value of one word
   (`WHEN 'Northwind'`) is replaced between its quotes. A name cut by a
   field's width is replaced by as much of the made-up name of the one it was cut from. No made-up name is a real one, and no two
   procedures or jobs share one. Two numbers go with them, because they lead to their owner: a certificate's thumbprint, which the
   public logs of certificates answer with its domain, and the number of a Windows domain inside each account's SID. **A name of
   three letters stays** (`MIN_LENGTH`): it is an abbreviation to the scrub as it is to the checker. Read from the page rather than the store because **`common` may not import `db`**.

   The vocabulary is learnt in **one pass over every page, then applied to all of them**. A table
   that first appears on day three has to be mapped on day one's page too, or one object is two
   fake names across the window and the set stops being a record of one estate.
2. **Only what the scanner would act on.** A configured value at `review` confidence - an ordinary
   word that happens to be a database name - is left alone, exactly where `identifier_scan` draws
   that line: without it a database called `inventory` renames `database-inventory-report.html`, and
   the scrub rewrites the product's own vocabulary. The values left alone are listed in the result as
   `left_as_ordinary_words`, so the judgement can be checked rather than taken.
3. **It certifies itself, and a failure deletes what was written.** The pages are written into `<output>.unfinished` and moved
   into the output once they are read clean, so a build that is refused or stopped leaves the output as it was; the next
   build clears what a stopped one left aside. `check-identifiers` is run over the
   written folder, with `unrecognised_addresses` counted as failures too - a report page carries
   addresses the collectors found on the wire that no configuration ever named. Then the names read off the capture are looked
   for in what was written, and beside them every name of a known form that the capture has too, whether or not it was
   learned: a place of the pages nobody thought of fails the build. A name of one plain word (`Machine`) is replaced and not looked
   for: it identifies nobody. Any finding removes the folder and fails the command: a partially scrubbed page is the one that
   gets published. `names_by_kind` in the result says how many names were read, by kind.

**A page's value is read as JSON before it is read as a name.** The identity fields (`login`,
`owner`, ...) are cut out of the page's text, where `<` and `>` are `\u003c` / `\u003e`. Read raw, the
backslash of `"\u003cnot-provided\u003e"` passes for the separator of `DOMAIN\login` and `u003e` is
learnt as a credential. Each value is decoded first (`showcase._json_string`), and a `<placeholder>`
is not a name at all.

**A SQL Server on Developer is shown as Enterprise.** The estate's licensing is not the
product's to publish. `showcase.present_editions` restates every
edition of `EDITION_SWAPS` (`Enterprise Developer Edition`, `Developer Edition` -> `Enterprise Edition`) and the
inventory's short label (`SQL Server · Dev` -> `Ent`), and drops the finding that edition raised - from
`editionFinding`, from the `findings` list and from the `wrong_edition` card, whose count and tags follow, the card
removed when no server is left on it - because the sentence would otherwise contradict its own first words. A finding
on an edition it does not restate (Express) stays. The product's own prose about editions ("Resource Governor, which
counts it on Enterprise and Developer") is left as it is.

The replacement is stable and shaped (`dbabrain.lib.pseudonym`), which is what makes the output worth
having: one machine is the same fake machine on every page and on every day, so a reader can follow
it from the inventory to its metrics page to its index report. Nothing reversible is written - no
mapping file, no key. A table that turned the showcase back into the estate would *be* the estate.

```bash
python -m dbabrain.common.cli build-showcase "@data/showcase.json"
```

A build of a hundred pages takes many minutes. It says where it is on stderr, a line at a time and never a page's name;
the answer alone is on stdout.

Run it **on the node that serves the pages**, after the daily archive has built up the window you
want - the source is `runtime/reports`, where `report_archive` has been writing one dated copy per
day. A showcase of one day is a screenshot. Working from a copy of those files taken off the node
is the same thing; where the node is comes from `report_base_url`, which the estate already states
(`data/reports_config.json`, or derived from `config.json` -> `worker[].host`), never from an
address typed into a command.

### The names the output carries (`stamp`)

`stamp` is on by default and rewrites the file name twice:

* **through the mapping**, because `index-usage_<server_id>.html` is a whole `server_id` in a path -
  scrubbing the contents and leaving the folder listing naming the estate is not a scrub;
* **into UTC**, from the moment the page itself states. The node writes `20260825_sla.html` in its
  own display zone, so the same page copied by two operators is filed under two different days and
  neither name says which clock it is on. The banner carries the offset
  (`page_banner.snapshot_stamp` reads back what `render` wrote), so the name can state it once and
  be read the same way everywhere: `20260825T1632Z_sla.html`.

A page with **no** banner keeps the name its node gave it, and is listed in the result under
`kept_node_naming`. Stamping it with the moment it was *copied* would state something the page never
said - and would not even distinguish, because a window of such pages would collapse onto one name.

Renaming breaks every link the pages ship with, so the sibling links are repointed at the files
that are actually in the folder: same day where the window holds it, otherwise the newest copy at or
before that page's day - never forward. A `?date=` query is dropped, because it is answered by a
running web host reading its archive and a folder of files has no host to ask.

### Where a shipped showcase lives, and what it costs to keep it honest

The output goes to `runtime/showcase` and **not** to `examples/`, which ships: a scrubber that fails
has to fail somewhere that cannot be published. Copying the certified folder into
`examples/showcase/` is a separate, deliberate move: whatever is in `examples/` is what the world gets.

What a first run on real pages will hit, and why each refusal is the feature:

* **`unrecognised_addresses`.** A report carries addresses the collectors found *on the wire* - a
  listener, a replica, a link target, a gateway - which no configuration names, so the mapping
  cannot learn them and the certifier refuses. Each one goes into `extra_terms` by hand, with its
  kind.
* **Names the page shapes cannot reach.** A term the operator writes into `extra_terms` is rewritten
  **wherever it appears**, including inside a longer name - unlike an ordinary term, which is
  matched as a whole name exactly as `identifier_scan` searches for one. They are being named by
  hand precisely because they are buried: a login inside `sqlserver_<address>_MSSQLSERVER_<login>`,
  an organisation label inside every `server_id` a page builds for itself - `_` and `-` are word
  characters, so a certification passes over both. Inside a word the pages themselves print it stays: a database called
  `Store` does not rename *stored*, nor a host called `ACT` *contact*. The word is the whole run of letters, and one of
  `page_code_words` below; joined to anything else - `Store_FULL`, `StoreProd`, `storeadmin` - the name is replaced. The
  words left whole are in the result as `left_inside_words`. Three or four letters in the middle of a word are letters of it:
  a customer called `VENT` does not stand in `OpenInventory`.
* **Ordinary words that are this estate's database names.** `check-identifiers` puts those at
  `review` confidence and the scrub leaves them, which is right for the product's own vocabulary
  (`inventory`, `Export`, `ReportServer`, `DWQueue`) and wrong for a customer's (`SALESDB`,
  `Scanpack`). They are listed in the result as `left_as_ordinary_words`: **read that list**, and
  move the ones that are theirs into `extra_terms`. Nothing can make this call automatically.

### A page is not only its HTML

`server-metrics.html` is one page listing every server and one `fetch` per server against
`server-metrics_<slug>.json`. Copy only the HTML and every chart is empty. So `.json` is copied and scrubbed
beside the pages, under the name its page asks for (put through the mapping, because the slug is a
`server_id`) and **never stamped** - a page fetches an exact name, and a stamp there is a 404.

### The page's own code is not the operator's data

The same words appear on both sides. A customer table called `Color` would turn every `color:`
in the stylesheet into a fake name; a table called `file` would rename the `{"file": …}` key the
picker reads. Neither is visible to any scanner. So the rewrite is regional:

| Region | Rewritten |
| --- | --- |
| `<style>` | never - a stylesheet is generated by this tool and holds nothing of anyone's |
| `<script>` | **string literals only**, and not one followed by `:` - a property name is code. A template literal's `${…}` holes are code too |
| `.json` data | the same rule, keys included: they are read by the page as `server.file` |
| text between tags | fully |
| a tag's name, an attribute's name | never |
| `href`, `src`, `title`, `alt`, `value`, `label`, `placeholder`, `aria-label`, `download`, `data-*` | fully - a link to a page named after a server, a tooltip carrying a reading |
| every other attribute value (`class`, `id`, `style`, `charset`, `content` ...) | only a term carrying an address and a term named by hand: `id="inst-<server_id>"` is the estate's, `class="area"` is not |

The class names a page builds inside its own script strings are out of the markup rule's reach, so
**a name the pages' own stylesheet selects is not mapped at all**: a word a `<style>` selector uses
is the product's by construction. It is listed under `left_as_ordinary_words`. The UI kit's
block (`lib.page_kit`, Tabler's rules) is not read for this: its class names are Tabler's words, not
the pages', and many are ordinary ones (`alert`, `card`, `container`) a customer table may be called.

**Nor is a plain word the code that writes the pages prints** (`page_code_words`: the string
constants of `reports`, `sla`, `webhost` and `lib/page_style.py`, docstrings left out, and their
templates): the page's own prose comes first, or a table called `Item` turns "78 item(s)" into
"78 BillingArchive(s)". So a customer
table called `Machine` is shown as `Machine`, while `ShiftRoster` - a name built from several words
- is still replaced, and a term in `extra_terms` is always replaced. Read off the package at run
time, so it follows the pages as they change rather than one estate's collisions.

**Nor a plain word the host's operating system names its own things with**: the
words in the `item` of the pages' `OS_*` metrics - an interface, a service, a process, a volume -
`OS_INFO` left out, since it states the host's own name. A table called `Adapter` would otherwise
rename the network interface *VMware Network Adapter VMnet8*. Only a database
object's name (table, schema, index) is left for this reason: a Windows service is named after its
instance - *SQL Server (PAYROLL)* - and an instance, a host or a login is still replaced wherever it
stands.

Finding the literals needs a scanner rather than a regex, and it is in `_js_string_spans`. Four
things break a naive one: escapes; comments (an apostrophe in
`/* don't */`); regular-expression literals (`.replace(/[&<>"']/g, …)` holds one of each quote, and
an alternation over the quote characters loses its place there and leaves everything after it
untouched); and **template literals**, where `${…}` is not text but an expression.

A template literal is text with holes in it; the holes are program - ``${esc(err.message)}`` must
not become ``${esc(err.AssetStatus)}`` - and a string inside a hole is data again.

`PRODUCT_WORDS` closes the last of it from the other side: the words dbabrain itself prints into a
page (`report`, `inventory`, `usage`, `status`, `history`…) are kept, whatever an estate calls its
own objects. Without it a schema called `reports` retitles the landing page. The cost is stated where the list is: a customer object with one of those
names ships unscrubbed, which is exactly the line `identifier_scan` draws at `review` confidence.

Two things the scrub learns from the page itself:

* **the dotted item.** A report renders an object as `<td>DB.schema.table.index</td>`, not in the
  `db\schema.table.index` shape the store writes, and both are read. It is anchored to an element's whole content, because
  matched loosely it reads the page's own `chart.data.datasets.length` as an object.
* **`login=` and `host=`** out of a collector message and out of the error text a failed connection
  hands back, which is how a DBA's own account name reaches a page. **`client_ip=`**
  too, as an address: the blocking and lock-holder collectors write the address a
  session connected from, which no configuration names.

Volume is why `Mapping.apply` makes **one pass over the text rather than one per term**: an
estate's index report names tens of thousands of objects, and neither a scan per object nor one
alternation of that many branches finishes (`re` walks alternatives linearly). A name is matched as a
token and looked up in a dict; only what carries an address, or what the operator named by hand,
needs the substring pass.

## Copying a schema between instances (`schema_copy`)

Reproduce SQL Server schema `X` from one instance on another.

```bash
python -m dbabrain.common.cli copy-schema '{
  "source":      {"target": "SRC-SERVER-ID", "connection": {...},
                  "database_name": "APPDB_TEST", "schema": "schedule"},
  "destination": {"target": "DST-SERVER-ID", "connection": {...},
                  "database_name": "APPDB_PROD", "schema": "schedule"},
  "assert_dest_instance": "APPHOST\INSTANCE",
  "exclude_tables": ["rowLock", "*Staging"],
  "with_data": ["sql", "sql_version", "Holiday"],
  "exclude_modules": ["usp_tmp_*"],
  "plan": true
}'
```

**`plan` is the default posture, not a flag you remember to add.** It reports counts, the ordered
statements and what it will *not* carry, and writes nothing. `"plan": false` applies.

**Nine phases, in dependency order**, each idempotent:

| # | Phase | Why here |
| :-: | --- | --- |
| 1 | `partitions` | A partition scheme has to exist before a table can sit on it |
| 2 | `change_tracking_database` | `ALTER DATABASE ... SET CHANGE_TRACKING` precedes any per-table setting |
| 3 | `tables` | `IF OBJECT_ID(...) IS NULL`, so a resumed run skips what exists |
| 4 | `change_tracking_tables` | Per table, and **before modules**: a procedure referencing `CHANGETABLE` on a table without tracking fails with **Msg 22105**, mid-deploy |
| 5 | `indexes` | |
| 6 | `checks` | |
| 7 | `data` | Per table in `with_data`, one that has rows already is left alone; a table's rows are one transaction |
| 8 | `modules` | Re-tried in passes: views over views and functions used by functions resolve at create time, so one ordered pass is not enough. Each pass must reduce the failure count or the loop stops |
| 9 | `foreign_keys` | **After data**, so load order cannot violate them |

After phase 8, **what failed before the modules is tried once more**: a table whose default or computed
column calls a function of the schema cannot be made before that function is, nor what stands on that table. A
step still failing then is reported once, with its last error. Rows are tried again only for a table made just
then.

**A run that stops is taken up by running it again.** Every phase is written to be re-runnable —
`IF OBJECT_ID(...) IS NULL`, `IF NOT EXISTS`, `CREATE OR ALTER` — so nothing is repaired first. What a stopped run leaves:

- **On the destination**, every object made so far, each whole; and of the rows, every table that was finished. The
  table being loaded is empty again: its rows are one transaction, taken back by the server when the session ends (so
  a large table needs that much log or undo space). A MySQL table whose engine has no transactions (MyISAM) keeps
  what was written: empty it before the next run, which passes over a table that has rows. On Oracle an `ALWAYS`
  identity of that table is left `BY DEFAULT` until the next run has loaded it.
- **No lock.** It belongs to the session. A session the server has not noticed is gone holds it a while longer: the
  next run waits `lock_timeout_seconds` and then says so.
- **Nothing on this node**: the command writes no file. A process that is killed answers nothing; what it did stands on
  stderr, phase by phase and table by table.
- **When it was not killed, the answer**: `applied.phases` says how many steps of each phase were done,
  `applied.data` which tables were loaded, `applied.errors` each step that failed - also when the connection was lost
  and the two sides can no longer be compared, which is then one of the errors.

A second run alters what is there only where the engine can: SQL Server refuses to alter a function that a check or a
computed column names, and it is left as it is, said in `applied.phases.modules.notes`. A table that is there is never
altered, so one made without something (below) stays without it.

**Two guards:**

- **`sp_getapplock` around the whole operation.** The "destination already has rows" check is
  read-then-write and does not stop a second applier. (Oracle without `EXECUTE` on `DBMS_LOCK` holds no lock, and
  `destination.warning` says so.)
- **`assert_dest_instance`.** `DB_NAME()` is not an address — the same database name exists on
  several instances. The request may demand a specific `SERVERPROPERTY('ServerName')` and abort
  otherwise.

**What the source wrote is copied, not run.** The copy runs as a stored login at both ends, commonly an
administrator, over names and code other people chose:

- **Every name is a name.** A column's type is the engine's own or `[schema].[type]`. A type of the schema
  copied is looked for in the destination's schema, one of another schema in its own; `copy-schema` makes
  neither, so make them there first (`unsupported` lists them).
- **The engine's catalog is read by its own names**: `pg_catalog` alone on PostgreSQL, `SYS.` on Oracle. A schema that
  holds a function called `quote_ident`, or a package `DBMS_METADATA`, does not answer for the server.
- **A routine that runs with its owner's rights would run with those of the login that made the copy**, its
  owner on the destination, for whoever may use the schema. So on SQL Server a module with `EXECUTE AS` - the
  owner, its author, a user it names - is made `EXECUTE AS CALLER`, or left out when its text does not say for
  certain where the clause stands; on PostgreSQL a `SECURITY DEFINER` function
  or procedure is made `SECURITY INVOKER`; on MySQL a view and a routine are made `SQL SECURITY INVOKER`, and a
  trigger, which always runs as its definer, is left out. The plan's `notes` name each one.
  `keep_definer_rights: true` copies them as they are, and the notes say that instead.

**Code of the source that a row would run is not run.** An index, a check, a generated column, a partition key or a row
policy may call a function of the schema, and a trigger is one. The server runs it when a row is written, an index is
built or a constraint checked, as whoever asks or as the table's owner - for a copy, its own login. Loading the rows
first only moves the moment: an index built over them, a check added over them, calls the function for each. So, on
every engine:

- what can be made without running it is made last and not asked about the rows: **a trigger**, and **a check**, `NOT VALID`
  on PostgreSQL, `WITH NOCHECK` on SQL Server. From then on it runs as whoever writes. To ask it about the rows copied:
  `VALIDATE CONSTRAINT`, `WITH CHECK CHECK CONSTRAINT`;
- what cannot be made, or read, without running it is **left out**;
- **a table is not loaded when what stands on the destination already would run**: on a second run the triggers and the
  checks of the first stand there. It is an error that names them, and the rest of the copy goes on.

| Engine | Where a function can be, and whom it runs as | Without `run_source_code` |
| --- | --- | --- |
| SQL Server | A check, as the caller: one that calls `xp_cmdshell` does it as a sysadmin. A security policy's filter, as whoever reads or counts. Not a computed column: the copy reads none, and one that is persisted or indexed takes only a function the server found deterministic, which one with a side effect is not. No trigger is copied; one that stands on the destination is its own, and fires | the check last, `WITH NOCHECK`; the rows of a filtered table left out |
| PostgreSQL | A check, a generated column and a partition key, as the writer; an index and an exclusion constraint, as the table's owner, when built and at every row; a row level security policy, as the reader. **An index, statistics or a partition key also when the table is only read or counted**: a call on constants, and what stands inside a SQL function, is worked out while the statement is planned | the check last, `NOT VALID`; the index and the exclusion constraint left out; the generated column an ordinary one with the source's values; the partitioned table left out with its partitions; the rows left out where reading them would run it |
| MySQL | Only a trigger, as its definer (`keep_definer_rights` above) | it is made after the rows |
| Oracle | An index and a trigger, as their owner - the destination's schema, not the login, unless the copy goes into the login's own schema. A virtual column's function made `AUTHID CURRENT_USER`: Oracle's manual does not say whom it runs as. On Oracle 23 it ran as the table's owner; no other version was tried, so it is taken for the writer | in the login's own schema, an index that calls a function left out; the rows of a table with such a virtual column left out |

A default needs no care on any engine: the copy states every value itself, so no server works one out. On PostgreSQL a function is the server's own when
it is the catalog's, or an extension's that a superuser owns, and is not volatile - a check may call `lo_export`, which
writes a file.

**On SQL Server the plan says as well** what it does not carry as it is: a `rowversion`, which each row has anew; a module whose text names
the source's schema, with how often - its own name is written for the destination's schema, its body is not; and a login that may not see
security policies, from which one may hide rows. A check or a foreign key disabled on the source is disabled on the copy.

The plan's `notes` name each one, with the function; the command's one line lists what was left out. **`run_source_code: true`**
copies them as they are and lets the server run them, and the notes say what runs. It is a separate consent from
`keep_definer_rights`, which is about whom a routine runs as once the copy is done. To copy from a schema whose owner you
do not trust, give both sides a login that is no administrator all the same.

**Data moves through the client**, batched `executemany` with `IDENTITY_INSERT` per table. The
obvious implementation, `INSERT ... SELECT FROM [OtherDb].[schema].[table]`, only works when both
databases share an instance.

**What it will not carry, it says.** `report_unsupported` (on by default) lists the features
catalogue-based scripting silently drops — partitioning, change tracking, filegroups, compression,
temporal tables, extended properties, permissions. Naming them is worth as much as copying the
rest.

### The other engines (`schema_copy_engines`)

The same request, the same nine phases in the same order, the same answer and **plan by default**
(a plan reads only the source); source and destination of one engine. Each engine's catalog is read
over the driver - never `pg_dump`, which would have to exist in the server's version wherever
dbabrain runs, and could not rename the schema. A phase with no counterpart is a note in the plan,
and the SQL Server-only fields (`map_filegroups`, `partition_boundaries`) say they were not read.

**PostgreSQL.** The source is read with `pg_catalog` alone as the `search_path`. A definition is rendered with the
source's schema in the path, set inside the statement that renders it, once its own names are bound: the
catalog then writes that schema's names unqualified, and the destination runs every statement with its own
schema as `search_path`. `tables`: enum types, standalone and serial sequences (`OWNED BY` after the
tables), the tables from `pg_attribute` (defaults, collations, identity, stored and virtual generated columns,
`UNLOGGED`, `WITH (...)`), a partitioned table before its partitions (`PARTITION BY`, `PARTITION OF`
- `partitions` has no separate objects), then primary key, unique and exclusion constraints;
`indexes` from `pg_get_indexdef`; `checks`; `data` for `with_data` (never through a partitioned
parent; an always-identity column loaded `OVERRIDING SYSTEM VALUE`, every identity and serial
sequence set past the rows); `modules` - functions and procedures (`pg_get_functiondef`), views,
materialized views (`WITH NO DATA`, said), triggers; `foreign_keys`. Two things to know:
`pg_get_indexdef` and `pg_get_triggerdef` **qualify the table whatever the search_path** - the one
`ON <schema>.` is made the destination's; and **`ON ONLY` builds a partitioned parent's index and
none of its partitions'** - each partition's index is created and `ATTACH`ed, as `pg_dump` does. A
function's own name moves to the destination; a schema written in its body is text and is copied
as written - the plan says which. Not carried, listed: row level security policies, rules, types
other than enums, aggregates, indexes of materialized views, grants and owners. An object already
there is counted `already_there`, not failed, so a re-run resumes. The lock is
`pg_try_advisory_lock(hashtext(<lock name>))`; `assert_dest_instance` is matched against
`cluster_name`, or the server's address and port.

**MySQL.** A schema is a database: `schema` names the one copied (created
`CHARACTER SET`/`COLLATE` as the source's), `database_name` the one the login connects to - it must
exist, the copy may not yet; no `schema` copies `database_name` itself. Definitions are MySQL's own
`SHOW CREATE`: a table with its indexes, checks, `AUTO_INCREMENT` and `PARTITION BY` (so `partitions`,
`indexes` and `checks` have no steps of their own, said), its foreign keys moved to `foreign_keys`;
views, procedures and functions with their `DEFINER` left out, because the source's may not exist on the
destination (`copy-instance-metadata` carries accounts), and with their caller's rights; triggers with
`keep_definer_rights`. MySQL's canonical view text names its database on every column: that name becomes
the destination's; a routine body is as written, and one naming the source database is said.
Generated columns are left out of the rows - a column with an expression for a default, such as `CURRENT_TIMESTAMP`, is not
one and keeps its value; an `AUTO_INCREMENT` moves past the rows by itself.
Events are jobs and are not copied (listed, so none runs twice). The lock is `GET_LOCK`;
`assert_dest_instance` is matched against `@@hostname`.

**Oracle.** A schema is a user: `schema` names it (upper-cased unless written `"Quoted"`),
`database_name` is the service the login connects to - the login needs the `CREATE ANY` privileges
a DBA has, since it builds in another user's schema. A destination user that does not exist is
created `NO AUTHENTICATION` (it owns objects and never logs in) with a quota on the database's
default tablespace. Definitions are `DBMS_METADATA.GET_DDL` with `EMIT_SCHEMA`, `SEGMENT_ATTRIBUTES`,
`TABLESPACE`, `STORAGE` and `REF_CONSTRAINTS` off, run on the destination under
`ALTER SESSION SET CURRENT_SCHEMA`: sequences and tables (with their primary key, unique and check
constraints and partitioning - so `partitions` and `checks` have no steps of their own, said), the
indexes that no constraint made, synonyms, packages (spec and body), functions, procedures, views
(`FORCE`), triggers (one disabled on the source is disabled after it is made), foreign keys last
(`REF_CONSTRAINT`). A synonym into the source schema points into the copy; any other text naming the
source schema is copied as written, and said. After the modules, `DBMS_UTILITY.COMPILE_SCHEMA`
recompiles what is invalid, and an index that Oracle disabled because a second run made its function again is
enabled. Rows skip virtual columns and carry LOB values; an `ALWAYS` identity is
`BY DEFAULT` while they go in, then restarted past them (`START WITH LIMIT VALUE`) and made `ALWAYS`
again. Object types, materialized views, scheduler jobs, database links and `DBMS_RLS` policies are listed, not copied;
grants follow `copy-instance-metadata`. The lock is `DBMS_LOCK` (without `EXECUTE` on it, the copy
runs unlocked, and says so); `assert_dest_instance` is matched against host/instance/container.

---

## CLI

The shared layer has its own entrypoint, like every app: `python -m dbabrain.common.cli`.
It is a thin facade — logic stays in the common modules it fronts.

**The shared config objects, answerable from outside Python** (`cli_config_objects.py`):

| Command | Answers | Reads |
| --- | --- | --- |
| `describe-object` | what a field of a shared object or an edited record means, and what it accepts | `data/shared_config_objects.json` |
| `due-check` | would this `time_window` run now, and if not why not | nothing — it evaluates the request |
| `check-objects` | does this node's own `data/*.json` obey the reference | that file, and every file it names |
| `check-references` | which pointer between two config files lands nowhere | `data/config_references.json`, and every file it names |
| `upgrade-config` | after `pip install --upgrade`: every config migration this version carries, in order, each one idempotent. A plan unless `dry_run: false`; each written file is copied to `runtime/config_upgrade/<stamp>/` first; `steps` runs only the ones named (an unknown name is refused with the list), `data_dir` another root. The steps: `reference-files` (the shipped reference files, replaced when they say something else - compared as documents), `package-rename`, `field-names`, `restore-machine-ids`, `earlier-defaults` (a default the code no longer has is written into the record that had been running on it), `telegram-active`, `inventory-into-reports`, `moved-commands`, `console-apps`, `unread-report-keys`, `retired-alerts`, `one-place`, `backup-level`, `stated-integrity`, `stated-ai-assist`, `retention-per-type`, `stated-mcp-tools` (2.7: `unsigned_tools`, `signed_call_seconds`, `notice_level`; 2.9: `store_admin_only`), `report-texts`, `menu-descriptions`, `sla-database-scope`, `sla-tiers`, `store-reads`, `metric-inputs`, `reports-async`, `smb-entries`, `instance-facts`, `job-runs-archive`, `notify-warning`, and 2.7's `stated-sql-target-login` (every SQL target states its `credential_name`, written as the instance default it ran with), `scheduler-lease` (the `scheduler_lease` block of `store_config.json`; `on_standby` and `beside_another_node` on every app command), `batch-workers` (`batch_workers`, `batch_worker_max_batches`, `batch_worker_leave_seconds`, `collect_process_seconds` in the metrics' `collection` block), `backup-evidence` (what a backup verdict may rest on, in `backup_policy.json`) 2.8's `table-file-limit` (`max_unpacked_mb` on the bot command that loads a file into a table) and 2.9's `console-levels` (each of the console's five levels in `webhost_config.json`, at what it ran on), `store-admin-only` (`store_admin_only` on the bot commands that run SQL of the sender's own), `pending-level-limit` (`pending_level_seconds` of `telegram_config.json`, as shipped), `service-leave` (`service_leave_seconds` of the scheduler's lease, at the 5 a daemon went by) `stored-result` (`stored_result.max_bytes` of `sql_targets.json`, at the shipped 131072) and `metric-results-archive` (`metric_results_archive_after_seconds` of `store_config.json`, at the 30 days a collection went by). `upgrade-config --help` says what each one writes. What a node states is kept. Where it states what an earlier version shipped and this one ships another value (`reports-async`, `backup-evidence`), the answer says both under `offers` and writes nothing of it: name the step in `steps` to take the shipped one. A file of `data/` that is no readable JSON stops the run before anything is written, by its name. A record whose two spellings disagree, or a value only the operator can choose, is a conflict: its file is not written, the answer names the record and the exit code is 1. After a write, `check-objects` and `check-references` run and their counts are in the answer | the reference this version ships, and every file it names |
| `standardize-field-names` | moves `data/*.json` to the standard field names, and `config_catalog.json`'s `label_field` / `key_fields` with them (`file`: only that file of `data/`); a plan unless `dry_run: false` | the reference's `used_in`, and every file it names with its `.example.json` |

`due-check` calls `dbabrain.lib.time_window.explain_due` — **the same function the schedulers call** —
so its explanation cannot disagree with the behaviour. It is not how the daemon checks due-ness: the
daemon sweeps once a second and metrics evaluate a verdict per target per metric, so the rule is
imported there. A subprocess per verdict would cost more than the work it schedules, which is the
`lib` / `common` split in one sentence. `check-objects` exits 1 when it finds a violation, so it can
stand in a gate.

**`fallback` violations - the no-fallback rule** (rules R50). An active
record that leaves a which-thing fact to a default is a violation, with the field to add: an
instance reaching its host with no `platform` (it was guessed from `os` or the transport), an
SSH `cmd_access` with no `auth_type` (`key`), no `port` (the engine's), a PostgreSQL /
MySQL instance with no `database_name` or an Oracle one with no `service_name` (taken from a label), a script SQL Server restore with no `env.MSSQL_USER` (`sa`) unless its SQL runs as the host's OS account, a
share-driven SQL Server entry that names no database and does not state `restore_all_databases: true`, a restore into a container with no `sqlcmd_path`, a certificate API with no
`certificate_api_token_ref` (a built-in ref). **They are violations, and the record is refused
where it is used** - see R50 for each place. `instance-add` and `remote-credential-add`
write no such active record: they refuse it before anything is written. The rules are
`dbabrain.lib.stated_facts`.

**What the reference describes, in four kinds**: the CONFIG a node reads (every `data/` file the catalogue calls `config`, and
the blocks between a file's root and its records), the REQUESTS `common.cli` and the MCP tools take (`input`), the ANSWERS
they give (`output`, with `cli_response` the envelope), and the reference itself. An input or output entry names its
`commands` and the modules that parse or produce it; one entry per SHAPE, not per command, so the gated commands share
`output_gate_report`.

**The reference describes itself.** The four entries that describe it (`reference_entry`,
`reference_field`, `reference_site`, `reference_constraint`) are `whole_record`, so `check-objects`
walks the reference like any other file and reports a key it does not name;
`tests/lib/test_shared_config_objects_reference.py` plants a misspelt key in each of the four layers
and expects it caught.

`tests/lib/test_every_json_the_tool_reads_or_writes_is_described.py` holds it to the code both ways:
every catalogued config file and every key on the way to a described record; every command covered
by exactly one input and one output entry; every key a request parser reads (`request.get`) is a
declared field or its legacy spelling; every declared field is a key its module names; every
object has its own id; and no two objects describe exactly the same fields.

**The names requests and answers use** are the configuration's, one per concept - and a new
command takes these rather than coining its own:

| Concept | Name | Not |
| --- | --- | --- |
| one database | `database_name` | `database` (still read in a request) |
| several database names | `database_names` | `databases` (still read in a request) |
| per-database result objects | `databases` | - a list of objects, not of names |
| the SQL to run | `sql_text` (or `sql_file`) | `sql` (still read) |
| an engine | `db_type` | `engine` |
| what a target IS (engine, version, platform) | `target_profile` / `host_profile` | `engine` |
| a size | `size_bytes`, `<what>_bytes` | `size`, `bytes`, `bytes_<what>` |
| a duration | `duration_ms` | `elapsed_seconds`, `duration_seconds` |
| where something goes | `destination` | `dest` (still read) |
| a secret reference | `password_ref`, `refs` | `password_env` (still read) |
| a list of what changed / whether anything did | `changes` / `changed` | one for the other |
| the command ran / what it found | `success` (envelope) / `ok` (in `data`) | - two questions |

The config part: the blocks shared inside records (`time_window`, `notify`, `notify_rule`, `output`,
`cmd_access`, `sql_access`, `integrity` and the other entries of kind `object`), the shared field
`cleanup_retention`, and the whole records of every `data/` file - `app_command`, `backup_entry`,
`backup_job`, `restore_entry`, `sql_command`, `sql_target`, `db_instance`, the logins in `users.json`,
the policies, the store, the settings of each app. `describe-object '{}'` lists them. A path may say
`{}` - each value of a map, such as a policy keyed by level - and an empty path means the file
itself; a `number` kind takes a quantity with a fraction (15.0 GB), which `integer` refuses.

Not described, deliberately: files the catalogue calls `catalog`, `reference`, `manifest`,
`generated`, `secret_store`, `sample` or `fixture` - nobody edits them as configuration.

**`password_env` is the old spelling of `password_ref` everywhere** - a key in the secret store, never
the name of an environment variable - and a ref resolves only from the secrets the caller hands over
(an app's own store, through `lib.data_sources`). **No password is read from the environment**: it
would answer for whatever a request named, the node's own passphrase included. Other names that
moved, each still read in its old spelling: a docker connection's `engine` -> `db_type` and
`database` -> `database_name`, the store's and the backup and restore-drill overrides' `database` ->
`database_name`, and an SLA policy's `name` -> `display_name` (with the parser's own synonyms
`slo_target`, `aggregation_method`, `operator`). `sid` is kept: it is the Oracle SID and differs from
`instance_name` on every record that carries both.

Three more names `upgrade-config` moves, every reader taking both: a credential's `notes` (`note`),
a console block's `ord` (`sort_order`), and a Telegram chat's or person's `status: "active"` - a
string standing in for the `active` switch every other record carries.

An entry for a whole record carries **`whole_record: true`**, and `check-objects` then reports a key
the entry does not describe as `unknown` - a misspelled `databse_name` is named, where it would run
a task against the default database while its config looked right. Keys starting with `_` are the estate's own comments
and are never reported. `telegram_cli_execute` is the one record entry without the flag: it is
walked over every `action_config`, and the other action types share that path.

**The store travels in the request, like every other value.** `common` performs work and reads
nothing - a target database (`run-sql` carries host, login and password) and the *runtime store*
alike (`dbabrain/db/declaration.py`):

```bash
python -m dbabrain.db.cli queue-telegram-message - <<'EOF'
{"store": {"backend": "postgresql",
           "postgresql": {"host": "...", "port": 5433, "database_name": "db_ops", "schema": "db_ops",
                          "username": "postgres", "password": "<resolved by the caller>"}},
 "chat_id": "-100...", "text": "...", "level": "logging", "phase": "START",
 "source_type": "backup_restore_events", "source_id": "backup:CLOUD_PG_DB"}
EOF
```

- `password` is a **value, not a `password_ref`**: resolving a ref is a lookup, and lookups are the
  caller's half. `declaration.describe()` does it on the app side; `declaration.redact()` is what
  goes in a log line.
- **On stdin, never as an argv word** — the payload carries that password, and argv is readable by
  any process on the box.
- Omitting `store` still falls back to reading `config.json`, which is right for a shell caller
  that has no store to state and wrong for an app that already knows.

This is what lets a caller name a store that is **not this node's own** — a test writing to a temp
SQLite file, or a run against another deployment.

`python -m dbabrain.common.cli` with no argument lists every command; the ones met most:

```bash
python -m dbabrain.common.cli add-sql '<json>'        # config_admin: register + enable a SQL task
python -m dbabrain.common.cli metric-toggle '<json>'  # config_admin: enable/disable metrics per server_id;
                                                     #   "reason" with state off, any scope -> disabled_reason (one
                                                     #   metric) or metrics.off_notes (all, a collector), with the date
python -m dbabrain.common.cli metric-severity '<json>' # config_admin: remap a metric's statuses per server_id;
                                                     #   {"items": [...]} writes a list of remaps at once, all or none;
                                                     #   metric_code "*" is every metric of the server (metrics.severity_map)
python -m dbabrain.common.cli instance-active '<json>' # config_admin: switch a server_id on/off (active): metrics, reports, SLA. A SQL task and a backup or restore entry go by their own active
python -m dbabrain.common.cli metric-env '<json>'      # config_admin: a collector script's inputs (metrics.collector_env)
python -m dbabrain.common.cli trace-session '<json>'  # session_trace: who holds an open transaction
python -m dbabrain.common.cli list-targets            # target_resolve: the /spbot_list_server_id listing
python -m dbabrain.telegram.cli groups              # the whole level -> chat_id map
python -m dbabrain.telegram.cli route <level>       # {enabled, alert, chat_id} for a notify level
python -m dbabrain.common.cli run-sql '<json>'        # sql_run: run SQL on one database target
python -m dbabrain.common.cli run-cmd '<json>'        # host_ops: one shell command on a configured host
python -m dbabrain.common.cli probe-host '<json>'     # host_probe: what a host listens on, and what that allows (msrpc:135 with no SSH/WinRM: reachable over wmi)
python -m dbabrain.common.cli check-credentials   # secret_check: every target resolves a login
python -m dbabrain.db.cli queue-telegram-message '<json>'  # telegram_queue: queue one outgoing message
python -m dbabrain.db.cli restore-drill-status '<json>'    # db.restore_drill: was a restore actually proven
python -m dbabrain.db.cli sql-run-history '<json>'         # db.sql_run_history: what the SQL tasks did
python -m dbabrain.db.cli telegram-command-history '<json>' # db.telegram_command_history: your own commands
python -m dbabrain.common.cli fetch-file '<json>'     # file_transfer: copy one file from a host to here
python -m dbabrain.common.cli send-file '<json>'      # file_transfer: copy one file from here to a host
python -m dbabrain.common.cli pack-files '<json>'     # file_transfer: pack files into one archive + sha256
python -m dbabrain.common.cli relay-file '<json>'     # file_transfer: copy one file host->host, hash-verified
<request> | python -m dbabrain.common.cli create-db-docker -  # docker_db: build a lab database instance
<request> | python -m dbabrain.common.cli move-db-docker -    # docker_db: move one, data included
<request> | python -m dbabrain.common.cli run-sqlcmd -        # sqlcmd_run: one batch, local / ssh / winrm
<request> | python -m dbabrain.common.cli smb-list -          # smb: the files under a folder of a Windows share
<request> | python -m dbabrain.common.cli smb-get -           # smb: one file from a share to here
<request> | python -m dbabrain.common.cli smb-delete -        # smb: FORCED - one stray file on a share
<request> | python -m dbabrain.common.cli smb-credential -    # smb: store a share login for Windows (CredWriteW)
<request> | python -m dbabrain.common.cli prepare-staging -   # backup_copy: a restore's staging made ready - which files, what still travels
<request> | python -m dbabrain.common.cli finish-staging -    # backup_copy: after copy-files - the files' times, the engine's access
<request> | python -m dbabrain.common.cli backup-chain -      # REFUSED since 0.38.0 - prepare-staging answers it (include; chain asks RMAN)
<request> | python -m dbabrain.common.cli copy-backup-dir -   # REFUSED since 0.38.0 - prepare-staging, copy-files, finish-staging
<request> | python -m dbabrain.common.cli prune-staged-backups -  # REFUSED since 0.38.0 - backup_restore cleans a staging itself
python -m dbabrain.common.cli rotate-password '<json>'  # password_rotation: change a login's password
python -m dbabrain.common.cli check-secret '<json>'     # secret_check: prove each secret still logs in
<request> | python -m dbabrain.common.cli secret-set -  # lib.secret_text: one secret into the encrypted store
<request> | python -m dbabrain.common.cli secret-remove -  # lib.secret_text: one secret out, proven by its value
python -m dbabrain.common.cli seal-ssh-key '<json>'  # common.ssh_key_seal: one SSH key encrypted, its passphrase into the store
python -m dbabrain.common.cli sealed-file '<json>'  # common.sealed_file: a tool root's files sealed with age one by one, and opened
python -m dbabrain.common.cli entry-remove '<json>'     # config_retire: one record of a data/*.json list, refused while named
python -m dbabrain.common.cli credential-remove '<json>'  # config_retire: one login of users.json
python -m dbabrain.common.cli instance-remove '<json>'  # config_retire: one server of db_instances.json
python -m dbabrain.common.cli report-server-remove '<json>'  # config_retire: one server off the report's inventory
python -m dbabrain.common.cli inventory-summary '<json>'  # inventory_render: merge overlay + render summary
python -m dbabrain.common.cli host-facts '<json>'       # host_ops: one host's state (read-only)
python -m dbabrain.common.cli host-service '<json>'     # host_ops: start/stop/restart services + wait
python -m dbabrain.common.cli host-restart '<json>'     # host_ops: restart a host and prove it came back
python -m dbabrain.common.cli host-updates '<json>'     # host_updates: list / install the OS updates
python -m dbabrain.common.cli sqlserver-precheck '<json>'      # sqlserver_patch: safe to patch? (read-only)
python -m dbabrain.common.cli sqlserver-apply-cu '<json>'      # sqlserver_patch: apply a staged CU
python -m dbabrain.common.cli sqlserver-verify-build '<json>'  # sqlserver_patch: did it reach the build
python -m dbabrain.common.cli sqlserver-export-instance '<json>'  # sqlserver_instance: server metadata -> SQL
python -m dbabrain.common.cli sqlserver-replay-instance '<json>'  # sqlserver_instance: apply a bundle to a target
python -m dbabrain.common.cli sqlserver-verify-instance '<json>'  # sqlserver_instance: orphaned users + counts
python -m dbabrain.common.cli backup-database '<json>'    # backup: run ONE backup, script + host + env
python -m dbabrain.common.cli backup-stop '<json>'        # backup: stop ONE running backup - its tree, then its sessions
python -m dbabrain.common.cli list-backup-files '<json>'  # backupfiles: an engine's backups as full/diff/log
python -m dbabrain.common.cli prune-backup-files '<json>' # retention: which are obsolete (default 8 days) - answers, deletes nothing
python -m dbabrain.common.cli delete-file '<json>'        # deleteverified: FORCED - one stray file, measured, deleted, recorded
python -m dbabrain.common.cli delete-files '<json>'       # REFUSED since 0.38.0 - one command never deletes two files
python -m dbabrain.common.cli delete-verified-file '<json>'  # deleteverified: ONE file, its name/path/bytes/sha256 all true
python -m dbabrain.common.cli delete-empty-folder '<json>'   # deleteverified: ONE folder that holds nothing
python -m dbabrain.common.cli delete-verified-files '<json>' # deleteverified: a list, each item as delete-verified-file, one connection
python -m dbabrain.common.cli delete-empty-folders '<json>'  # deleteverified: a list of empty folders, deepest first
python -m dbabrain.common.cli read-file '<json>'             # readfile: ONE small file's bytes, proven on arrival
python -m dbabrain.common.cli list-files '<json>'        # listfiles: every entry under a folder, kind + bytes, no hash
python -m dbabrain.common.cli encrypt-file '<json>'          # repoencrypt: ONE file encrypted with age at the repository
python -m dbabrain.common.cli verify-encrypted-file -        # repoencrypt: ONE .age file proven by decrypting it back
```

Listing and deleting are two steps — list or let prune decide, then delete each file on its own:

```bash
python -m dbabrain.common.cli list-backup-files '{"db_type": "oracle", "path": "/opt/oracle/backup/dbops",
  "kinds": ["log"], "before": "2026-08-01 00:00:00", "timeout_seconds": 600, "host": {...}}'
# or let prune decide - it answers obsolete_paths and deletes nothing:
python -m dbabrain.common.cli prune-backup-files '{"db_type": "oracle", "path": "/opt/oracle/backup/dbops",
  "cleanup_retention": 691200, "host": {...}}'

# a file the catalog recorded: its name, path, bytes and sha256, all held
python -m dbabrain.common.cli delete-verified-file '{"path": "/opt/oracle/backup/dbops/x.bkp", "file_name": "x.bkp",
  "size_bytes": 104857600, "sha256": "<64 hex>", "must_be_under": "/opt/oracle/backup", "host": {...}}'
# one stray file nobody recorded: forced, measured on the host, its bytes and sha256 answered
python -m dbabrain.common.cli delete-file '{"path": "/opt/oracle/backup/dbops/stray.tmp",
  "must_be_under": "/opt/oracle/backup", "force": true, "dry_run": true, "host": {...}}'
```

The seven host and patch commands share one handler and therefore one contract: a JSON object in
(inline, `@file`, or `-`), a gate report as JSON on stdout, live progress on stderr, and exit 0
unless a blocking gate failed.

## Timezone convention

Two different clocks are in play; do not mix them up.

**The display clock is `timezone` in `config.json`** — an IANA name (`Asia/Ho_Chi_Minh`) or a fixed
offset (`+07:00`), `UTC` when not stated. `DBABRAIN_TIMEZONE` overrides it per node. It is
resolved once by `dbabrain.lib.config.parse_config` and read through `dbabrain/lib/timezone.py`; no app
parses it. `python -m dbabrain.db.cli timezone --format txt` says what a node resolved.

- **`time_window` bounds (`from_*`/`to_*`) are hours in the configured timezone**
  (`dbabrain.lib.timezone.display_now()`), on every node, whatever clock the host keeps. So
  `from_hour: 1` means 01:00 in that zone on the master and in the container alike - never the
  host's or the image's own `TZ`.

- **Store timestamps are written in UTC (+00) on either backend, and this setting does not touch
  them.** Every stored moment is `YYYY-MM-DDTHH:MM:SSZ` — Python goes through
  `utc_now_text()` (`datetime.now(timezone.utc)`, `dbabrain/db/store_base.py`), and the schema's
  defaults are UTC too.

  That is what makes one configurable display clock safe. Every range query in the tool
  (`report_exists_on_local_date`, the metric retention cutoff, the queue's stale-claim window)
  compares stored moments with each other; a row written in `+07` would land in the wrong window,
  seven hours wide. `tests/db/test_runtime_nodes_timezone.py` holds the line.

- **Everything a person reads carries its offset**, in one format, from
  `dbabrain.lib.timezone.format_display()`:

  ```
  Snapshot 2026-09-07 07:32:56 +07
  Snapshot 2026-09-07 00:32:56 +00
  ```

  Report headers, Telegram alerts, CLI listings, log lines, and the `YYYYMMDD_HHMMSS` prefix on a
  generated file, so the stamp and the header inside the file agree.

- `repeat_interval` / due comparisons are done in UTC (stored row vs `datetime.now(timezone.utc)`),
  which is offset-safe; only the window open-check and the rendering use the display clock.

- **Which zone is each node actually on?** `runtime_nodes` (see [`docs/01_runtime_store.md`](./01_runtime_store.md)).
  Master and worker share one store and each reads its own `config.json`, so the question is real.

## Shared config objects (the JSON contracts)

These objects have no app of their own. Their parsers are `lib`'s (`time_window`, `notify`,
`cmd_access`, `sql_access` - [`14_lib.md`](./14_lib.md), *Config objects parsed once*); each
subsection below names its own.

Some JSON objects appear in **several config files, for several apps**, and mean the same thing
everywhere: `time_window` schedules a unit of work whether it is a SQL task, a backup job or a
metric; `notify` says who gets told about it; the remote-access object says how to reach a
machine. This is the one place those shapes are specified.

> **The field-level reference is `data/shared_config_objects.json`**, and this
> section is the narrative around it: which parser reads each object and which clock its bounds are
> on. For *what a field accepts* — required or not, type, range,
> default, and what its number is measured against — the file is the authority, because it is the
> only form of that answer a program can use:
>
> ```bash
> python -m dbabrain.common.cli describe-object '{"object": "time_window", "field": "timeout"}'
> python -m dbabrain.common.cli check-objects '{}'      # does THIS node's config obey it
> ```
>
> `tests/lib/test_shared_config_objects_reference.py` compares the file to the code it describes, so
> a field added to `lib` and not to the file fails the suite.

**The parser is the authority, this document is its description.** Each object below names the
function that reads it. If the two ever disagree, the parser is right and this file is the bug —
every one of these objects is validated at load time, so a config that contradicts the spec fails
loudly rather than behaving oddly.

Adding a new shared object: put the shape and its parser in `dbabrain/lib/`, list the parser in
[`14_lib.md`](./14_lib.md), add a subsection here, **and describe its fields in
`data/shared_config_objects.json`** — the guard test fails until all three agree. An object used by
exactly one app is not shared and belongs in none of them.

### `time_window` — when a unit of work runs

**Parser:** `dbabrain.lib.time_window.parse_time_window_config(entry, context=...)` →
`ParsedTimeWindow`. **Used by:** the app daemon, sql_tasks, metrics, reports, backup_restore.

**Evaluated by one function, not five:** `due_from_row(time_window, row, now, local_now)` → a
`DueVerdict` carrying `due`, `reason` and `next_due_at`. `run_anchor` is the only code that decides
*which column* the previous run's start is read from, and **every interval is measured from that
start** — `repeat_interval: 300` on a task that takes 240 seconds starts again about 60 seconds
after it finishes.

```jsonc
"time_window": {
  "from_year": null, "to_year": null,      // null on any bound = unbounded
  "from_month": null, "to_month": null,
  "from_day": 1,  "to_day": 31,
  "from_hour": 1, "to_hour": 5,          // hours in config.json's `timezone` - see below
  "from_minute": null, "to_minute": null,
  "repeat_interval": 72000,                // seconds between runs; 0 = RUN_ONCE, -1 = MANUAL
  "retry_interval": 3600,                  // seconds to wait after a failure
  "timeout": 7200,                         // seconds; 0 = never time out
  "weekdays": null                         // ISO weekdays it may run on, [1..7] (1 = Monday); null = every day
}
```

- **`from_* > to_*` is a wrapping range on every dimension.** `from_hour: 22, to_hour: 6`
  means 22:00 through 06:00 the next morning; `from_day: 25, to_day: 5` means the 25th
  through the 5th of the next month.
- **Every bound is evaluated in the timezone DBA Brain is running under** — `timezone` in
  `config.json`, resolved once by `dbabrain.lib.config.parse_config` and read through
  `dbabrain.lib.timezone.display_now()`. `from_hour: 1` means 01:00 **in that zone**, on every
  node, whatever clock the host or the container keeps. There is no per-entry timezone and no
  per-app one: one declaration decides every window in every file, so two schedules can never
  mean two different 01:00s. **Changing `timezone` moves every window
  that names an hour** — that is the point of it, and it is why it is worth setting before the
  first scheduled run rather than after.

  Store timestamps stay UTC on either backend and are unaffected. `repeat_interval` and the
  retry/stale comparisons are elapsed-time arithmetic done in UTC, so they are offset-safe;
  only the `from_*`/`to_*` open-check reads a wall clock. See the timezone section above.
- **`weekdays` is a set, not a range**: `[6, 7]` is weekends only, `[1, 4]` Monday and Thursday.
  It parks the window on the other days; the interval is still counted from the last start.
- **`repeat_interval: 0` is RUN_ONCE**, not "run constantly": a successful run never
  repeats, a failed one retries after `retry_interval`. Note run-once **does** run — it is due
  while it has never run — so `0` cannot express "only on demand".
- **`repeat_interval: -1` is MANUAL**: the scheduler never starts it, not even the first time,
  and neither the retry-on-failure nor the stale-running path revives it. The entry stays
  `active` (so it is still listed) and runs only when something forces it — for SQL tasks that
  is `run-sql-id --force` / `/spbot_run_sql_task`. Its day/hour bounds are kept but never
  consulted; `timeout` still applies to the forced run. `-1` is the **only** accepted negative;
  any other still raises, so a typo cannot silently disable a task.
- **`timeout` does two things** — it is the grace after which a run still marked RUNNING is
  considered dead (so the next run may start), *and* in backup_restore the point at which
  that abandoned row is closed as TIMEOUT and reported. `0` disables both.
- A child timeout can never exceed the timeout of the app command that runs it — the daemon
  kills the parent process first. See [`docs/08_backup_restore_app.md`](./08_backup_restore_app.md).

Deprecated aliases still read: `interval_seconds` → `repeat_interval`, `timeout_seconds` /
`default_timeout` / `check_error_interval_seconds` → `timeout`.

### `notify` — who gets told, and where

**Parser:** `dbabrain.lib.notify.parse_notify_config(entry, context=..., defaults=...,
inherit=...)` → `NotifyConfig`. **Resolution:**
`dbabrain.lib.notify_route.resolve_chat_id(level, notify, route=...)`. **Used by:** backup_restore
(entries and sub-jobs), sql_tasks (SQL targets).

```jsonc
"notify": {
  "logging_on_run":   { "enabled": true,  "telegram_chat": "",        "chat_id": "" },
  "alert_on_warning": { "enabled": true,  "telegram_chat": "warning", "chat_id": "" },
  "alert_on_error":   { "enabled": true,  "telegram_chat": "error",   "chat_id": "" }
}
```

Three rules, one per kind of event. Apps emit by **severity**, and the mapping is made once in
`NotifyConfig.rule_for_level()`: `warning` → `alert_on_warning`, `error`/`critical` →
`alert_on_error`, everything else → `logging_on_run`. **`alert_on_warning` is stated on every
`notify` object**: `check-objects` names one without it, a backup job or restore entry without it is
refused in its run, and `upgrade-config` (`notify-warning`) writes it as a copy of the object's own
`alert_on_error`, the rule its warnings went by before.

| Field | Meaning |
| --- | --- |
| `enabled` | Report this kind of event at all. `false` = stay silent. |
| `telegram_chat` | The notify level whose group receives it: `logging`, `warning`, `critical`, `error`, `test`, `private`. **`""` (the default) means "follow the event's own severity"** — so adding a `notify` object changes no destination until a rule is actually set. |
| `chat_id` | An explicit chat that wins over `telegram_chat`, for work that must reach one specific chat regardless of the level map. |

Rules that hold everywhere:

- **The node gates, the entry narrows.** Whether a level may alert at all is the node's
  answer: `config.telegram.enabled` plus the **level → chat map** (`data/telegram_groups.json`
  group `notify_level`s, overridden/extended by `level_chat_map` in
  `data/telegram_config.json`). **A level with a chat sends; a level with no chat does not** —
  having a chat *is* the permission, so muting a level means clearing its chat, and there is
  no second allow-list to keep in sync. A `notify` object can silence a level or redirect
  it — it can **never** switch on a level the node switched off, or a per-entry block would be
  a way to leak messages out of a deliberately muted node.
- **Levels are data.** A Telegram group carrying `notify_level: "sla"` defines the level
  `sla`; no code change is needed to route to a new group. `python -m dbabrain.telegram.cli
  groups` prints the whole resolved map — the Telegram app is the single reader of these
  settings, and every app asks it through `dbabrain.lib.notify_route`.
- **Silence is an alerting choice, not a logging one.** The file log and the `job_runs` row
  are always written. A silenced job is still fully recorded and still appears in reports.
- **`"notify": {}` means "the caller's defaults"** — an app that notifies by default keeps
  doing so, one that does not, does not.
- **Inheritance is rule by rule.** Where a config nests work (a backup entry and its
  `jobs[]`), the parent's object is the child's default and the child overrides one rule
  without restating the other.
- **An event covering several entries** overrides a rule only when every entry agrees, and
  stays silent only when every entry silences it — one entry's preference must not delete a
  message another entry is waiting for.

Legacy spellings are still **read** — the rules at the top level of an entry instead of
nested under `notify`, and the boolean form (`"logging_on_run": true`) — but nothing new is
**written** in them: `config_admin.add_sql_task` emits the canonical object.

**Worked example** — a backup entry whose full backup reports every run while the WAL job
beside it, running every 15 minutes, would drown the group:

```jsonc
"jobs": [
  { "job": "database", "notify": { "logging_on_run":   { "enabled": true,  "telegram_chat": "", "chat_id": "" },
                                   "alert_on_warning": { "enabled": true,  "telegram_chat": "", "chat_id": "" },
                                   "alert_on_error":   { "enabled": true,  "telegram_chat": "", "chat_id": "" } } },
  { "job": "wal",      "notify": { "logging_on_run":   { "enabled": false, "telegram_chat": "", "chat_id": "" },
                                   "alert_on_warning": { "enabled": true,  "telegram_chat": "", "chat_id": "" },
                                   "alert_on_error":   { "enabled": true,  "telegram_chat": "", "chat_id": "" } } }
]
```

### Remote access (`cmd_access`) — how to reach a machine

**Parser:** `dbabrain.lib.cmd_access` — `resolve_platform`, `resolve_cmd_access`,
`resolve_cmd_credential` read the block as *config*, and
`dbabrain.common.remote_exec.RemoteAccess.from_json(access, credential=..., secrets=...)` turns the
resolved block into a session. **Used by:** metrics (cmd/docker collectors), host_ops, sre,
backup_restore, control.

Reading the block is a rule about values that `metrics` applies to every target before anything is
connected to, so it is in `lib` where every component may import it; opening the session is an
operation and stays in `common`. The reference (`cmd_access`) also declares `shell_version` and
`smb_min_protocol`, not shown here.

```jsonc
"cmd_access": {
  "enabled": true,
  "method": "ssh",            // ssh | winrm | wmi | local
  "host": "192.0.2.5",
  "port": 22,                 // default: ssh 22, winrm 5985 (5986 with ssl), wmi 135
  "platform": "linux",        // decides the default shell
  "shell": "bash",            // bash | powershell | cmd
  "auth_type": "key",         // ssh: key | password
  "key_file": "/keys/worker.key",  // an absolute path; a bare name is refused (R09)
  "credential_name": "...",   // -> a users.json remote_credentials entry
  "timeout_seconds": 30,            // opening the session
  "command_timeout_seconds": null,  // running a command; null = unbounded
  "ssl": false                // winrm
}
```

The two timeouts are separate on purpose: a session opens in seconds, but the command it
runs may take an hour. Sharing one number silently kills exactly the long operations this
object exists to drive.

The credential object (`username` + `password` / `password_env` / `password_ref`) may be
passed alongside; the access object wins on any key both define. Secret resolution: `password`,
else the ref (`password_ref`, or `password_env` its old spelling) among the secrets handed over -
never the environment.
Full behaviour — sessions, script shipping, error classification — is in
[Reaching a VM (`remote_exec`)](#reaching-a-vm-remote_exec) above.

### `sql_access` — how to run SQL against a target

**Parser:** `dbabrain.lib.sql_access.normalize_sql_access` (`common.oracle_bridge` re-exports it).

```jsonc
"sql_access": {
  "method": "direct",         // direct | api | subprocess | host
  "bridge_url": "...",        // required when method = api (the Oracle 8i HTTP bridge)
  "secret_ref": "...",        // api: the secret the bridge's token is signed with
  "mode": "sysdba",           // legacy only; default: sysdba when the credential says role SYSDBA
  "tool_dir": "tools/python32_legacy",   // subprocess only; where the legacy tool lives
  "python_exe": "tools/Python27-32/python.exe",  // subprocess only, relative to tool_dir
  "launcher": ["docker", "run", "--rm", "-i", "legacy-oracle-8i"],  // subprocess, non-local tool
  "schema": "LTR",            // legacy only: ALTER SESSION SET CURRENT_SCHEMA before a person's SQL
  "timeout_seconds": 30,
  "login": "os",              // host only: os | database
  "container": "ora19",       // host only: the database's container on that host
  "run_as": "oracle",         // host only: the OS user the client runs as (sudo / docker exec -u)
  "client_path": "...",       // host only: sqlplus, psql or mysql when not on the PATH
  "oracle_sid": "ORCL",       // host only, Oracle
  "role": "SYSDBA"            // host only, Oracle
}
```

`host` is `run-sql` on the database's own host with the engine's client there, signed in as the host's
operating-system user or the connection's login - [the section on `run-sql`](#on-the-databases-own-host-as-its-operating-system-user-sql_accessmethod-host).
Only `run-sql` takes it.

`direct` connects to the database. `api` and `subprocess` both run the SQL through the legacy
Oracle tool instead — the only way to reach an Oracle 8i host, since no driver dbabrain can install
speaks 8.1.7. **The tool is not part of the package**: `tool_dir` and `python_exe` say where you
installed it, and both default to the layout this project happened to use. They differ only in *where the tool runs*: `subprocess`
starts it on this machine, `api` POSTs to a host that has it. Read by `metrics` (SQL-family
collection) and by `common.sql_run` (`run-sql`, `/spbot_sql_to_xlsx`); a `run-sql` request may
carry its own `sql_access` block to override the instance's for one run.

**No credential belongs in here.** The connect string is assembled per run from the target's
`users.json` credential and the encrypted store. `connect_ref` (a secret holding a whole
`user/pass@host/service` string) is still honoured for a login that exists nowhere else.

The two fields that name a **secret** — `secret_ref` and `connect_ref` — are read back by
`lib.sql_access.secret_refs`, which is how `check-credentials` and `check-secret` see them.

### Where each object appears

| File | Objects |
| --- | --- |
| `data/restore_config.json` | `time_window`, `notify` (on `backups[]`, on `backups[].jobs[]`, on `restores[]`) |
| `data/sql_targets.json` | `time_window`, `notify` |
| `data/sql_commands.json` | `time_window` |
| `data/db_instances.json` | `cmd_access`, `sql_access` |
| `data/app_commands.json` | `time_window` |
| `data/metric_definitions.json` | `time_window` |
| `data/reports_config.json` | `time_window` |

---

## Consumers

An app reaches each of these through a `common.cli` command, never by import (R03); the
consumers below are the commands and the apps behind them. The `lib` modules an app imports are
in [`14_lib.md`](./14_lib.md).

| `common` module | Primary consumers |
| --- | --- |
| `remote_exec`, `ssh` | every command that reaches a host - `run-cmd`, the file commands, `metric-batch`'s scripts, the backup and restore steps, the lab provisioner - and behind them metrics, sre, backup_restore and control. The `Invoke-Command` builders and PowerShell quoting are `lib.powershell` — building a script is not running one |
| `sql_execution` | `db_connect`, `sql_run`, `metric_batch`, `oracle_bridge`, `schema_copy` - and through them every app that runs SQL |
| `sql_run` | the `run-sql` CLI, and behind it sql_tasks, telegram (`spbot_sql_to_xlsx`), backup_restore, sre and the MCP tools |
| `db_connect` | `sql_run`, `metric_batch` (the metrics app's `metric-batch`) |
| `table_load` (reading through `lib.xlsx_import` / `lib.delimited_import`) | telegram (`spbot_xlsx_to_table`), the `create-table-from-xlsx` CLI |
| `db_catalog` | the `list-databases` / `list-schemas` CLIs; the prompts behind `spbot_xlsx_to_table`; the listing half `dbstatus` judges |
| `dbstatus` | the `db-status` CLI - is a server up and usable, at instance / database / schema depth |
| `oracle_bridge` | metrics (SQL-family collection for Oracle 8i targets), sql_run (`run-sql`, `/spbot_sql_to_xlsx` on an 8i target) |
| `password_rotation` | the `rotate-password` CLI (operator-driven; no app calls it on a schedule) |
| `secret_check` | the `check-secret` CLI, and any audit of the secret store |
| `confirm` | `host_ops` (restart, service stop/restart), `host_updates` (install), `sqlserver_patch` (apply-cu), the emergency operations, `authorize` — and every dangerous operation added later |
| `evidence` | `host_ops`, `host_updates`, `sqlserver_patch`, the emergency operations — and any future operation that changes a production host |
| `host_ops` | the `host-facts` / `host-service` / `host-restart` / `host-updates` CLIs, `sqlserver_patch`. Metrics reads the `cmd_access` resolution from `lib.cmd_access` directly |
| `sqlserver_patch` | the three `sqlserver-*` CLIs (operator-driven, inside a maintenance window) |

---

*Part of the dbabrain component documentation set (`docs/NN_*`). This library underpins
every app; changes here can affect each of them, so run the shared-behavior tests
(`tests/`) after modifying it.*

## SQL Server instance metadata (`sqlserver_instance`)

### The gap this closes

| Engine | Backup | Does the restored server carry the source's server-level state? |
| --- | --- | --- |
| Oracle | `BACKUP INCREMENTAL LEVEL n DATABASE`, restored with `DUPLICATE` | **Yes** — users, roles, grants, profiles and password hashes live inside the database (`SYS.USER$`), so they come with the datafiles. |
| PostgreSQL | `pg_basebackup` of the whole cluster | **Yes** — roles and their password hashes are cluster-global, in `pg_authid` inside `PGDATA`. |
| SQL Server | `BACKUP DATABASE [db]`, user databases only (`WHERE database_id > 4`) | **No** — `master`, `msdb` and `model` are excluded on purpose. Everything in them is lost. |

So the restored SQL Server instance has the data and none of the machinery: no logins, no server
roles or permissions, no credentials, no linked servers, no endpoints, no `sp_configure`, no
Database Mail, and no SQL Agent at all.

The sharpest symptom is **orphaned users**. A restored user database keeps its
`sys.database_principals` rows carrying the *source's* SIDs. A login recreated by name has a new
SID, so it resolves nothing — it appears in every listing and still cannot connect to a single
restored database. That is why this module preserves SIDs, and why `verify` reports the orphan
count as its headline number.

Restoring `master`/`msdb` instead is not an option: SQL Server does not support it across
versions, and those databases carry host-specific state anyway. Generated SQL can be read,
diffed, reviewed, and applied to a **newer** build, which is the actual requirement.

### The three commands

```bash
# Read the instance, write server/*.sql + manifest.json. Read-only.
python -m dbabrain.common.cli sqlserver-export-instance \
  '{"target": "ACME-192-0-2-115", "connection": {...}, "output_dir": "runtime/instance_bundles/2-115"}'

# Apply a bundle to a target, in dependency order, with version/edition gates.
python -m dbabrain.common.cli sqlserver-replay-instance \
  '{"target": "NEW-HOST", "connection": {...}, "bundle_dir": "runtime/instance_bundles/2-115",
    "phase": "pre-database", "dry_run": true}'

# Compare a target against a bundle. Read-only.
python -m dbabrain.common.cli sqlserver-verify-instance \
  '{"target": "NEW-HOST", "connection": {...}, "bundle_dir": "runtime/instance_bundles/2-115"}'
```

Each carries the instance's SQL login as `connection` - the shape `run-sql` takes, the password
included, so a real request goes in a file or on stdin.

They share `_gate_command` with the `host-*` and `sqlserver-*` patch commands, so the contract is
identical: one JSON object in, a `GateReport` dict out, progress on stderr, JSON on stdout, exit 0
unless a blocking gate failed, evidence under `runtime/evidence/`.

### An export taken by a login that cannot see everything

The export login is usually a DBA account rather than `sysadmin`, and two rules follow from it.

**One refused artifact does not cost the bundle.** Each artifact runs in its own `try`, and a refusal
(`msdb.dbo.sysmail_server` denying SELECT, say) is recorded twice — a `WARN` gate naming the engine's
own words, and **`artifacts_failed` in the manifest**. Named rather than merely absent from
`artifacts`, because a reader six months later has no other way to tell *this instance had no linked
servers* from *the export was not allowed to look*.

**A login whose password hash could not be read is created with a generated password**, built into a
variable and executed through `sp_executesql` - `CREATE LOGIN ... WITH PASSWORD` takes a string
literal, not an expression. The four-character suffix on the GUID is what satisfies
`CHECK_POLICY = ON`, where a hex-only string can fail complexity and take the login with it.

### The export login decides whether the migration is usable

`sys.sql_logins.password_hash` requires **CONTROL SERVER**. A `securityadmin` login sees every row
and `NULL` in that column — no error, no warning, just the random-password branch taken for every
login: the logins are created on the target and none can be logged into. An export by a login with
CONTROL SERVER carries the source's own passwords.

So the `server_metadata` block takes **`credential_name`**, overriding the instance's default login
for this step only; the block's keys that the command's request declares are carried into the
request `sqlserver-export-instance` receives. Point it at a login that has CONTROL SERVER; the
alternative — granting CONTROL SERVER to the monitoring account — is sysadmin in all but name, on a
production instance, to make one export work.

**Re-running the export does not repair logins already replayed.** Every `CREATE LOGIN` is guarded
by `IF NOT EXISTS`, deliberately (see below), so a second replay skips them and their random
passwords stay. Fixing a migration that was exported by the wrong login means dropping the logins
the first replay created on the target and replaying again — safe because the bundle preserves
SIDs, so the database users re-map the moment the logins come back.

### What a replay does **not** do to the target's passwords

Worth stating because the failure mode would be silent and expensive:

- **`sa` is never exported.** `data/sqlserver_instance_policy.json` lists it in
  `logins.skip_names` (with `distributor_admin`), and `skip_name_prefixes` drops `##`,
  `NT AUTHORITY\`, `NT SERVICE\` and `BUILTIN\`. Replaying onto a dbabrain-provisioned container
  therefore cannot disturb the `sa` password dbabrain itself issued and stores.
- **A login that already exists keeps its own password.** Every `CREATE LOGIN` is wrapped in
  `IF NOT EXISTS`, and the generator emits no `ALTER LOGIN ... WITH PASSWORD` at all. The replay
  *adds* logins; it does not reconcile them.
- **One asymmetry to know about:** `ALTER LOGIN … DISABLE` is emitted *outside* the guard, so a
  login disabled on the source is disabled on the target even if it already existed and was
  enabled. There is no matching `ENABLE`, so a replay can disable but never re-enable. Harmless
  onto a fresh container; worth checking before replaying onto a populated instance.

### Two phases, and why replay is not one pass

`phase` is not a convenience. Half the bundle must be applied **before** the user databases are
restored and half **after**:

| Phase | Artifacts, in order | Why this side |
| --- | --- | --- |
| `pre-database` | `sp_configure`, `credentials`, `logins`, `server_roles`, `permissions`, `endpoints`, `linked_servers` | Logins must exist before the databases arrive, or every restored database's users are orphaned. `sp_configure` is first because it enables the features later steps need (Agent XPs, Database Mail XPs). |
| `post-database` | `db_mail`, `operators`, `proxies`, `agent_schedules`, `agent_jobs`, `alerts`, `model_options` | Agent job steps name databases, which have to exist. A job replayed too early fails on its first schedule — quietly, at 02:00. |

The order lives in `data/sqlserver_instance_policy.json`, not in Python: which settings are
portable between two instances is a per-estate decision, and it changes with the SQL Server
version.

### Secrets

Two categories, and they are genuinely different:

- **Recoverable as ciphertext.** SQL login password hashes (`sys.sql_logins.password_hash`) are
  replayed verbatim with `CREATE LOGIN ... WITH PASSWORD = 0x... HASHED, SID = 0x...`. The login
  keeps its password *and* its SID, so applications keep their connection strings and restored
  databases have no orphans. Windows logins carry no hash and their SID belongs to the domain, so
  they are created `FROM WINDOWS` with no SID clause.
- **Not retrievable at all.** Credential secrets, linked-server remote passwords, proxy passwords
  and Database Mail SMTP passwords are encrypted with the service master key and have no read
  path. The export emits a `{{secret:NAME}}` placeholder and records it in `manifest.json`; it
  never invents a value. Replay resolves them from `data/encrypted_secret_text.json` and **fails
  closed**, listing every unresolved reference, *before* executing anything — otherwise a
  credential is created holding the literal placeholder and fails at first use, in a way nobody
  traces back to the replay.

No plaintext is ever written to an artifact. Certificates (endpoint, TDE) are files with private
keys, not settings: they must be moved separately, and the export says so rather than omitting
them silently.

### Host-specific settings are shown, not applied

`max server memory`, `max degree of parallelism`, `affinity mask` and their neighbours describe
the **machine**, not the workload. Replaying a 256 GB source's memory ceiling onto a 32 GB target
is worse than not replaying it. They are exported **commented out**, with the source value
visible, and reported as skipped:

```sql
-- EXEC sp_configure 'max server memory (MB)', 262144;  -- SKIPPED: host-specific; source value 262144
```

An option the policy does not classify is treated the same way — an unclassified option is one
nobody has decided about, and applying it by default is how a setting nobody chose reaches a
production rebuild. `"on_unsupported": "fail"` turns every skip into a hard stop for callers that
want no surprises; the default `"skip"` suits a DR rebuild that wants the 90% applied and the
10% listed.

### Gates

Evaluated before anything executes: major version (downgrade refused outright, upgrade allowed
with per-artifact minimums), edition (Express has no SQL Agent, so the Agent artifacts are skipped
with a stated reason rather than attempted and failed), and server collation (reported loudly but
not blocking — it does not stop logins working, it changes comparison semantics for everything
created afterwards, and it is the kind of thing discovered six months later).

Within a file, one failing batch does not abort the rest: a rebuild wants the 90% that applied
plus a list of what did not, not a stop at the first linked server whose provider is missing.

### What the generated SQL keeps to

- Server properties are cast server-side (`CAST(... AS NVARCHAR)`): `SERVERPROPERTY()` returns
  `sql_variant`.
- `public` is never created as a server role (SQL Server reports `is_fixed_role = 0` for it), and a
  membership of `sa` or another skipped principal is left out.
- A source below SQL Server 2012 has neither `is_fixed_role` nor `owning_principal_id`: its
  memberships are read without them - every role there is fixed and owned by `sa`.
- Replay connects with `autocommit=True`: `sp_configure` is refused inside a user transaction.
- One batch per statement, so one bad statement does not take its file down; an Agent job is one
  batch.
- `show advanced options` is put back to the source's value at the end of `sp_configure`.
- `TRUSTWORTHY` is not among `model`'s portable options (error 15309).
- **`verify` names what it did not read.** Orphaned users are counted with three-part names; an
  unreadable database is `None`, never `0`, and the gate reads `no orphaned users across N
  database(s)` with how many were **not** checked.
- **"Not supported by this edition" is a skip, not a failure.** `xp_cmdshell` and
  `Ole Automation Procedures` exist on Windows and not on Linux, so a Windows-to-Linux replay
  meets them every time.
- **An artifact with nothing in it reports `0 ok`.**

### Encryption does not travel, and the export says so

A Database Master Key, a certificate, a symmetric key and an Always Encrypted CMK/CEK pair are
database-scoped: **none of them are in the bundle, and none should be** — they belong to the
user-database backup. But they do not all survive a restore onto a different instance either. The
export writes `server/crypto_prerequisites.txt` and raises a non-blocking gate:

- A **Database Master Key** is encrypted by the instance's Service Master Key as well as by its
  password. The target has a different SMK, so after a restore it opens only with the password —
  which has to be recorded *before* the restore, not discovered afterwards.
- **Certificates and symmetric keys** travel inside the database, and work only once that master
  key is open.
- An **Always Encrypted Column Master Key** is only metadata here: provider name and key path.
  The key lives in a Windows certificate store or a key vault, outside SQL Server, and is read by
  the *client*. The restored database keeps the metadata and the encrypted CEK; the data stays
  unreadable until that key reaches the client.
- **TDE certificates in `master`** are excluded by the user-database backup, and a TDE database
  will not mount without them.

### Turning it on for a backup or restore

Opt-in, per entry, in `data/restore_config.json`. **An entry with no `server_metadata` block, or
one that says `enabled: false`, runs no metadata step.**

On a **backup** entry — it reads its own instance, so it needs no target:

```json
"server_metadata": {
  "enabled": true,
  "artifacts": ["logins", "server_roles", "permissions", "agent_jobs"]
}
```

On a **restore** entry — note there is no target to state:

```json
"server_metadata": {
  "enabled": true,
  "artifacts": [],
  "phases": ["pre-database", "post-database"]
}
```

| Field | Means |
| --- | --- |
| `artifacts` | The array of what to include. Empty or omitted = every artifact the policy declares. It exists so an operator can take logins and Agent jobs without also taking `sp_configure`, the setting most likely to be unwanted on a different machine. |
| `phases` | Which halves to run. Omitted = both. Naming only `pre-database` is a legitimate split — restore the logins now, the jobs later. |
| `agent_jobs_enabled` | **Required whenever the block replays Agent jobs** (its post-database phase, `agent_jobs` among its artifacts or none named), `true` or `false`: every job the replay creates is created enabled or disabled. No default and nothing written by `upgrade-config`: the entry's run is refused by name until it is stated - jobs created enabled run on their source's schedules, and may reach the source's linked servers. A backup block states none. |
| `on_unsupported` | `skip` (default) or `fail`. |
| `target` | **Optional override, not normally set.** See below. |

**The target instance is derived, not restated.** A restore entry already says where it restores
to, and the inventory already says what lives there:

```
target_server_id: CLOUD2-203-0-113-121-HOST   ->  ip 203.0.113.121
target_container: mssql_ha_cloud2-primary        ->  instance_name in db_instances.json
                                                  =   CLOUD2-203-0-113-121-MSSQL-1433
```

`resolve_replay_target` walks that chain: an explicit `target` wins; failing that, a
`target_server_id` that already names a SQL Server instance is used directly; otherwise the
host + container pair is matched against the inventory. A field repeating the answer would be a
second place for the same fact to live, and the two would drift the first time a container was
renamed. An ambiguous or absent match raises rather than guessing — replaying logins onto the
wrong instance is not an error anyone notices quickly. `target` stays only for the case the chain
cannot answer: an instance that is not in `db_instances.json` at all.

**The whole inventory, not the monitored part.** The chain is matched against every record
in `db_instances.json`, active or not, collected or not, and a container is matched on
`container_name` as well as `instance_name`.

The block is parsed when the config is **loaded**, not when the restore runs: a misspelled
artifact name would otherwise sit in the file until the 02:00 restore that needed it, and surface
as a missing login rather than as a bad config line.

Failure handling differs by side, deliberately. An export failure is *returned*, never raised —
the data backup must not be lost to a metadata step that could not read `sys.credentials`. A
replay failure is returned as a failed result the caller acts on, because swallowing it would
leave a restored database nobody can log into while the restore reports success.

### Where the bundle lives

`runtime/instance_bundles/<source server_id>/server/`, **on the machine dbabrain runs on** — the
worker, in production. Not under `backup_dir`, which is a path on the database's own host: the
export is not a shell step there but a TDS connection made from the dbabrain node, writing locally.

Keying the directory on the **source** `server_id` is what lets the two halves meet without
another config field: the backup entry exports under its `server_id`, and a restore entry's
`server_id` *is* that same source instance, so the restore finds the bundle by asking the same
question. `runtime/` is a bind mount on the worker, so a bundle outlives the container.

The one mismatch this can be configured into is `server_metadata` on for a restore and off for the
same instance's backup. The restore then finds no bundle; it skips the phase with a warning naming
that backup entry, rather than reporting a bare "bundle not found" that sends an operator to
inspect the half that is correct.

### Replaying onto an instance that already has its own objects

Every generated statement is guarded with `IF NOT EXISTS` and **nothing is ever dropped**, so replay
adds what is missing and leaves everything else — including objects the source has never heard of —
untouched, and a second replay changes nothing.

### Where the scheduled run calls it

`run_backup` exports **after** a backup whose status is `done`, and never for one that failed: a
bundle is only meaningful beside the backup it was taken with, and writing a fresh one after a
failed backup would pair tonight's logins with a backup that does not exist. The result is
summarised into the run row's `metadata.server_metadata`, and a failed export is named in the
run's message — it cannot change the backup's verdict, but it must not be silent either.

**Agent jobs follow the databases the restore lands.** The export writes the jobs twice: `agent_jobs.sql`,
the source's jobs as they are, for a person to read, and `agent_jobs.json`, the same jobs as data. A replay renders
`agent_jobs` from the JSON, never from the `.sql`: each step's `@database_name` taken through the request's
`database_mappings` (`[{source_database, target_database}]` - a restore hands its entry's own, or with
`restore_all_databases` every database the one choice holds a line for), a job any of whose steps names a database
the restore does not land left out and named (`- left out: ...`), and every job created as
`agent_jobs_enabled` says. A step in `master`, `model`, `msdb` or `tempdb`, or in none, needs nothing restored. A
request with no `database_mappings` replays every job with its own databases, and one with no `agent_jobs_enabled`
keeps each job's source flag - a whole-instance copy by hand; a restore always states both. A bundle exported before
2.7 holds no `agent_jobs.json`: its `agent_jobs` fails by name (export it again - the source's next FULL, or
`backup_restore.cli export-instance-bundle`). A step's **command text** is the source's as written: a `USE Sales` inside
it is not rewritten.

The restore workflow replays `pre-database` as step 3, before the chain's steps, and `post-database` as step 9, after
them, and only when the restore itself succeeded — Agent job
steps name databases, so replaying them onto a failed restore would create jobs pointing at
databases that are not there. Both print a `PHASE=metadata-<phase> ...` line into the restore's
stdout, alongside the script's own phases, so the run row's `stdout_tail` and the Telegram message
carry them.

**Neither phase can fail the restore.** A missing bundle, an unresolvable target, a replay that
errored — each returns a `SKIPPED`/`FAILED` line and a warning event, and the restore keeps its
own verdict. The databases are the deliverable of a drill; failing the run over the metadata would
report that nothing was restored when in fact everything was. This is the one place where the
module-level rule above ("a replay failure is returned as a failed result the caller acts on")
meets a caller that deliberately acts on it by warning: see `replay_metadata_phase`.

For a one-off outside the schedule, the three CLI commands (`sqlserver-export-instance`,
`sqlserver-replay-instance`, `sqlserver-verify-instance`) still drive the same machinery by hand.

### One replay, whoever restores

The decision around a restore — same bundle, same two phases, same ordering rule, same failure
policy — is one function, `server_metadata.replay_phase`; a caller hands it what it has and owns no
copy. A second copy would drift in the direction nobody notices, because a phase quietly not running
looks exactly like a phase that ran and found nothing to do. `resolve_replay_target` refuses rather
than guesses when an ip runs more than one instance.

**A bundle still has to exist.** It is written by the *backup* entry for that source instance, so a
restore whose source dbabrain does not back up has nothing to replay; its block stays
`enabled: false` until the instance has a dbabrain backup entry - whose next FULL, or
`backup_restore.cli export-instance-bundle`, writes the bundle.


## `app-command-set`

The only command that edits `data/app_commands.json` - the records that decide *when every app
runs*. A fix applied by hand on one node is invisible from every other.

```bash
python -m dbabrain.common.cli app-command-set '{"app_code": "APP-BACKUP-RESTORE",
                                              "time_window": {"repeat_interval": 30}}'
```

* **A `time_window` edit is partial.** The fields named change and the rest of the window is kept, so
  retuning an interval cannot silently drop a `weekdays` or a `timeout` somebody else set.
* **The answer names the old and new value of every field it touched.** An edit reporting only "ok"
  would reproduce, in a new place, the fault the command exists to end. A value already in place
  reports `written: false` rather than claiming a write.
* **Editable fields come from the reference**, not from a list in the module: `app_command` is
  described field by field in `data/shared_config_objects.json`, and a second list would be a second
  opinion. Today: `active`, `time_window`, `run_mode` (`sync` | `async`) with `max_parallel` (1 to 32,
  async only), `node_role` (`master` | `worker` | `all`), `sort_order`, `display_name`, `note`, and
  the two fields of a host with two nodes - `on_standby` (every node's daemon runs the command, or
  only the node that holds the scheduler lease) and `beside_another_node` (the lease holder may start
  it while another node still has a run of it open). `data_dir` names another `data/` folder.
* **The edited record is held to the reference before it is written**: an edit that would make it
  invalid is refused and nothing is written.
* **It refuses identity and wiring** — `app_command_id`, `app_code`, `app_name`, `log_scope`,
  `command_text`, `working_dir`. `command_text` names the module that runs, so pointing it elsewhere
  is a release, not a configuration edit. It also will not create or delete an app command: the
  records correspond to code that exists. Two records sharing one `app_code` are refused too, until
  the duplicate is fixed.
