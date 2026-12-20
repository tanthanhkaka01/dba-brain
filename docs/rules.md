# The rules dbabrain keeps

**This is the one list.** Every rule the project holds itself to is here, numbered, with the test
that guards it and the exceptions that exist today. Other pages explain a rule where it matters to
them - [`architecture.md`](./architecture.md) why the layers are shaped as they are,
[`13_common.md`](./13_common.md) and [`14_lib.md`](./14_lib.md) their own layer, `CONTRIBUTING.md`
what a pull request must do - and they point here instead of keeping a second copy. A rule stated
only somewhere else is a rule nobody can be held to; add it here first.

**How to read it.** The index below is one line per rule: what it says, its mark, and what is left
to do. Each rule then has its own section - the rule in full, its guards, and where it stands today.
The page carries **counts**; the names behind a count (which commands, which files) live in the
guard test, which is the only place they cannot go stale.

`tests/tree/test_every_rule_names_a_guard_that_exists.py` holds this page to itself: every rule is in the
index once and has a section, every guard a section names must exist, and a rule with no guard must
be on that file's list of rules still owed one - which may only shrink.

| Mark | Means |
| --- | --- |
| **absolute** | A guard test fails on any breach, and there is no exception. |
| **baseline** | A guard fails on any *new* breach; the exceptions counted exist today and are debt, each to be removed - never a permission to add another. |
| **absolute (code)** | Absolute for what the code does; a store or node made by an older version may still carry the old state, and the *Left* column names the command that brings it up to date. |
| **none** | No guard yet. The rule still holds; the guard is owed. |
| **review** | A judgement a test cannot make. Held in review. |

---

## The components

**Sixteen components, of two kinds.** Every rule that says *app* or *shared layer* means exactly
these, and the guards hold the same lists (`APPS` and `SHARED_LAYERS` in
`tests/tree/test_import_boundaries.py`).

- An **app** does one job and has its own `cli.py`. It imports `lib` (and `db`, `logging_ops`),
  reaches `common.cli` and `db.cli` only through `transport`, and never imports or runs another app.
- A **shared layer** is what the apps stand on. It never imports an app.
- **Not a component:** the root package `dbabrain` - the `dbabrain` entry point, which only
  dispatches (R41).

| Kind | ORD | Component | Package | Note |
| --- | :---: | --- | --- | --- |
| **app** | 03 | App command daemon | `jobs` | Run as `dbabrain daemon`. The scheduler; runs the command lines `app_commands.json` configures (R42's named exception) |
| **app** | 04 | Metrics engine | `metrics` | |
| **app** | 05 | SQL task runner | `sql_tasks` | |
| **app** | 06 | Reports | `reports` | |
| **app** | 07 | Telegram | `telegram` | Runs the command templates the bot is configured with (R42's named exception) |
| **app** | 08 | Backup / restore | `backup_restore` | |
| **app** | 09 | SLA / SLO compliance | `sla` | |
| **app** | 10 | SRE | `sre` | |
| **app** | 11 | Control | `control` | The deploy tool - an app like the others, no exemption (R03) |
| **app** | 12 | Web host | `webhost` | |
| **app** | 16 | MCP server | `mcp` | `common.cli` commands and the store as tools for Claude; reaches `common` through `transport` like every app |
| **shared layer** | 01 | Runtime store | `db` | The store and its row shapes (R08); `db.cli` is started through `transport` |
| **shared layer** | 02 | Logging engine | `logging_ops` | Imported; no CLI |
| **shared layer** | 13 | Common - operations | `common` | Run as a CLI, never imported by an app (R03); imports only `lib` (R04) |
| **shared layer** | 14 | Lib - values and rules | `lib` | Only imported, never run (R07); imports nothing outside `lib` (R06) |
| **shared layer** | 15 | Transport - the one client | `transport` | The only starter of `common.cli` and `db.cli` (R38); imports only `lib` (R39) |

---

## Index

### 1. Layers - who may import, run or reach whom

R38-R45 keep their numbers and stand with the other layer rules; R43 is R11's sibling, R44 R10's, R45 R04's.

| # | Rule | Mark | Left |
| --- | --- | --- | --- |
| R01 | [An app never imports another app](#r01) | absolute | - |
| R02 | [A shared layer never imports an app](#r02) | absolute | - |
| R03 | [An app never imports `common` - `control` and `db` included](#r03) | absolute | - |
| R04 | [`common` imports nothing but `common` and `lib`](#r04) | absolute | - |
| R05 | [`common` never launches a CLI or a Python module](#r05) | absolute | - |
| R06 | [`lib` imports nothing from `dbabrain` outside `lib`](#r06) | absolute | - |
| R07 | [`lib` never starts a process](#r07) | absolute | - |
| R08 | [The four row shapes in `db` import nothing](#r08) | absolute | - |
| R09 | [A `common.cli` command works from its request alone](#r09) | absolute | - |
| R10 | [An app does not reach a host itself](#r10) | absolute | - |
| R11 | [One function, one place - no two apps implement the same operation](#r11) | absolute | - |
| R12 | [Where a thing goes: value -> `lib`, operation -> `common.cli`, `data/` read -> the data reader](#r12) | review | - |
| R38 | [`common.cli` and `db.cli` are started only through `transport`](#r38) | absolute | - |
| R39 | [`transport` imports only `lib`; no shared layer imports `transport`](#r39) | absolute | - |
| R40 | [One function in `transport` starts a process](#r40) | absolute | - |
| R41 | [The root package only dispatches](#r41) | absolute | - |
| R42 | [An app never runs another app's CLI from its code](#r42) | absolute | - |
| R43 | [No two commands, in any CLI, do the same job](#r43) | absolute | - |
| R44 | [One executor runs everything on a host: `remote_exec`](#r44) | absolute | - |
| R45 | [`common` opens no runtime store - the store is `db`'s](#r45) | absolute | - |

### 2. The `common.cli` contract

| # | Rule | Mark | Left |
| --- | --- | --- | --- |
| R13 | [Every command takes one JSON object, never flags](#r13) | absolute | - |
| R14 | [A request with a password comes on stdin only](#r14) | absolute | - |
| R15 | [Every answer is one envelope, nothing else on stdout](#r15) | absolute | - |
| R16 | [Every request and answer is described in the reference](#r16) | absolute | - |
| R48 | [Every error carries its kind; nothing raises a bare `RuntimeError`](#r48) | absolute | - |
| R49 | [A `common.cli` request is held to its reference before it is read](#r49) | absolute | - |

### 3. Configuration and data

| # | Rule | Mark | Left |
| --- | --- | --- | --- |
| R17 | [Every config file and edited record is described, once](#r17) | absolute | - |
| R18 | [The reference's three copies are the same bytes](#r18) | absolute | - |
| R19 | [Configuration is data, never a literal in code](#r19) | review | - |
| R20 | [A shared config object is parsed once, in `lib`](#r20) | absolute | - |
| R21 | [`server_id` is the only key for a machine](#r21) | absolute | - |
| R46 | [Group and join on `server_id`, never on an ip](#r46) | review | - |
| R22 | [Every store table has its keys; config rows are switched off, never deleted](#r22) | absolute (code) | a store made before 0.24.0: `db.cli archive-keys` |
| R55 | [Every store column has its type and limit; every stored moment is UTC](#r55) | absolute | a PostgreSQL store made before 2.0.0: `db.cli migrate-types` |
| R56 | [No password, key or token is ever an argument of another program](#r56) | absolute | - |
| R57 | [A plain backup never stays at its source: it is released once its encrypted copy is proven](#r57) | absolute | an RMAN Oracle entry: RMAN deletes its own pieces |
| R23 | ["Not configured" is a state, not a failure](#r23) | absolute | - |

### 4. Behaviour every engine and app keeps

| # | Rule | Mark | Left |
| --- | --- | --- | --- |
| R24 | [SQL Server is reached in `master` unless a database is named](#r24) | absolute | - |
| R25 | [`cmd_access.method: local` aimed at another machine is refused](#r25) | absolute | - |
| R26 | [One bad target never aborts a scan](#r26) | absolute | - |
| R27 | [A value from a chat or config is bound, never pasted into SQL](#r27) | absolute | - |
| R28 | [Telegram severity is tagged once, centrally; messages split under 4096](#r28) | absolute | - |
| R29 | [The Telegram queue moves one row per call](#r29) | absolute | - |
| R30 | [An `async` run never repeats claimed work](#r30) | absolute | - |
| R47 | [A restore names its target; nothing about it is taken from the source](#r47) | absolute | - |
| R50 | [A record states which thing is acted on; one left to a default is refused where it is used](#r50) | absolute | - |
| R52 | [No secret enters through MCP, and none leaves](#r52) | absolute | - |
| R53 | [On a worker the passphrase is in no environment, argv or file; it is read through `secret_text` only](#r53) | absolute | - |
| R54 | [A sealed worker keeps no clear file on a disk; every write goes back sealed](#r54) | absolute | - |
| R58 | [The metrics engine names no metric and grades no row; a metric's logic is its own file](#r58) | absolute (code) | a node's `report_policy.clock` and `metrics.expected_replica_count`: `upgrade-config` (`metric-inputs`) |
| R59 | [Each instance field states, for each engine, whether it is required; a machine's facts are its instance's](#r59) | absolute | a restore entry's `env.ORACLE_HOME` / `ORACLE_SID` / `PGDATA` / `PG_BIN_DIR` / `PGPORT`: `upgrade-config` (`instance-facts`) |
| R60 | [A backup's or restore's steps are listed by the store and done by the code's registry; each names only what the other holds](#r60) | absolute | - |
| R61 | [A restore, a copy, a prune and a release act on a catalog row only when it verifies against the node's data key](#r61) | absolute | the rows written before 2.4.0.1: `backup_restore catalog-sign-existing`, once |

### 5. Code, tests and documentation

| # | Rule | Mark | Left |
| --- | --- | --- | --- |
| R31 | [A file Linux executes has LF line endings](#r31) | absolute | - |
| R32 | [The test suite is offline](#r32) | absolute | - |
| R33 | [Every component has a doc, every doc a component](#r33) | absolute | - |
| R34 | [A change updates its doc and `CHANGELOG.md` in the same change](#r34) | review | - |
| R35 | [`AGENTS.md` and the guides name only real commands, never a secret on a command line](#r35) | absolute | - |
| R36 | [Everything written in the tree is English](#r36) | absolute | - |
| R37 | [Comments say why; tests read as prose](#r37) | review | - |
| R51 | [The code carries one name, `dbabrain`; a value that lives outside it keeps its own](#r51) | absolute | - |

---

## 1. Layers - who may import, run or reach whom

The components are listed, with their kind, in [The components](#the-components) above.

**R03, R04, R09 and R16 are non-negotiable by the operator's word (2026-09-25):** `common` is the API, reached only as `python -m dbabrain.common.cli <command> '<json>'`; a command works from its request alone; `common` imports nothing but `lib`. All four are absolute since 0.25.0.

R38-R45 were added after the list was numbered and keep their numbers; they are layer rules and stand here with the others.

### R01

An app never imports another app. What two apps share is a rule (`lib`) or an operation (`common`). Running another app's CLI is R42's, which names its two exceptions.

**Guard:**

- `tests/tree/test_import_boundaries.py::test_an_app_never_imports_another_app`

**Mark:** absolute.

### R02

A shared layer (`common`, `lib`, `db`, `logging_ops`, `transport`) never imports an app.

**Guard:**

- `tests/tree/test_import_boundaries.py::test_a_shared_layer_never_imports_an_app`

**Mark:** absolute.

### R03

**An app never imports `common`.** It reaches `common.cli` through `transport` (R38), and imports `lib` for what it needs in-process.

**Guard:**

- `tests/tree/test_app_common_imports.py::test_an_app_imports_no_common_module_outside_the_baseline`

**Mark:** absolute since 0.24.0 - the guard's `REMAINING` is empty, and any import of `common` from an app fails it.

- **`control` is an app like the others** (the operator, 2026-09-26): *control does not import `common` either - it runs `common.cli`*. It used to be left out of the guard as the deploy tool; it is not exempt.
- The last seven, gone on 2026-09-26: the export's identifier scan runs `common.cli check-identifiers` (a refusal answers `refused`, so the export still says SKIPPED for it and stops for anything else); the config gate's prompt runs `common.cli ask`; and the SSH clients - `control`'s session to the worker and `backup_restore`'s to a Linux restore target - are a `lib.remote_host.RemoteHost`, whose every call is `run-cmd`, `push-file` or `pull-file`. Preflight's WinRM share is a `run-cmd` too.
- **`db` is covered too** (the operator, 2026-09-28). Its last four imports went the same day: the three modules its commands answer from - `restore_drill`, `sql_run_history`, `telegram_command_history`, which import only `lib` and serve only `db.cli` - moved into `db`, and the request reader's answer to a bad request into `lib.json_io.read_json_request_answered`, which `common.cli` uses too.
- Done in 0.24.0: `data_sources` moved to `lib` (eight apps imported it), `metrics`' four execution modules went behind `common.cli metric-batch`, `sre`'s last two went to `lib`; the root `dbabrain/cli.py` imports only `lib` (R41).

### R04

**`common` imports nothing but `common` and `lib`** - no app, no `db`, no `dbabrain.config`, no root package.

**Guard:**

- `tests/tree/test_import_boundaries.py::test_common_imports_only_common_and_lib`
- `tests/tree/test_import_boundaries.py::test_the_shared_layers_do_not_import_each_other_both_ways`

**Mark:** absolute. Absolute since 0.24.0: `common/cli.py` imported `dbabrain.config` and the root package's `__version__`; both are `lib`'s now (`lib/config.py`, `lib/version.py`).

### R05

`common` never launches a CLI or a Python module, by any spelling. It is the callee.

**Guard:**

- `tests/tree/test_import_boundaries.py::test_common_never_launches_a_dbabrain_cli`
- `tests/tree/test_import_boundaries.py::test_common_launches_no_python_module_by_any_spelling`

**Mark:** absolute.

### R06

`lib` imports nothing from `dbabrain` outside `lib`.

**Guard:**

- `tests/lib/test_lib_is_pure.py::test_a_lib_module_imports_nothing_from_dbabrain`

**Mark:** absolute. Absolute since 0.24.0: `notify.py` and `telegram_route.py` read `dbabrain.config` until the parser moved into `lib/config.py`.

### R07

`lib` never starts a process - it is only imported. It may *build* a command (`lib.common_cli.CommandSpec`) and *read* an answer; starting it is `transport`'s (R38).

**Guard:**

- `tests/lib/test_lib_is_pure.py::test_a_lib_module_does_not_run_a_cli`
- `tests/lib/test_lib_is_pure.py::test_no_new_module_starts_launching_a_cli`

**Mark:** absolute. Absolute since 0.24.0: `common_cli.py` builds and reads, `transport` starts; `telegram_route.py` reads the configuration in-process.

### R08

The four row shapes in `db` (`job_runs`, `metric_results`, `metric_definitions`, `sla_results`) import nothing.

**Guard:**

- `tests/tree/test_import_boundaries.py::test_a_shape_module_imports_nothing_at_all`

**Mark:** absolute.

### R09

**A `common.cli` command works from its request alone.** It takes a JSON object, does its work entirely from that object, and answers in JSON - so it runs by hand on a node whose configuration is completely empty. There are two kinds of command and no third (the operator, 2026-09-26):

- **A command whose job is reading or writing a configuration file may do so** - it registers, edits, stores, audits, lists or renders what the node configured (`sql-command-add`, `secret-set`, `check-objects`, `rotate-password`, `self-status` ...). It too runs on an empty configuration: it creates the file it writes, or says in words what is not configured yet.
- **A command that takes input, works and answers never looks anything up in configuration** - not a host, a login, a password, a key, a path, a threshold, a policy, a list of names. Every fact it needs is in the request, stated by the app that calls it (`lib.data_sources.request_fill` finishes a request from the app's own `data/`). A request missing one is refused with a sentence naming the field - never a lookup.

**Guard:**

- `tests/common/test_a_common_command_works_from_its_request_alone.py::test_an_operation_runs_from_a_complete_request_on_a_broken_configuration`
- `tests/common/test_a_common_command_works_from_its_request_alone.py::test_an_operation_refuses_an_empty_request_without_opening_the_configuration`
- `tests/common/test_a_common_command_works_from_its_request_alone.py::test_a_command_that_edits_the_configuration_runs_on_an_empty_one`
- `tests/common/test_a_common_command_works_from_its_request_alone.py::test_an_empty_configuration_is_said_in_words_not_as_a_raw_error`
- `tests/common/test_a_common_command_works_from_its_request_alone.py::test_the_commands_still_looking_up_only_shrink`
- `tests/tree/test_common_layers.py::test_the_resolver_tier_only_shrinks`
- `tests/tree/test_common_layers.py::test_a_common_module_reads_no_local_state_unless_it_is_listed`
- `tests/tree/test_common_layers.py::test_a_backup_restore_or_docker_module_reads_no_config_at_all`

**Mark:** absolute since 0.24.0.

- **By command.** The guard runs the real CLI against an empty root and a poisoned one (every configuration file present and unreadable). Every command is in one of the two kinds - `CONFIGURATION_IS_ITS_JOB` names the first (41), and every other command is held to its request (74). None looks a fact up (`STILL_LOOKS_UP` is empty; 23 did when 0.24.0 opened (`STILL_LOOKS_UP_AT_0_24_0`), plus four lookup doors - `run-sql`, `run-cmd`, `probe-host` and the file transfers resolved a bare `server_id` until they took `connection` / `access` / `host`).
- **By module.** 9 of the 108 files the scan reads under `common/` read configuration (`READS_LOCAL_CONFIG`), each named with its reason, and every one is the first kind: `cli.py`, which routes those commands, 5 registrars, and the audits of the store and of the estate's names (`password_rotation`, `secret_check`, `identifier_scan`). The list may only shrink. The scan follows an import into `lib`, so a read moved one import away still counts: that is how `remote_exec` read the store through `lib.secret_value` until 0.24.0.
- **The transports read nothing** since 0.24.0: `sql_run`, `remote_exec` and `ssh` found a key name under `data/ssh_keys/`, a `password_ref` in the store or a `server_id` in the inventory when the caller passed nothing. A caller states the login; the store-backed lookup is `lib.data_sources`' (`resolve_secret_value`, `ssh_login`, `request_fill`), for the apps.
- **Added 2026-10-19:** `instance-active` writes one instance's `active` flag and `metric-env` its `metrics.collector_env` into `db_instances.json` - the first kind, as `metric-toggle` is.
- **Reviewed against the restated rule (2026-09-26):** `metric-severity` writes a remap into `db_instances.json` and `lift-example` writes a `data/*.example.json` - the first kind, as they were classed; `self-status` and `timezone` report this node, its configuration included - moved to the first kind. `rotate-password` and `check-secret` find a ref's server in the inventory because the store is their job - they fill that target the way the apps do.
- Backup, restore and the lab-docker commands are config-free by name, without exception.

### R10

An app does not reach a host itself - no app-owned `ssh`, `scp`, `smbclient`, `sqlcmd`, `robocopy`, `cmdkey`, PowerShell remoting or `ansible`, and no library that opens a session to a host. It asks a `common.cli` command, through `transport`.

**Guard:**

- `tests/tree/test_no_app_reaches_a_host_itself.py::test_an_app_starts_no_process_this_file_does_not_account_for`
- `tests/tree/test_no_app_reaches_a_host_itself.py::test_an_app_imports_no_library_that_opens_a_session_to_a_host`
- `tests/tree/test_no_app_reaches_a_host_itself.py::test_the_host_reaches_left_only_shrink`

**Mark:** absolute since 0.24.0 - `HOST_REACH_LEFT` is empty (23 starts measured when the guard was written).

- **Every app reaches a host one way** (the operator, 2026-09-26: *an app does not connect to a host directly - through `lib` or `common.cli`, so every app does it the same way*).
- The last eleven were the SQL Server SMB/Windows restore in `backup_restore`: its shares go through `smb-list` / `smb-get` / `smb-delete` / `smb-credential` (`smbclient` on Linux, the UNC path after `cmdkey` on Windows - `common.smb`), its certificate import on a Windows target through `run-cmd` over WinRM, its local `sqlcmd` and CHECKDB through `run-sqlcmd`.
- Before that, in 0.24.0: `sre` (ssh and ansible through `run-cmd`, scp through `push-file`), `metrics` (SQL and scripts through `metric-batch`), `control` and `backup_restore`'s Linux target (`lib.remote_host.RemoteHost`).
- Not a host reach, and named in the guard's `NOT_A_HOST_REACH`: the daemon's and the bot's configured command lines, `sre` re-launching itself, `sre`'s VMware PowerShell run on this machine, the lab orchestrator's `ssh-keygen`, a SQL task's Python input, the export's `git`, the deploy tool's local image build.

### R11

One function name, and one function body, exists in exactly one place. No two apps implement the same operation.

**Guard:**

- `tests/tree/test_no_duplicate_definitions.py::test_no_new_definition_is_duplicated`
- `tests/tree/test_no_duplicate_definitions.py::test_no_new_function_body_is_duplicated_under_another_name`

**Mark:** absolute.

### R12

Where a thing goes: a value or a rule -> `lib`; an operation -> a `common.cli` command; a read of `data/` -> the data reader. A one-off script means a missing `common.cli` command: build it in, in the same change.

**Guard:** review

**Mark:** review.

### R38

`common.cli` and `db.cli` are started only through `transport` - never by an app, `lib` or `db` directly.

**The root dispatcher is not a client** (2026-09-28): `dbabrain init` runs `common.cli`'s `main` in the process a person started, because the dispatcher does no work of its own and a second process would buy nothing. It may import a component's entry point by name and nothing else (R41).

**Guard:**

- `tests/transport/test_transport_is_the_only_client_of_common_and_db.py::test_nothing_outside_transport_starts_common_or_db_cli`
- `tests/lib/test_the_root_package_only_dispatches.py::test_the_dispatcher_imports_by_name_only_a_components_entry_point`

**Mark:** absolute.

### R39

`transport` imports only `lib`; no shared layer - `lib`, `common`, `db`, `logging_ops` - imports `transport`. Only an app does.

**Guard:**

- `tests/transport/test_transport_is_the_only_client_of_common_and_db.py::test_transport_imports_only_lib`
- `tests/transport/test_transport_is_the_only_client_of_common_and_db.py::test_no_shared_layer_imports_transport`

**Mark:** absolute. Widened to `db` and `logging_ops` on 2026-09-28 (the operator: *db has no reason to import transport*): `db/queue_message.py` started `db.cli queue-telegram-message` through `transport` to reach the insert it called in-process whenever the process failed. It writes the row in-process now; `db.cli queue-telegram-message` stays for a person at a shell.

### R40

Inside `transport`, one function starts a process: `transport/process.py::execute`.

**Guard:**

- `tests/transport/test_transport_is_the_only_client_of_common_and_db.py::test_one_function_in_transport_starts_a_process`

**Mark:** absolute.

### R41

**The root package holds nothing of its own.** `dbabrain/cli.py` - the `dbabrain` command - only dispatches: `dbabrain <component> ...` to that component's CLI, and the words in its `ALIASES` table (`init`, `guide`, `encrypt-secret`, `ai-key`, `export-data`, `import-data`, `check-credentials`, `key-request`, `key-renew`, `key-status`) to the `common.cli` command of the same name. A command it answers itself belongs to `common` (an operation) or `lib` (a rule).

**Guard:**

- `tests/lib/test_the_root_package_only_dispatches.py::test_the_root_cli_answers_no_command_of_its_own`
- `tests/lib/test_the_root_package_only_dispatches.py::test_the_root_cli_imports_only_lib`
- `tests/lib/test_the_root_package_only_dispatches.py::test_the_root_holds_only_its_entry_point`

- `tests/lib/test_the_root_package_only_dispatches.py::test_the_dispatcher_imports_by_name_only_a_components_entry_point`
- `tests/lib/test_the_root_package_only_dispatches.py::test_every_table_entry_is_a_components_entry_point`

**Mark:** absolute. The dispatcher imports a component's entry point **by name, at dispatch** - `importlib.import_module` on what `APPS` lists and nothing else; a static-import guard could not see that, so the second guard reads the calls. **The `dbabrain.config` module is gone** (2026-09-28): an alias that replaced itself with `dbabrain.lib.config` in `sys.modules`, kept for 33 importers, which moved to `dbabrain.lib.config` the same day; the root holds `__init__.py` and `cli.py` and nothing else. Absolute since 0.24.0 otherwise. Moved out of the root: the five tool-root commands to `common/cli_tool_root.py`, `check-credentials` to `common/cli_check_credentials.py` (its loaders to `lib.data_sources`), `scaffold.py` and `agents_guide.md` to `common`, `levels.py` to `lib`.

### R42

**An app never runs another app's CLI from its code.** What two apps share is a rule (`lib`) or an operation (`common`). Two named exceptions, because running configured command lines is their job: the daemon (`jobs`, `app_commands.json`) and the bot (`telegram`, its command templates) - the lines come from configuration, not from code. MCP's `run-restore entry` starts a restore the same way since 2.2 (1.637): its line is `dbabrain/mcp/catalogue/restore_entry_command.json` (`mcp_restore_entry_command`), configuration the package ships - until then an argv written in `mcp/entry_restore.py`. And `control`'s push gate reads a file through `lib.config_check` (the models) instead of running `backup_restore check-entries`.

**Guard:**

- `tests/tree/test_no_app_runs_another_apps_cli.py::test_an_app_does_not_start_another_apps_cli`
- `tests/tree/test_no_app_runs_another_apps_cli.py::test_the_calls_left_only_shrink`

**Mark:** absolute. Absolute since 0.24.0 - the four calls measured on 2026-09-25 are gone: `telegram`'s alias of `reports.cli`; the bot's SQL task listing (now `lib.sql_task_catalog`); `reports` collecting through `metrics.cli collect` (*a report does not run metrics*); `control worker-create-db-docker` running `sre.cli` in the worker (it builds through `common`, registers with `lib.docker_db_registry`).

### R43

**No two commands, in any CLI, do the same job** (the operator, 2026-09-26). One job is one command; an app that needs the job calls that command. R11 holds the *code* to one place and cannot see two commands reaching the same code from different doors - `control.cli inventory-summary` and `common.cli inventory-summary` both rendered with `lib.inventory_render` until 0.24.0, so R11 held while a person had two commands to learn and keep in step.

**Guard:**

- `tests/tree/test_no_two_commands_do_the_same_job.py::test_a_command_name_in_two_clis_is_a_front_door_two_jobs_or_a_listed_duplicate`
- `tests/tree/test_no_two_commands_do_the_same_job.py::test_a_front_door_hands_its_request_to_the_common_command_of_its_name`
- `tests/tree/test_no_two_commands_do_the_same_job.py::test_the_duplicates_only_shrink`
- `tests/tree/test_no_two_commands_do_the_same_job.py::test_every_listed_duplicate_still_exists`

**Mark:** absolute since 0.24.0 - the guard's `DUPLICATES` is empty.

- A test cannot read what a command does, so it holds what can be counted: every command name across every CLI - an argparse sub-command, one registered from a loop over a literal list (three hidden `backup_restore` commands were, unseen by the first scan), a JSON command in `db.cli`'s table, and `common.cli`'s contract list. A name in two CLIs is an app's **front door** to the `common.cli` command of that name - it finishes the request from the app's `data/` and hands it on, which the guard checks in the code (`sre`'s `create-db-docker`, `move-db-docker`) - or **two jobs sharing a word**, each named (`init`, `user-level`). Anything else is a duplicate.
- **6 duplicates measured 2026-09-26, all resolved the same day** (the operator chose which stays): the inventory summary is `common`'s and the inventory workflow `reports`' (`control`'s two went); this node's clock is `db timezone` (`common`'s went); this node's status is `common self-status` (the bot states the last runs; `db`'s went); verifying a restore is `common verify-restore` (`backup_restore`'s went); and **a SQL Server RESTORE is written once**, in `common/restorestep/sqlserver.py` - `restore-latest` asks `restore-full` / `-diff` / `-log` for each step, the nightly's text byte for byte, and the extra routes went (`common restore-database`, `backup_restore`'s hidden step commands, `restore-by-id` for an SMB entry). `upgrade-config`'s `moved-commands` step rewrites a command line naming one that moved.
- A duplicate under two different names is only found by a person: one found later goes into `DUPLICATES` with the decision it waits on, and the rule is baseline again until it is resolved.
- Not a duplicate: `run-sql` and `run-sqlcmd` (a driver from this node / `sqlcmd` on the SQL Server host); `metric-batch` and `run-sql` (a batch of metric items; each item's SQL is read by `run-sql`'s own `execute_capture` since 0.25.0 - R11's question, answered there).

### R44

**One executor runs everything on a host: `common/remote_exec.py`** (the operator, 2026-09-28: *one way to run anything on a host; no module runs its own*). A command, a script, a stream piped between two hosts, a file over SFTP - each is a `remote_exec` session's `run`, `run_script`, `open_stream` or `sftp`. `common/ssh.py` opens the connection, and only `remote_exec` calls it. R10 keeps the apps off the hosts; this keeps `common` to one way onto them. `common.cli run-cmd` is that executor's command.

**Guard:**

- `tests/common/test_one_executor_runs_everything_on_a_host.py::test_nothing_but_remote_exec_runs_anything_on_a_host`
- `tests/common/test_one_executor_runs_everything_on_a_host.py::test_the_guard_sees_what_it_is_for`
- `tests/common/test_one_executor_runs_everything_on_a_host.py::test_the_executor_is_where_the_primitives_are`

**Mark:** absolute since 0.25.0.

- **Five executors measured 2026-09-28, one left the same day:** `hostcmd` (its own paramiko client, a stdin-fed `bash -s`, a local `subprocess`, its own Windows file upload), `sqlcmd_run` (a local `Popen`, its own SSH channel, a local PowerShell `Invoke-Command`), `backup_copy` / `cli_backup_copy` (paramiko clients of their own), `ssh_relay` (a session's client reached through). `hostcmd` now names the host and steps into its runtime (`parse_host`, `wrap`); `sqlcmd_run` builds the `sqlcmd`; the copy and the relay pipe their bytes through `open_stream`.
- **What the one executor learned from them:** a script travels as a **file** - private to the login, run with stdin closed, removed - never the shell's stdin, where a `docker compose exec` in it swallowed the rest of the script (1.65); output can be handed on line by line (`run(on_output=...)`, a restore's `NN percent processed`); a command cut off at its deadline is `RemoteCommandTimeoutError`, not a connect that never happened; WinRM with no login runs as the node's own identity.
- **The file copy had grown an executor of its own again (found 2026-11-11, 1.338):** `common/filecopy.py` opened its `cat` channels, ran its `stat` and raised the re-key limit through paramiko itself (seven calls, from 0.37.0), and `common/repoencrypt.py` opened an SFTP client the same way - the guard was not among the files run when that code landed. The calls are `remote_exec`'s now (`stream_on`, `channel_on`, `sftp_on`, `raise_rekey_limits`, each given the session's own connection); held by `tests/common/test_a_copy_moves_its_bytes_through_the_executor.py`.
- A **local tool** is not a host reach and not this rule's: `smbclient` / `cmdkey` (`common/smb.py`), a metric's own script (`metric_batch`), the 8i bridge (`oracle_bridge`).

### R45

**`common` opens no runtime store** - the store is `db`'s (ORD 01). Every table `common` would want to write belongs to a command in `db.cli`; `common` reaches databases only as the *targets* a request names. It does write `data/store_config.json` when `init` scaffolds a node - a configuration file, not the store.

**Guard:**

- `tests/tree/test_import_boundaries.py::test_common_imports_only_common_and_lib`
- `tests/tree/test_common_layers.py::test_a_common_module_reads_no_local_state_unless_it_is_listed`
- `tests/common/test_a_common_command_works_from_its_request_alone.py::test_an_operation_runs_from_a_complete_request_on_a_broken_configuration`

**Mark:** absolute. The first stops an import of `db`; the second lists every module that reads local state, the store's configuration included; the third runs every operation on a root whose `store_config.json` is present and unreadable. Carried here on 2026-09-28 from the old standing conformance report, whose rule 11 it was, when that file was retired.

## 2. The `common.cli` contract

### R13

Every `common.cli` command takes one JSON object - inline, `@file` or `-` for stdin - never flags for the payload.

**Guard:**

- `tests/common/test_common_cli_json_contract.py::test_a_json_array_is_refused_by_every_command`
- `tests/common/test_common_cli_json_contract.py::test_the_command_list_matches_the_dispatcher`

**Mark:** absolute.

### R14

A request that carries a password is taken on stdin only, never argv.

**Guard:**

- `tests/common/test_common_cli_json_contract.py::test_a_stdin_only_command_refuses_the_other_forms_and_says_why`
- `tests/common/test_the_agent_guide_names_only_real_commands.py::test_the_guide_never_teaches_a_secret_on_the_command_line`

**Mark:** absolute.

### R15

Every `common` and `db` command answers in one envelope - `success`, `operation`, `message`, `error`, `error_kind`, `data`, `metrics` - with nothing else on stdout, and an exit code that summarises `success`. `error_kind` (0.26.0) is `null` on success and one of `lib.errors.KINDS` on failure, so a caller decides by the kind, never by the sentence.

**Guard:**

- `tests/common/test_common_cli_response_shape.py::test_a_command_answers_in_the_response_envelope`
- `tests/common/test_common_cli_response_shape.py::test_nothing_is_printed_in_front_of_the_json`
- `tests/lib/test_every_json_the_tool_reads_or_writes_is_described.py::test_the_envelope_is_exactly_what_the_response_builder_writes`
- `tests/common/test_a_common_command_works_from_its_request_alone.py::test_a_broken_configuration_is_answered_in_the_envelope_never_a_traceback`

**Mark:** absolute. An unexpected error is answered in the envelope too (`common/cli.py::main`).

### R16

**Every `common.cli` request and answer is described in the reference** (`shared_config_objects.json`): one `input_` and one `output_` entry per command, every key a parser reads is a described field, every described field is a key its module names.

**Guard:**

- `tests/lib/test_every_json_the_tool_reads_or_writes_is_described.py::test_every_command_is_described_by_exactly_one_entry_of_each_kind`
- `tests/lib/test_every_json_the_tool_reads_or_writes_is_described.py::test_every_key_a_request_parser_reads_is_a_described_field`
- `tests/lib/test_every_json_the_tool_reads_or_writes_is_described.py::test_every_described_field_is_a_key_its_module_names`
- `tests/common/test_a_common_command_works_from_its_request_alone.py::test_every_key_a_successful_answer_carries_is_described`
- `tests/common/test_an_answer_that_needs_a_server_is_checked_against_a_fake_one.py::test_every_command_named_answered_is_answered_by_a_test_here`
- `tests/control/test_cli_types_match_the_reference.py::test_the_request_and_answer_types_are_the_reference_rendered`
- `tests/transport/test_answers_are_read_by_the_keys_they_carry.py::test_no_answer_is_read_under_a_key_it_does_not_carry`

**Mark:** absolute since 0.25.0 - the guard's `ANSWER_NOT_YET_SEEN` is empty (60 when 0.24.0 shipped).

- **Requests.** Every key a parser reads is a described field, and every described field is a key its module names.
- **Answers: every command.** Every key a real successful answer carries must be a described field. Only a real answer shows such a key, so the check runs on real answers: the R09 guard's - with nothing configured, on a root `init` wrote (each on a copy of its own, after the steps that give it something to edit), or run here and as a dry run - and, for a command that needs a server, `tests/common/test_an_answer_that_needs_a_server_is_checked_against_a_fake_one.py`'s: in-process, every line of the command's own code, with only the driver's connection and the host session's transport faked (0.25.0). Every command answers through one or the other, so a new command comes with its run; the guard's `ANSWER_NOT_YET_SEEN` is empty and held equal to what the runs show, so a run that stops succeeding fails it.
- A command whose job is the store (R09's first kind) is answered from a store of the test's own: `rotate-password` reads an inventory, `users.json` and an encrypted store written on the test's root, never the checkout's `data/`. A share (`smb-*`) is reached by this node's own `smbclient` / `cmdkey`, faked where `common.smb` starts them.
- Found by the answer check in 0.24.0, and described: `check-references` answering `data_dir`, `list-backup-files` answering `unreadable`, `timezone` answering `config_error`.
- Found by it in 0.25.0: 16 answer keys the reference did not describe (the ten of `backup-database`'s plan, three of `check-secret-literals`, `inventory-summary`'s `file`, `move-db-docker`'s `ok` and `copy-schema`'s `mode`), and three bugs a successful answer had never been run far enough to show.

### R48

**Every error carries its kind; nothing raises a bare `RuntimeError`.** An exception class derives from a base in `lib.errors` - `RequestError`, `ConfigError`, `NotConfigured`, `Refused`, `Unreachable`, `OperationFailed`, or `DbaBrainError` with its `kind` - while keeping the built-in it was (`RuntimeError`, `ValueError`, `OSError`), so no existing `except` changes; a raise site raises the kind it is (`InvalidConfig` / `InvalidRequest` where a `RuntimeError` was raised). The kind is what `common.cli` answers as `error_kind` (R15) and what `lib.common_cli.CommonCliError.kind` hands the app.

**Guard:**

- `tests/lib/test_error_kinds.py::test_every_exception_class_has_a_kind`
- `tests/lib/test_error_kinds.py::test_no_bare_runtime_error_is_raised`
- `tests/lib/test_error_kinds.py::test_a_module_error_keeps_the_built_in_it_was`
- `tests/lib/test_error_kinds.py::test_common_cli_answers_an_exception_with_its_kind`

**Mark:** absolute since 2026-10-02 (`audits/20261002_audit_typed_requests_and_errors.md`): 123 classes given a kind and 191 bare `RuntimeError` raises converted in one pass; the two deliberate exceptions - the console's HTTP refusal (control flow with a status) and the daemon's stop signal (a `BaseException`) - are named in the guard.


### R49

**A `common.cli` request is held to its reference before the command reads it** - refused since 0.27.0, everything the model does not accept since 2.2 (see the mark). The reader (`common/cli_request.py::_read_json_request`, called through `cli.main`) validates the request with its command's strict pydantic model (`lib.models`, rendered from the `input_` entry of the **packaged** reference by `request-types --write`; `lib.request_check`, never a node's `data/` copy - R09). A value of the wrong kind or out of its range, a required field left out, an undeclared key and an older spelling are refused with the field named and `error_kind` `request` (R15, R48); a blank text is a value, held to its declaration. Every refused finding is also written, one JSON line each, into the file `DBABRAIN_REQUEST_CHECK_LOG` names. A successful answer of a command in `models.COMMAND_ANSWERS` is held to its `output_` model the same way (`lib.response.emit`): one that breaks it is answered as a failure of kind `internal` naming the fields.

**Guard:**

- `tests/lib/test_a_request_is_checked_against_the_reference.py::test_a_value_of_the_wrong_kind_is_refused_naming_the_field`
- `tests/lib/test_a_request_is_checked_against_the_reference.py::test_a_required_field_left_out_is_refused_as_missing`
- `tests/lib/test_a_request_is_checked_against_the_reference.py::test_an_unknown_key_is_refused_and_written_to_the_log`
- `tests/lib/test_a_request_is_checked_against_the_reference.py::test_an_older_spelling_is_refused_naming_it`
- `tests/lib/test_a_request_is_checked_against_the_reference.py::test_the_reference_is_the_packaged_copy_never_a_node_s_data`

**Mark:** absolute since 0.27.0 (`lib.request_check.REFUSING` on, the operator's word of 2026-10-05; the 0.26.0 soak node's 24 hours of real requests held no `value` or `missing` finding). It shipped refusing on 2026-10-03 and the first node to run it refused every SQL task within a minute: the reference called `run-sql`'s `capture` a boolean, the runner sends `"all"` - the reference was wrong, and the suite could not see it, since most app tests fake the transport. So every finding was measured into `DBABRAIN_REQUEST_CHECK_LOG` until a node's log of real requests held no `value` or `missing` finding. Unknown keys and deprecated spellings were still measured, not refused, until 2.2 (the operator, 2026-12-16: *strict pydantic models in and out, no fallback of any kind*), which removed the switch and the measuring mode: the reference became the models, an unknown key and an older spelling are refused, a blank is no longer read as "not given", and `tests/lib/test_what_the_apps_send_is_what_the_reference_accepts.py` holds what the apps send to the same models before a node sees it.

## 3. Configuration and data

### R17

Every configuration file, and every record a person edits, is described in the reference, under its own id; no two entries describe the same fields.

**Guard:**

- `tests/lib/test_every_json_the_tool_reads_or_writes_is_described.py::test_every_config_file_the_catalogue_names_is_described`
- `tests/lib/test_every_json_the_tool_reads_or_writes_is_described.py::test_no_two_objects_describe_exactly_the_same_fields`
- `tests/lib/test_the_reference_describes_every_record_a_person_edits.py::test_a_misspelled_key_on_a_whole_record_is_reported`

**Mark:** absolute.

### R18

The reference's three copies (`dbabrain/common/catalogue/`, `data/` and `data/*.example.json`) are the same document.

**Guard:**

- `tests/lib/test_shared_config_objects_reference.py::test_all_three_copies_are_the_same_bytes`

**Mark:** absolute. The copies that exist are compared (a public tree has two).

### R19

Configuration is data: a threshold, target, route, schedule or policy lives in `data/*.json`, never as a literal in code.

**Guard:** review

**Mark:** review.

### R20

A shared config object (`time_window`, `notify`, `cleanup_retention`) is parsed once, in `lib`. A per-app copy is a bug - and so is a read of one of its fields straight from the JSON, which skips every default and meaning the parser holds (a missing `repeat_interval` is `None` instead of the default; `-1`, manual only, is a number like any other).

**Guard:**

- `tests/tree/test_no_duplicate_definitions.py::test_no_new_definition_is_duplicated`
- `tests/tree/test_a_shared_config_object_is_read_only_through_lib.py::test_no_module_outside_lib_reads_a_time_window_field_it_did_not_already`
- `tests/tree/test_a_shared_config_object_is_read_only_through_lib.py::test_the_reads_left_only_shrink`

**Mark:** absolute since 2026-09-28. The duplicate-name guard could not see a parse that is not a function; the field-read guard, written that day, measured **24 reads of a `time_window` field in 7 files outside `lib`** - displays and status reports (`self_status`, `webhost`, the bot's task listing, `ops_status`, `server_report`) and the two registrars' answers - plus two in the 0.22.0 inventory migration once `timeout` was counted. All go through `lib.time_window.window_of` now, and the registrars' own validator of the same rules (`config_admin.normalize_time_window`) asks `parse_time_window_config` instead of re-checking integers and the manual `-1` itself. A read on a window is counted; a dict a module built under the same key name, and a write, are not.

### R21

`server_id` is the only key for a machine: one machine, one id; group and join on it, never on an ip.

**Guard:**

- `tests/tree/test_a_machine_has_one_server_id.py::test_every_record_has_a_server_id_and_none_is_used_twice`
- `tests/common/test_instance_add.py::test_a_duplicate_server_id_is_refused_rather_than_overwritten`
- `tests/metrics/test_metric_collection_parallelism.py::test_two_metrics_of_one_server_and_one_category_are_never_in_flight_at_the_same_time`

**Mark:** absolute - for the inventory and the registrar (guarded since 0.24.0). *Never joining on an ip* is R46's, read in review.

### R46

Group and join on `server_id`, never on an ip: two instances share an address, and an address moves.

**Guard:** review

**Mark:** review - no test can see every join. Split from R21 on 2026-09-28, so that R21's mark says only what its guards hold.

### R22

Every runtime-store table has its keys - primary, foreign, unique. A configuration row is switched off, never deleted.

**Guard:**

- `tests/db/test_store_tables_have_their_keys.py::test_every_store_table_has_a_primary_key`
- `tests/db/test_store_tables_have_their_keys.py::test_no_code_deletes_a_configuration_row`
- `tests/db/test_archive_tables_take_their_keys.py::test_a_new_store_declares_both_keys`
- `tests/db/test_every_store_column_has_its_type.py::test_an_id_held_twice_by_the_same_row_is_kept_once_and_one_that_differs_stops_the_table`

**Mark:** absolute (code) - for what the code creates and deletes. The guard's first run (0.24.0) found `job_runs_history` and `metric_results_archive` keyless; a store made since declares both, keyed by the id each row kept (`log_id`, `result_id`). 2.0.0: the operator, 2026-12-03 - *every table has a primary key, SQLite and PostgreSQL*: the guard builds every store (it built four, and missed `app_command_requests_history`, keyless by design until then and keyed by `request_id` since).

- **2.0.0:** a SQLite store keys its archives when it is initialized, a PostgreSQL one by `db migrate-types` (which every 2.0.0 store needs first) - `tests/db/test_archive_tables_take_their_keys.py::test_a_sqlite_store_made_before_is_keyed_when_it_is_initialized`. Before 2.0.0, on a store made before 0.24.0 (the requests' archive: before 2.0.0): the archives stayed keyless until `python -m dbabrain.db.cli archive-keys --apply` runs on it. `CREATE TABLE IF NOT EXISTS` changes nothing that exists, and no app does it on starting: a long-running store's archive is millions of rows, adding the key reads every one, and one duplicated id would fail it. The command reports first - rows, missing ids, duplicate ids - and keys only a table it found clean. See [`01_runtime_store.md`](./01_runtime_store.md).

### R23

"Not configured" is a state, not a failure: every shipped app command runs on an empty install and says what is missing.

**Guard:**

- `tests/jobs/test_every_app_command_runs_on_an_unconfigured_install.py::test_each_job_exits_cleanly_with_nothing_configured`

**Mark:** absolute.

## 4. Behaviour every engine and app keeps

### R24

SQL Server is reached in `master` unless a database is named; a target's `db_name` / `service_name` is a label, never a database.

**Guard:**

- `tests/metrics/test_common_db_connect.py::test_sqlserver_connects_to_master_even_if_the_inventory_names_something_else`
- `tests/sql_tasks/test_a_sql_task_connects_first_and_asks_the_server_on_failure.py::test_no_database_on_sql_server_is_master`

**Mark:** absolute.

### R25

`cmd_access.method: "local"` pointed at another machine is refused - it would report this machine under that one's name.

**Guard:**

- `tests/common/test_local_method_guard.py::test_local_pointed_at_another_machine_is_refused`

**Mark:** absolute.

### R26

One bad target never aborts a scan: it is recorded on that target and the rest run.

**Guard:**

- `tests/metrics/test_metric_targets.py::test_a_broken_cmd_access_does_not_take_the_other_targets_down`

**Mark:** absolute.

### R27

A value from a chat or a config file is bound, never pasted into SQL; where it must be text (a SQL*Plus substitution) it is checked first.

**Guard:**

- `tests/common/test_sql_task_parameters.py::test_the_value_is_bound_and_never_written_into_the_sql`
- `tests/lib/test_an_oracle_or_postgresql_task_binds_its_parameters_by_name.py::test_a_colon_name_is_bound_and_an_ampersand_name_is_substituted_on_a_direct_oracle`
- `tests/telegram/test_legacy_oracle.py::test_a_parameter_value_that_could_change_the_statement_is_refused`

**Mark:** absolute.

### R28

Telegram severity marks are applied once, centrally, from the header line; producers never tag, and a message is split under Telegram's 4096 characters.

**Guard:**

- `tests/telegram/test_telegram_severity_emoji.py::test_severity_is_read_from_the_header_not_the_body`
- `tests/telegram/test_telegram_severity_emoji.py::test_an_over_long_message_is_split_and_the_tag_leads_the_first_part`

**Mark:** absolute.

### R29

The Telegram queue marks, acts on and updates one row per call - never a batch.

**Guard:**

- `tests/telegram/test_the_telegram_queue_moves_one_row_at_a_time.py::test_each_message_is_marked_sent_before_the_next_one_is_touched`

**Mark:** absolute. Guarded since 0.24.0: the store is read at the moment each message goes out.

### R30

A scheduled `async` run never repeats a job another run has started or finished; it claims each unit of work.

**Guard:**

- `tests/backup_restore/test_an_async_run_never_repeats_a_job_another_run_finished.py::test_a_scheduled_backup_does_not_repeat_a_job_another_run_finished`
- `tests/backup_restore/test_an_async_run_never_repeats_a_job_another_run_finished.py::test_a_scheduled_sql_scan_does_not_repeat_a_task_another_scan_finished`

**Mark:** absolute.

### R47

A restore names its target - `target_server_id`, and for an in-place restore `target_container`, `target_visible_dir` and, on SQL Server, `env.MSSQL_PORT`. Nothing about the target is derived from the source, and a target that is the source instance is refused before any step.

**Guard:**

- `tests/backup_restore/test_a_restore_never_takes_the_source_as_its_target.py::test_the_source_container_is_refused_as_the_target`
- `tests/backup_restore/test_a_restore_never_takes_the_source_as_its_target.py::test_the_guard_runs_before_any_step`
- `tests/backup_restore/test_a_restore_never_takes_the_source_as_its_target.py::test_no_port_is_guessed`
- `tests/backup_restore/test_a_restore_never_takes_the_source_as_its_target.py::test_the_host_block_never_falls_back_to_the_source`

**Mark:** absolute - the owner's decision of 2026-10-01 (review 0.25.0, B4.5 / G2). Before it, an entry with only `target_container` meant "a container on the source host", and the SQL Server plan connected to the source host's own port and ran `RESTORE ... REPLACE` on the source instance.

### R50

**A record states every fact that says which thing is acted on; one that leaves a fact to a default is refused where it is used**, naming the field - and alone: the rest of a scan runs (R26). The facts (`lib.stated_facts`): an instance reaching its host states `platform`, and over SSH `cmd_access.auth_type`; an instance with an engine states `port`, a PostgreSQL / MySQL one `database_name`, an Oracle one `service_name`; a script SQL Server restore states `env.MSSQL_USER`; an SMB (SQL Server) restore states its databases - `database_mappings`, or `restore_all_databases: true` for every one on the share under its backup's name - and into a container `target.sqlcmd_path`, and with a certificate API its `certificate_api_token_ref`. PostgreSQL and Oracle restores are script-driven and restore the instance. Where each is held: a connection (`request_fill.connection_from` / `sql_connection` - SQL tasks, the apps' `run-sql`), reaching a host (`request_fill.host_access`, `sre.remote`), a metric target (its SQL or host metrics fail, the scan runs), the two restore loaders (an active entry refuses the file, an inactive one is kept out with its reason), the restore plan; `instance-add` and `remote-credential-add` write no such active record, and `check-objects` counts each as a violation. Since 0.39.0 (1.366) a backup or restore record also states every field that decides what its run does (`lib.restore.stated`: the switch, the window's three intervals, the notify rules, a restore's checks and copy, a share-driven target's instance and timeouts, a backup's scrub): one that leaves a field out still loads, is refused inside its own run naming the field and what it decides, and `upgrade-config` writes the value it had been running on; the code reads no such value through a literal default of its own (1.518, the guard lists each remaining site and why it is not configuration). **A backup field is stated in one place** (1.518): an entry's on the entry, a job's on the job, read there only - one on the wrong record is refused inside that job's run, naming where it goes.

**Guard:**

- `tests/lib/test_a_record_that_leaves_a_fact_to_a_default_is_refused.py::test_check_objects_counts_them_as_violations`
- `tests/lib/test_a_record_that_leaves_a_fact_to_a_default_is_refused.py::test_a_connection_is_never_built_on_a_default_port`
- `tests/lib/test_a_record_that_leaves_a_fact_to_a_default_is_refused.py::test_a_host_is_never_reached_on_a_guess`
- `tests/lib/test_a_record_that_leaves_a_fact_to_a_default_is_refused.py::test_one_metric_target_with_a_gap_fails_alone`
- `tests/lib/test_a_record_that_leaves_a_fact_to_a_default_is_refused.py::test_a_restore_plan_never_logs_in_as_sa_on_its_own`
- `tests/lib/test_a_record_that_leaves_a_fact_to_a_default_is_refused.py::test_instance_add_refuses_an_oracle_target_with_no_service`
- `tests/lib/test_a_record_that_leaves_a_fact_to_a_default_is_refused.py::test_the_shipped_examples_state_every_fact`
- `tests/backup_restore/test_every_backup_and_restore_field_is_stated.py::test_the_workflow_refuses_it_inside_that_entrys_run_naming_what_each_decides`
- `tests/backup_restore/test_every_backup_and_restore_field_is_stated.py::test_the_backup_run_refuses_that_job_before_anything_reaches_the_host_and_runs_the_rest`
- `tests/backup_restore/test_every_backup_and_restore_field_is_stated.py::test_after_the_upgrade_every_record_states_every_field_and_a_second_run_writes_nothing`
- `tests/backup_restore/test_each_backup_field_is_stated_in_one_place.py::test_a_job_never_reads_its_entrys_folder_through_its_own_copy`
- `tests/backup_restore/test_each_backup_field_is_stated_in_one_place.py::test_a_misplaced_field_is_refused_in_the_jobs_own_run_saying_where_it_goes`
- `tests/backup_restore/test_no_backup_or_restore_value_is_left_to_a_literal_default.py::test_no_backup_or_restore_value_is_read_through_a_new_literal_default`

**Mark:** absolute since 0.27.0 - the owner's decision of 2026-10-01 (review 0.25.0, G3 phase 2) and the operator's word of 2026-10-06 (*add the full configuration - code that guesses for itself gets it wrong easily*). 0.26.0 reported these records as `fallback` notices so a node could be completed first; the worker's and the master's `check-objects` read 0 of them before this was switched on. What this rule does not cover yet: a `common.cli` request built by hand, whose own defaults (an SSH block's `auth_type`, `sqlcmd`'s path in a container, a default port) are the request contract's (R49) - the apps no longer reach them with a record that states nothing. The backup and restore commands left that list in 1.518: `list-backup-files` (Oracle, PostgreSQL), `restore-full` / `-diff` / `-log`, the Oracle import and `verify-restore` refuse a request without its limits, which `restore-by-id` and `prune` hand from the entry.

### R52

**No secret enters through MCP, and none leaves.** A request over MCP is written by the model, so a
secret in it came through the chat - and on way 2 through the relay (the operator, 2026-11-14: *no
secret goes in through MCP*). A request carrying one - a key in `lib.mcp_tools.SECRET_KEYS` anywhere in
it, or `secret-set` / `ai-key`'s `value` - is refused before anything runs, without echoing it, and
says where it is typed instead: on the node (`secret-set`, `ai-key`), then named by its reference
(`password_ref`). A command that over MCP could only be refused is not offered. A login the node
completes from its own store is not such a secret. Going out, every answer is redacted
(`lib.redaction`) and the completed request is never handed back.

**Guard:**

- `tests/mcp/test_no_secret_enters_through_mcp.py::test_a_request_carrying_a_password_is_refused_before_it_runs_and_says_where_to_type_it`
- `tests/mcp/test_no_secret_enters_through_mcp.py::test_a_command_that_could_only_be_refused_is_not_a_tool`
- `tests/mcp/test_no_secret_enters_through_mcp.py::test_every_request_field_that_looks_like_a_secret_is_judged`
- `tests/mcp/test_claude_reaches_dbabrain_through_mcp.py::test_no_secret_value_and_never_the_filled_request_reaches_the_model`

**Mark:** absolute since 0.39.0.

### R53

**On a worker the passphrase is in no environment, argv or file; it is read through `secret_text`
only.** The worker's daemon holds it in memory and answers its children through the secret broker
(`DBABRAIN_SECRET_SOCKET`, [03](./03_app_command_daemon.md#the-secret-broker-no-child-holds-the-passphrase-200)):
a child's environment names the socket and carries no passphrase, and `secret_text.resolve_key()`
gives it a stand-in that only the daemon seals and opens with. So nothing reads `DBABRAIN_SECRET_KEY`
out of the environment but `lib.secret_text` - on a worker it is empty, and a reader of its own
finds nothing and stops. A script run on a host - the worker's or a database's - takes a secret on
its stdin, never in its text: the script is a file on that host's disk while it runs. A master may
run clear (plan `audits/20261202_plan_worker_sealed_at_rest.md`, section 0) and is not held to this.
In memory while dbabrain runs, and nowhere once it stops: the daemon dumps no core and its own user
cannot read its memory, a passphrase waiting in the unlock file is removed at stop, and a secret
that must be a file for a moment goes to a tmpfs (`lib.secret_temp`).

**Guard:**

- `tests/lib/test_the_passphrase_is_held_by_the_daemon_alone.py::test_only_secret_text_reads_the_passphrase_out_of_the_environment`
- `tests/lib/test_the_passphrase_is_held_by_the_daemon_alone.py::test_the_store_opens_and_is_written_through_the_broker`
- `tests/lib/test_jobs_daemon.py::test_with_its_broker_running_the_daemon_gives_no_child_the_passphrase`
- `tests/common/test_a_script_is_a_file_never_the_shells_stdin.py::test_a_secret_handed_as_stdin_reaches_the_channel_and_never_the_placed_file`
- `tests/common/test_a_script_is_a_file_never_the_shells_stdin.py::test_an_ssh_script_names_its_env_and_carries_the_values_on_stdin`
- `tests/control/test_deploy_code_ships_the_code_only.py::test_the_passphrase_is_in_no_script_on_no_argv_and_not_on_the_echoed_line`
- `tests/jobs/test_a_stopped_worker_leaves_no_secret_behind.py::test_the_daemon_sweeps_the_unlock_file_on_its_way_out`
- `tests/jobs/test_a_stopped_worker_leaves_no_secret_behind.py::test_the_daemon_guards_its_memory_before_it_holds_the_passphrase`
- `tests/jobs/test_a_stopped_worker_leaves_no_secret_behind.py::test_an_smb_login_file_is_written_into_the_secret_folder`

**Mark:** absolute since 2.0.0 - the operator, 2026-12-02: *the environment too - no key, no
password, no config exposed on the worker*; and *the key in RAM so the worker can run is fine, but
once dbabrain is stopped no key is exposed, and while it runs only in RAM*.

### R54

**A sealed worker keeps no clear file on a disk; every write goes back sealed.** A node naming
`DBABRAIN_SEALED_TREE` has its configuration, data, assets, instance bundles and evidence on disk
only as the sealed tree; the clear files are in `tmpfs` folders, opened at unlock, and the daemon
refuses to start when one of them is not a `tmpfs` or a clear `config.json` sits on the
container's layer. A file is written through `lib.json_io.atomic_write_text`, which seals it in
the same call; the daemon's backstop seals what a writer changed around it, and says so, a warning
being a writer to move onto the shared one. The master seals what it sends a sealed worker and opens
what it reads from one on its own side (`control.sealed_worker`): no clear file of the tree crosses
the wire to it ([03](./03_app_command_daemon.md#a-sealed-worker-its-files-in-memory-sealed-on-disk-200)).

**Guard:**

- `tests/lib/test_a_sealed_worker_keeps_its_files_in_memory.py::test_a_clear_folder_on_a_disk_is_refused_before_anything_opens`
- `tests/lib/test_a_sealed_worker_keeps_its_files_in_memory.py::test_a_sealed_daemon_opens_its_tree_before_it_reads_its_configuration`
- `tests/lib/test_a_sealed_worker_keeps_its_files_in_memory.py::test_config_json_is_a_link_into_memory_and_a_clear_one_on_disk_is_refused`
- `tests/lib/test_a_sealed_worker_keeps_its_files_in_memory.py::test_a_write_through_the_shared_writer_is_sealed_in_the_same_call`
- `tests/lib/test_a_sealed_worker_keeps_its_files_in_memory.py::test_a_write_around_the_writer_is_sealed_by_the_pass_and_said`
- `tests/lib/test_a_sealed_worker_is_written_sealed_and_read_opened.py::test_a_pushed_file_lands_sealed_and_no_clear_copy_reaches_the_worker`
- `tests/lib/test_a_sealed_worker_is_written_sealed_and_read_opened.py::test_a_sealed_folder_without_a_manifest_is_refused`
- `tests/lib/test_a_sealed_worker_is_written_sealed_and_read_opened.py::test_deploy_code_runs_its_one_off_containers_through_the_runner_on_a_sealed_worker`

**Mark:** absolute since 2.0.0 - the operator, 2026-12-02: *on the worker the json files, the
data, the secrets, even the sql, py, metric sql files must all be encrypted*.

### R55

**Every store column is declared once, with its type and its limit; every stored moment is UTC.** A
moment is `TIMESTAMPTZ`, a flag `BOOLEAN`, a number with a fraction `NUMERIC(p, s)`, a document `JSON`,
a name, code or path `VARCHAR(4000)`; only free text (an answer, an error, a command's output) is a bare
`TEXT`. PostgreSQL takes the types as written and SQLite as its own storage classes
(`backend.SqliteConnection`); both read back in one shape - a moment as UTC `...Z` text, a flag as 0/1 -
so no app reads two. A moment is stored in UTC with nothing else beside it: a restore asked for the
newest records the moment it was asked, with `latest`; a moment read in a source server's clock is moved
by that server's offset, or stored empty, never guessed. A PostgreSQL store made before is refused by every
store until `db.cli migrate-types` has moved it ([01](./01_runtime_store.md#typed-columns-200-1504)).

**Guard:**

- `tests/db/test_every_store_column_has_its_type.py::test_no_column_is_declared_as_bare_text_unless_it_is_free_text`
- `tests/db/test_every_store_column_has_its_type.py::test_every_moment_column_is_a_timestamptz`
- `tests/db/test_every_store_column_has_its_type.py::test_the_flags_the_backend_sends_as_booleans_are_exactly_the_boolean_columns`
- `tests/db/test_every_store_column_has_its_type.py::test_a_postgresql_store_made_before_is_known_by_its_schema_meta`
- `tests/backup_restore/test_a_restore_records_its_moments_in_utc.py::test_a_moment_that_states_no_offset_is_refused_not_taken_for_utc`
- `tests/backup_restore/test_a_restore_records_its_moments_in_utc.py::test_a_latest_restore_records_the_moment_it_was_asked_and_says_latest`

**Mark:** absolute since 2.0.0 - the operator, 2026-12-03: *PostgreSQL must store a proper timestamptz for
every datetime column* and *every column with its type and a clear limit, done in the DB backend*.

### R56

**No password, key or token is ever an argument of another program.** A command line is readable by
every user of the machine (`ps`, Task Manager, `/proc/<pid>/cmdline`) and stays in shell history and
audit logs. A secret handed to another program goes on its stdin, in a file only its owner reads and that
is removed when the call returns (`smbclient -A`), or through an API in this process: a Windows login for
a share is written by `CredWriteW`, never by `cmdkey /pass:` ([13](./13_common.md)).

**Guard:**

- `tests/common/test_no_secret_reaches_a_command_line.py::test_no_program_is_started_with_a_secret_in_its_arguments`
- `tests/common/test_no_secret_reaches_a_command_line.py::test_smbclient_reads_the_password_from_its_own_file_never_an_argument`
- `tests/common/test_no_secret_reaches_a_command_line.py::test_a_windows_login_is_registered_without_starting_a_program`

**Mark:** absolute since 2.88.31 - the operator, 2026-12-08: *never expose the pass key - and a test must
catch it, any case that breaks the principle is known at once.*

### R57

**A plain backup never stays at its source.** A backup goes to the repository, is encrypted there, and its
plain file is released at the database server once the encrypted copy is proven (`offload_delete_source`,
by `delete-verified-file` with every fact held); how long a backup is kept is the repository's
retention, never the database server's disk. The release reaches every host dbabrain reaches - a Windows
Server 2003 host (`wmi`, no PowerShell) has its file deleted over its drive's share. The exception is
RMAN: it owns its pieces and deletes them itself, so an RMAN Oracle entry never releases one by file; an
export's dump (`exp` / `expdp`) is released like any file ([08](./08_backup_restore_app.md)).

**Guard:**

- `tests/common/test_a_plain_backup_never_stays_at_its_source.py::test_every_active_backup_entry_offloads_its_files_to_the_repository`
- `tests/common/test_a_plain_backup_never_stays_at_its_source.py::test_every_active_backup_entry_encrypts_its_repository_copies`
- `tests/common/test_a_plain_backup_never_stays_at_its_source.py::test_every_active_backup_entry_releases_its_catalogued_files_at_the_source`
- `tests/common/test_a_plain_backup_never_stays_at_its_source.py::test_every_way_dbabrain_reaches_a_host_has_its_way_to_delete_there`
- `tests/common/test_a_plain_backup_never_stays_at_its_source.py::test_a_file_whose_every_fact_matches_is_deleted_over_the_share_and_looked_for_again`
- `tests/common/test_a_plain_backup_never_stays_at_its_source.py::test_an_export_entry_releases_its_dump_at_the_source`
- `tests/common/test_a_plain_backup_never_stays_at_its_source.py::test_an_rman_entry_never_releases_a_piece_by_file`

**Mark:** absolute since 2.88.31 - the operator, 2026-12-08: *the plain file must be deleted, nobody may
reach it; keep it on the repository - that is how dbabrain backs up.*

### R58

**The metrics engine names no metric and grades no row.** What one metric means - how its rows are graded, what it compares with an earlier read, what it reports once - is in that metric's own file: a SQL statement, a script, a `store` metric that is handed earlier results of the store (`store_reads`), or a `grader` file run on the node with what the node measured around the item (the clocks: the window `metric-batch` timed and the node's offset from the reference). What a metric's file needs is declared in the catalog (`collector_env`, `sql_settings` - a target's own over both - `target_env`, `store_reads`, `grader.node_reads`) and the engine only hands it over. Where a metric sits in its batch is a catalog flag (`gates_the_batch`), never a code in the engine. Telling an event once is the reports' job, not the collector's ([04](./04_metrics_engine.md#store-reads-a-metric-that-reads-earlier-results-210)).

**Guard:**

- `tests/metrics/test_the_metrics_engine_names_no_metric_and_grades_no_row.py::test_the_engine_names_no_metric_of_the_catalog_but_the_listed_ones`
- `tests/metrics/test_the_metrics_engine_names_no_metric_and_grades_no_row.py::test_the_engine_sets_no_row_status_outside_the_listed_functions`
- `tests/metrics/test_the_metrics_engine_names_no_metric_and_grades_no_row.py::test_every_exception_listed_is_still_there_so_the_list_only_shrinks`

**Mark:** absolute (code) since 2026-12-11 - baseline when it was written the same day (the operator: *after standardizing this, fix the metrics that need the previous result*), with the clocks and POSTGRES_REPLICATION's replica count named in the guard; both moved the same day (the clocks to `metrics/collectors/graders/clock.py`, an 8i reading's zone through `store_reads`; the replica count into `050_postgresql_replication.sql` as `sql_settings`), and the guard's lists are empty. A node catalog or inventory written before carries `report_policy.clock` / `metrics.expected_replica_count`, read by nothing: `upgrade-config` (`metric-inputs`) moves them.

### R59

**Each `db_instance` field states, for each `db_type`, whether a record of that engine needs it - and a machine's own facts are fields of its instance, stated once there.** The table is the reference's (`describe-object db_instance`: each field's `required_by`, one term per engine - `required`, `required_on_host` (an engine on the host itself, no `container_name`), `optional`, `not_used` - and the entry's `required_by_terms`), and `lib.instance_fields.TABLE` is the same table, held equal by the guard. Two readers hold it: `instance-add` writes no active record with a gap, naming every one, and `check-objects` counts each gap of an active record as a violation (`missing`, or `value` for a field its engine does not use); an inactive record is held again when it is switched on. A machine's facts - Oracle's home and SID, PostgreSQL's data directory, binaries and port - are the target instance's (`oracle_home`, `instance_name` / `sid`, `pg_data_dir`, `pg_bin_dir`, `port`): a restore reads them there and nowhere else, and an entry whose `env` restates one is refused in its run (`check-objects` names it too) - nothing is looked for on the host (2.2, item 1.604: an `imp` onto an Oracle RAC node found no `sqlplus`, as an SSH login reads no profile and nothing had asked the instance for its home).

**Guard:**

- `tests/lib/test_each_instance_field_states_what_each_engine_needs.py::test_every_field_names_a_term_for_every_engine_and_none_is_left_out`
- `tests/lib/test_each_instance_field_states_what_each_engine_needs.py::test_the_reference_and_lib_are_one_table`
- `tests/lib/test_each_instance_field_states_what_each_engine_needs.py::test_each_term_means_in_the_reference_what_it_does_in_lib`
- `tests/lib/test_each_instance_field_states_what_each_engine_needs.py::test_the_machines_own_facts_are_fields_of_the_instance`
- `tests/lib/test_each_instance_field_states_what_each_engine_needs.py::test_each_required_field_left_out_is_named_by_both_readers`
- `tests/lib/test_each_instance_field_states_what_each_engine_needs.py::test_a_field_its_engine_does_not_use_is_named_by_both_readers`
- `tests/lib/test_each_instance_field_states_what_each_engine_needs.py::test_instance_add_refuses_an_oracle_on_the_host_without_its_home_naming_every_gap`
- `tests/lib/test_each_instance_field_states_what_each_engine_needs.py::test_the_shipped_examples_state_what_each_engine_needs`
- `tests/backup_restore/test_a_restore_runs_with_its_targets_own_facts.py::test_an_import_onto_the_host_runs_with_the_target_instances_home_and_sid`
- `tests/backup_restore/test_a_restore_runs_with_its_targets_own_facts.py::test_a_target_instance_without_its_home_is_refused_before_anything_runs`
- `tests/backup_restore/test_a_restore_runs_with_its_targets_own_facts.py::test_an_entry_that_restates_a_machine_fact_is_refused`
- `tests/backup_restore/test_a_restore_runs_with_its_targets_own_facts.py::test_upgrade_config_moves_each_fact_onto_the_target_and_a_second_run_writes_nothing`

**Mark:** absolute since 2026-12-15 (the operator: *each db type has its own required fields; the reference common and the standard, built so the automated tests catch it*). A node's restore entries written before state the facts in their env: `upgrade-config` (`instance-facts`) moves each onto its target instance, and refuses an entry whose target states it differently.

### R60

**A backup's or a restore's steps are listed by the store and done by the code's registry; each names only what the other holds.** Which steps a kind runs, in which order and under which name are rows of the backup catalog (`flow_kinds`, `flow_kind_steps`, `flow_steps`, loaded from `dbabrain/db/catalogue/flow_steps_seed.json` and changed by `db flow-steps`); the code holds only the functions, in one registry (`backup_restore/steps.py`, `STEP_FUNCTIONS`: each a run and a plan form answering the declared `output_step_plan`). The reference's `flow_step.step_function` enum is the vocabulary between them: the registry holds exactly its names, every one is named by a step of the seed, every step of the seed names one and is in a kind's list - so no list refuses its runs at step 0 for a function the code lacks, and no function is code no run reaches ([08](./08_backup_restore_app.md#the-step-functions-250-item-2205)).

**Guard:**

- `tests/tree/test_every_step_function_is_in_a_list_and_every_list_names_known_functions.py::test_the_registry_holds_exactly_the_functions_the_reference_declares`
- `tests/tree/test_every_step_function_is_in_a_list_and_every_list_names_known_functions.py::test_every_function_of_the_registry_is_named_by_a_step_of_the_seed`
- `tests/tree/test_every_step_function_is_in_a_list_and_every_list_names_known_functions.py::test_every_step_of_the_seed_names_a_function_of_the_registry`
- `tests/tree/test_every_step_function_is_in_a_list_and_every_list_names_known_functions.py::test_every_step_of_the_seed_is_in_a_kinds_list`
- `tests/tree/test_every_step_function_is_in_a_list_and_every_list_names_known_functions.py::test_every_function_has_a_declared_plan_form`
- `tests/tree/test_no_step_list_is_written_in_code.py::test_the_guard_reads_the_backups_and_the_restores_modules`
- `tests/tree/test_no_step_list_is_written_in_code.py::test_no_backup_or_restore_step_is_numbered_or_listed_in_code`

**Mark:** absolute since 2026-12-18 (2.5.0, item 2.2.0.5 S2 - the operator, 2026-12-17: *each backup and each restore has its list of steps, kept in the DB*). No list of a restore's steps is written in code since S3, and none of a backup's since S5 (`plan_line` and the backup's numbered titles gone) - a step's number and name are its row's.

### R61

**A restore, a copy, a prune and a release act on a catalog row only when it verifies against the node's data key.** Since 2.4.0.1 every catalog fact a restore acts on is signed by its writer with the node's data key (a backup file as written, its late checksum, its repository copy, each correction, a proven copy, an RMAN chain, a restore's plan), and `BackupCatalogStore.file_verdicts` / `plan_verdicts` are the one reading of them. The doors: the copy gate (every restore's and every offload's copy) refuses the whole run before any file is hashed, naming each file and why; a run goes on from an unfinished one only when its plan verifies; prune, the source release and the repository's retention never delete a file whose row does not verify - not even forced - and say it as kept (`signature: ...`). A row refused when the rows written before were signed (`catalog-sign-existing`) reads `refused_at_migration` for ever. The file itself is never touched: it is restorable with the engine's own tools ([08](./08_backup_restore_app.md)). Every function of `backup_restore` that sends a delete command is named in the guard with why it may, so a new path that copies or deletes round the check fails until a person names it.

**Guard:**

- `tests/tree/test_a_catalog_row_is_acted_on_only_when_it_verifies.py::test_each_door_checks_the_row_before_it_acts`
- `tests/tree/test_a_catalog_row_is_acted_on_only_when_it_verifies.py::test_the_copy_gate_refuses_before_it_hashes_anything`
- `tests/tree/test_a_catalog_row_is_acted_on_only_when_it_verifies.py::test_prune_hands_the_rows_that_do_not_verify_to_the_delete_as_withheld`
- `tests/tree/test_a_catalog_row_is_acted_on_only_when_it_verifies.py::test_every_function_that_sends_a_delete_is_named_with_why`
- `tests/backup_restore/test_a_restore_refuses_an_unsigned_catalog_row_by_name.py::test_a_file_whose_row_was_changed_is_refused_by_name_before_anything_is_touched`
- `tests/backup_restore/test_a_restore_refuses_an_unsigned_catalog_row_by_name.py::test_an_unsigned_row_is_refused_and_nothing_of_the_run_is_hashed`
- `tests/backup_restore/test_a_restore_refuses_an_unsigned_catalog_row_by_name.py::test_a_row_refused_when_the_old_rows_were_signed_is_refused_for_ever`
- `tests/backup_restore/test_a_restore_refuses_an_unsigned_catalog_row_by_name.py::test_an_unfinished_run_whose_plan_does_not_verify_is_not_gone_on_from`
- `tests/backup_restore/test_a_restore_refuses_an_unsigned_catalog_row_by_name.py::test_prune_names_a_file_whose_row_does_not_verify_and_never_deletes_it`
- `tests/backup_restore/test_the_repository_keeps_each_copy_by_its_file_types_retention.py::test_a_source_whose_catalog_row_does_not_verify_is_never_released`
- `tests/backup_restore/test_the_repository_keeps_each_copy_by_its_file_types_retention.py::test_a_copy_whose_catalog_row_does_not_verify_is_kept_past_its_retention_and_says_why`

**Mark:** absolute since 2026-12-19 (2.4.0.1 phase 2.5 - the operator, 2026-12-18: *this is only to stop others changing the code and using it without registering with dbabrain.dev*). A node's rows written before 2.4.0.1 carry no signature: the `backup_restore` door refuses every changing command until `catalog-sign-existing` has signed them once.

## 5. Code, tests and documentation

### R31

A file Linux executes has LF line endings.

**Guard:**

- `tests/tree/test_what_linux_runs_has_lf_line_endings.py::test_a_file_linux_runs_has_no_crlf`

**Mark:** absolute.

### R32

The test suite is offline: no database, no Telegram, no driver imported at module scope.

**Guard:**

- `tests/tree/test_suite_needs_no_database_driver.py::test_no_test_module_imports_a_database_driver_at_module_scope`

**Mark:** absolute.

### R33

Every component has a doc, and every doc has a component.

**Guard:**

- `tests/tree/test_docs_cover_every_component.py::test_every_component_has_a_doc`
- `tests/tree/test_docs_cover_every_component.py::test_every_doc_belongs_to_a_component`

**Mark:** absolute.

### R34

A change to a component updates its doc in the same change, and a change a user would notice has its line in `CHANGELOG.md` `[Unreleased]` as it lands.

**Guard:** review

**Mark:** review.

### R35

The agent guide (`AGENTS.md`) names only commands that exist, and never teaches a secret on a command line. So do the README, `docs/` and the guides in `examples/` (0.24.0): every command they show is one this version has, and a request to a command that takes a login carries it - 0.24.0 moved `timezone` and made `common.cli` read no configuration, and three guides went on showing the old calls.

**Guard:**

- `tests/common/test_the_agent_guide_names_only_real_commands.py::test_every_subcommand_the_guide_names_exists`
- `tests/lib/test_every_command_a_guide_shows_would_run.py::test_every_command_a_guide_shows_exists`
- `tests/lib/test_every_command_a_guide_shows_would_run.py::test_a_request_that_needs_a_login_carries_one`

**Mark:** absolute.

### R36

Everything written in the tree is English - code, docs, tests, and the `note` / `description` fields in `data/*.json`. (A commit message is English too, but it is not in the tree and no test reads it: that is P12 of the maintainers' publishing rules.)

**Guard:**

- `tests/tree/test_everything_written_is_english.py::test_python_comments_and_docstrings_are_english`
- `tests/tree/test_everything_written_is_english.py::test_markdown_is_english`
- `tests/tree/test_everything_written_is_english.py::test_the_notes_in_json_are_english`

**Mark:** absolute. Absolute for prose (guarded since 0.24.0): comments, docstrings, Markdown, the notes in JSON. String data a test feeds through an encoding is data; an operator's words are quoted translated; `audits/` is out of scope - an old audit is never edited.

### R37

Comments say why, not what; tests read as prose, a docstring saying why the behaviour matters and test names that are sentences.

**Guard:** review

**Mark:** review.

### R51

**The code carries one name: `dbabrain`** - the package, every module path, the command, every
environment variable (`DBABRAIN_*`), the classes, the image, the container layout, the console's
default mount, the log and file names, the docs and the tests. Since 0.29.0 the earlier name is not
read anywhere, as a fallback or otherwise; a node's configuration that still says it is moved by
`upgrade-config` (`package-rename`, `lib.package_rename`), which is the one place the code writes it.
The earlier name had six spellings and the guard looks for each: the package, the hyphenated
command, the environment prefix, the class prefix, the display name written as two words (as it was
capitalised - in lower case the two words are a command of this version), and the one-word
nickname in either case.

**A value that lives outside the code keeps its own name**, whatever its letters: the store's
database, schema and the rows that carry its schema version, a folder on a host, the certificate
on the SQL Servers, the store's container and the network it sits on, the format marker inside the
secret store, an RMAN tag already in a catalogue, a backup folder, a login, a share. The line is
the operator's (2026-10-12): *what belongs to configuration, and the name of a backup, a restore
or a SQL task, is not changed; what belongs to the code is.* Where a name is in no configuration
file and names no record, the test is whether something reads it after the run that wrote it: a
partial file's suffix and a restore's staging folder are read by the run that wrote them and
nothing else, so they are the code's and were renamed. Renaming a value breaks a running node and
changes nothing a reader of the code sees. Each is named, with where it lives, in the guard.

**A default is configuration nobody wrote down.** Where the code's own default named something
that is read after the run that wrote it - the certificate a backup is encrypted with, the file
that marks a restore's staging folder - the default takes the new name only after `upgrade-config`
(step `earlier-defaults`, `lib.earlier_defaults`) has written the earlier one into every record
that had been leaving it to the default. The record then states its own value, which is
configuration and stays; the code states the new one, for a record made from now on. Where the
default was a place on a host - the two folders a lab database lives in - the code keeps none at
all: the node states them (`sre_config.json`, `sre.docker_db`), `upgrade-config` writes the two
earlier constants into a node that states none, and a lab command that finds none stated is
refused by name (the no-fallback rule, R50).

**Guard:**

- `tests/tree/test_the_tree_carries_one_name.py::test_the_old_name_appears_only_where_a_value_lives_outside_the_code`
- `tests/tree/test_the_tree_carries_one_name.py::test_every_kept_value_says_where_it_lives`
- `tests/sre/test_upgrade_config_renames_the_package.py::test_the_rewrite_moves_the_code_and_leaves_the_store_alone`
- `tests/lib/test_upgrade_config_states_the_default_a_record_ran_on.py::test_a_sqlserver_backup_job_that_names_no_certificate_is_told_the_one_it_ran_on`
- `tests/lib/test_upgrade_config_states_the_default_a_record_ran_on.py::test_no_default_of_the_package_is_the_earlier_name_again`

**Mark:** absolute since 0.29.0 - the operator, 2026-10-12: *cut it completely, nothing kept; the
database and schema the store uses stay - that is configuration, not code.*

---

## Where the rules are kept, and what is not here

- **This page is the list** of the software's rules. When a rule changes, change it here and in its
  guard in the same change. A page elsewhere that restates a rule links here by number.
- **Not here: how the software is published.** What may leave the maintainers' tree - no real
  identifier, no secret, a named ship list - and the commit and release gates are the maintainers'
  own process, kept in their internal release checklist. They are rules for the people publishing,
  not properties of dbabrain.
- **Open** (recorded 2026-09-25, brought up to date 2026-09-28): nothing - every rule is absolute or
  review. Closed in 0.25.0: R03 covers `db` (the operator, 2026-09-28); R16's answer side, every
  command answered by a run (`ANSWER_NOT_YET_SEEN` 60 -> 0); R20, every `time_window` read through
  `lib` (24 -> 0); R39 covers `db` and `logging_ops`; R41's `dbabrain.config` alias deleted (33
  importers -> 0); R45 and R46 added.
- **Retired 2026-09-28:** the maintainers' standing conformance report, which numbered 15
  architecture rules of its own. Every one is here: its 1-15 are R01, R02, R04, R06, R08, R11 (both
  halves), R03, R15, R13, **R45**, R05, R10, R33 and R07.
  Closed in 0.24.0: every rule has a guard or is marked review; R03, R04, R06, R07, R09, R10, R41, R42 and R43 are absolute.
