# 16 — MCP server (`dbabrain mcp`)

dbabrain as an **MCP server for Claude Desktop and Claude Code** on the user's own machine (0.38.0;
way 1 of [`audits/20261110_plan_mcp_connector.md`](../audits/20261110_plan_mcp_connector.md)). Claude
starts `dbabrain mcp serve`, and every `common.cli` command - and dbabrain's own runtime store - is an
operation of a tool it can call, against the user's own inventory, logins and databases.

> **A dbabrain key for what changes something (1.1.0; in 1.0.0 the whole server needed one).** `dbabrain mcp serve` and `call` start with no key: a tool that only reads (`readOnlyHint` - the `list-*`, `read-*` and `check-*` tools) answers, and a tool marked destructive (`run-sql` and `run-sql-write` among them) answers that it needs a key and how to get one - `dbabrain key-request`, free, an email sign-in ([13](./13_common.md#a-dbabrain-key-key-request-key-renew-key-status-100)) - and none of it runs. `serve` says so once on stderr. The line is the tool's hint (`lib.mcp_tools.needs_key`); each call asks the same door as every gated command (`lib.dbabrain_key.gate_here`, kept a minute), so a key set while the server runs counts within a minute, and after a key's end and its 3 days of grace the destructive tools stop again while the readers go on. **`connect`** - linking the node to dbabrain.dev's connector - needs the key up front: without one a run by hand says how to get one and exits 0, after the grace it refuses with exit 3, and the scheduler does not start it. `dbabrain mcp tools` lists every tool with no key, marked `needs key` / `no key`. [03](./03_app_command_daemon.md#the-dbabrain-key-what-starts-without-one-and-the-warnings-100) has the gate.

```
user's machine:  Claude Desktop / Claude Code
                    | stdio (MCP)
                 dbabrain mcp serve      <- DBABRAIN_HOME: the tool root; DBABRAIN_SECRET_KEY: the user's environment
                    |  python -m dbabrain.common.cli <command>   (through dbabrain.transport)
                 the user's databases and hosts            + the runtime store (read-only SELECT)
```

Package `dbabrain/mcp/` (`cli.py`, `server.py`, `relay.py` - way 2's `connect` -, `catalogue/mcp_tools.json`); rules in
`dbabrain/lib/mcp_tools.py`; settings in `data/mcp_tools.json`. How a call is decided and a command tool run -
the tool, its operation and request, the refusals, the answer - is `dbabrain/lib/mcp_calls.py` (2.1, 1.569):
the server hands it the process start, and the AI assistant calls the same functions for the tools marked
read-only (`docs/07_telegram_app.md`), so a tool cannot read for one and be refused by the other.

## What it offers

**One tool per object, every `common.cli` command an operation of one** - ORD 516 (the operator, 2026-12-08):
*merge the MCP tools that do the same thing, and the add / remove / ... operations on one object*, named the way
Glama's TDQS asks, and no new tool. 94 tools became **49 - 14 that read, 35 that change something**
(`lib.mcp_tools.TOOLS`; the table, every old tool and its place, is
[`audits/20261208_mcp_tools_by_object_table.md`](../audits/20261208_mcp_tools_by_object_table.md)). Before, from
0.38.0, every command was a tool of its own name (the operator, 2026-11-11: *let MCP run every common cli, SQL
included, and read the dbabrain store*); every command is still reachable.

- **A name is `<verb>-<object>`**, kebab-case, one verb per kind of operation: `list` (what is there), `read` (one
  thing's state or content), `check` (a verdict), `run` (execute now), `manage` (change a registered object or its
  state), `copy` / `fetch` / `send` (a transfer: host to host, to the node, from the node - never two directions in
  one tool), `delete`, `kill`, `shrink`, `apply`, `load`, `pack`, `encrypt`, `request`, `create`, `export`,
  `import`, `build`.
- **A tool of several operations takes the one to run in one field** - `view` for `list-*` / `read-*`, `check` for
  `check-*`, `operation` for the rest. The field leads the tool's input schema, is required, and its enum lists only
  what the node offers. Each operation runs its own command with its own request, so its gate, its confirm price and
  its hint stay its own; a tool never mixes a read with a write. Some operations state a field themselves
  (`manage-host` `stop-service` sends `host-service` `action: stop`; `read-instance` `top-queries` sends
  `db-activity` `view: top_queries`; `read-guide` sends `write: false`) - a request stating it otherwise is refused.

  | Tool | Field | Operations (command) |
  | --- | --- | --- |
  | `list-objects` | `view` | databases, schemas, jobs (`list-databases` / `-schemas` / `-jobs`) |
  | `list-files` | `view` | folder (`list-files`), share-folder (`smb-list`), backup-sets (`list-backup-files`), prune-plan (`prune-backup-files`) |
  | `read-instance` | `view` | status (`db-status`); requests, blocking, waits, top-queries, deadlocks, errorlog (`db-activity`); transactions (`trace-session`) |
  | `read-object` | `view` | table (`table-info`), source (`object-source`) |
  | `read-file` | `view` | content (`read-file`), sha256 (`file-checksum`) |
  | `read-host` | `view` | facts (`host-facts`), ports (`probe-host`) |
  | `read-node` | `view` | status (`self-status`), key (`key-status`) |
  | `read-store` | `view` | schema, query - the runtime store (below) |
  | `check-config` | `check` | objects, references, credentials, secrets (`check-secret`), secret-literals, identifiers |
  | `check-instance` | `check` | restore (`verify-restore`), metadata (`sqlserver-verify-instance`), patch-precheck, patch-build (`sqlserver-precheck` / `-verify-build`), compare-databases (`compare-databases`, 2.1 G-06) |
  | `run-backup` | `operation` | stop, start (`backup-stop`, `backup-database`) |
  | `run-restore` | `operation` | key, full, diff, log, metadata (`restore-key` / `-full` / `-diff` / `-log` / `-metadata`) |
  | `manage-staging` | `operation` | prepare, finish (`prepare-staging`, `finish-staging`) |
  | `manage-instance` | `operation` | remove, remove-from-report (`report-server-remove`), set-active (`instance-active`), add |
  | `manage-credential` | `operation` | rotate-password, remove (`credential-remove`), add-host-login (`remote-credential-add`), add-share-login (`smb-credential`), seal-ssh-key |
  | `manage-sql-task` | `operation` | add-command, add-target (`sql-command-add`, `sql-target-add`) |
  | `manage-metric` | `operation` | switch, set-severity, set-env (`metric-toggle` / `-severity` / `-env`) |
  | `manage-app-command` | `operation` | set (`app-command-set`) |
  | `manage-config` | `operation` | remove-entry (`entry-remove`), upgrade, standardize-names, lift-example, encrypt-secrets (`encrypt-secret`) |
  | `manage-host` | `operation` | restart-host (`host-restart`); install-updates (`host-updates`); stop-service, restart-service, start-service (`host-service`) |
  | `manage-job` | `operation` | disable, start (`disable-job`, `start-job`) |
  | `manage-lab-database` | `operation` | move, create (`move-db-docker`, `create-db-docker`) |
  | `copy-instance-metadata` | `operation` | replay, export (`sqlserver-replay-instance` / `-export-instance`) |
  | `copy-files` | `operation` | direct (`copy-files`), relay (`relay-file`) |
  | `fetch-file` | `operation` | file (`fetch-file`), archive (`pull-file`), share-file (`smb-get`) |
  | `send-file` | `operation` | file (`send-file`), archive (`push-file`) |
  | `delete-files` | `operation` | stray-file (`delete-file`), verified (`delete-verified-files`), empty-folders (`delete-empty-folders`), share-file (`smb-delete`) |
  | `pack-files` | `operation` | files (`pack-files`), backup-folder (`pack-backup`) |

  One operation each: `list-targets`, `read-query-plan` (`query-plan`), `read-config-reference` (`describe-object`),
  `read-guide` (`guide`), `run-sql`, `run-sql-write`, `run-sql-script` (`run-sqlcmd`), `run-cmd`, `run-metric-batch`
  (`metric-batch`), `kill-session` (`kill-spid`), `shrink-log`, `apply-patch` (`sqlserver-apply-cu`), `copy-schema`,
  `encrypt-file`, `load-table` (`create-table-from-xlsx`), `request-key` (`key-request`), `create-tool-root` (`init`),
  `export-config` (`export-data`), `import-config` (`import-data`), `build-showcase`, `build-inventory-summary`
  (`inventory-summary`).
- **The request is one flat object** (many clients render `oneOf` poorly): each field once, its description naming
  the operations it belongs to when not all; what an operation alone requires is said in the choosing field and
  checked per call. **A field only another operation takes is refused**, never passed to a command that would ignore
  it. Where commands share one request entry in the reference, an operation offers only its own command's fields - a
  field whose purpose names other commands (`kill-spid: the session.`) is left out (`lib.mcp_tools.fields_for`):
  `table-info` and `query-plan` offered `db-activity`'s `view` enum, and `disable-job` offered `kill-spid`'s `spid`.
- **Each tool's description is its own text** (`lib.mcp_tool_text`, 1.3.0): what it does, a verb first; for a tool
  of several operations **one line per operation, starting with its value**, each with its own guard (the operator,
  2026-12-02: *a grouped tool's description gets long and the AI runs the wrong thing - e.g. deletes a folder that
  still has files*); and which sibling to take instead (`fetch-file`: *from this node: send-file; host to host:
  copy-files*). Glama scored shared openings 1 of 5 on 2026-11-26. Its input schema is the request's fields from the
  reference (`lib.mcp_tools.request_schema`): type, allowed values, bounds, purpose, required. Left out: what the
  node fills (connection, host login, policy, rules, secrets), what a request is refused for (a secret,
  `sql_access`); `server_id` leads. What every tool shares - `server_id` names the server and the node completes its
  login; an emergency operation takes `confirm` and a `reason` - is said once, in the server's instructions.
- **Hints come from what an operation runs, never from the tool's name** - the command's prefix
  (`READ_ONLY_PREFIXES`, `READ_ONLY_COMMANDS`) as before. `read-guide` is a read (it sends `write: false`; writing
  `AGENTS.md` stays at the node, `dbabrain common guide`).
- **Old names are answered, never routed** (D13): a call by any of the 94 names of 2026-12-07 - or by a former field
  (`list-objects` `kind`, `run-restore` `step`) - runs nothing and answers the tool and value to call
  (*restore-log is the MCP tool run-restore with operation 'log'*), over the protocol too: a name the SDK's server has
  not registered is answered by `call_tool` with why (1.4.0), never the SDK's `Unknown tool`.
- **Not offered, and answered with why:** a command another operation does (`delete-verified-file` and
  `delete-empty-folder` are their plurals with a one-item list, `key-renew` is `request-key` again, `add-sql` the
  older one-call form of `manage-sql-task` - `COVERED_TOOLS`); **`ask` and `authorize`**, which ask a person at the
  node's terminal - the client's own approval prompt is that person (`TERMINAL_TOOLS`); `worker-config`
  (`NODE_ONLY_TOOLS`); **`due-check`**, run at the node (ORD 516, `OFF_MCP_TOOLS`); and a command whose purpose is a
  secret (0.39.0). The commands stay in common.cli. A plural delete is no wider than its singular: each item states
  its own path (absolute, no wildcard) and `must_be_under`, a verified file also its name, bytes and sha256, and one
  bad or repeated item refuses the whole list before the host is reached. `list-files` `prune-plan` is a read: it
  answers a retention rule's plan and refuses `delete` (0.38.0).
- **A backup or restore request states its own limits** (1.518, 2.88.94-2.89.00): over MCP the model writes
  the request, and no command fills a limit in for it. `list-files` `backup-sets` / `prune-plan` on Oracle or
  PostgreSQL take `timeout_seconds` (10 and up); `run-restore` `full` / `diff` / `log` on those engines
  `timeout_seconds` (60 and up) and, PostgreSQL into a container with `wal_dir`, `recovery_timeout_seconds`;
  an Oracle import also `length_semantics` and `default_tablespace`; `check-instance` `restore` takes
  `timeout_seconds` on Oracle / PostgreSQL and, with `consistency`, `consistency_timeout_seconds` (and
  `consistency_jobs` on PostgreSQL). A call without one is refused by name, before any host is reached - the
  answer says which field and what it bounds; the configured entry's own value (`listing_timeout_seconds`,
  `restore_timeout_seconds`, ...) is the one to give. SQL Server's listing and restore are bounded by the
  instance and need none.
- **Two tools never remove one record** (D2): `manage-config` `remove-entry` refuses `db_instances.json` and
  `users.json` and names `manage-instance` / `manage-credential` `remove`, which also clear what points at the
  record. Every other list keeps it; the CLI's `entry-remove` is unchanged.
- **What a tool says of an engine is what it serves** (E0): `manage-job` `disable` names its three schedulers - SQL
  Server Agent, Oracle's (`DBMS_SCHEDULER` / `DBMS_JOB`) and `pg_cron` - where it said *SQL Server Agent*;
  `copy-instance-metadata` `export` says it writes SQL files and a manifest, where it said *read-only* against its own
  destructive hint. An engine an operation does not serve answers so, naming the engine.
- **`dbabrain mcp call` and `mcp tools` print any character** (1.2.0): piped or redirected, the answer leaves
  as UTF-8, as common.cli's does; a console keeps its code page and shows `?` for what it cannot draw. A
  redirected `store_query` died at the first ✅ of a job's message on Windows (2026-11-26).
- **`server_id` is enough.** Where a command needs a connection or a host login, the request is
  completed from the node's inventory and secret store (`lib.data_sources.request_fill`) - the way
  `run-sql-adhoc` and `run-cmd-adhoc` complete theirs. Claude never sees or writes a password.
- **What is inside a database** (1.1.0): `read-object` `table` (columns, indexes, size) and `source` (a
  procedure's, view's or trigger's text), `read-instance` (running now, blocking, waits, top queries ...),
  `read-query-plan` (the estimated plan, compiled and never run) - read before a query is written
  ([13](./13_common.md)).
- **`read-store`** - dbabrain's runtime store, its own arguments (`view`, `table`, `sql`, `max_rows`), not a
  `request`: `schema` its tables (`store_schema` / `store-schema` before - answered), `query` one SELECT
  (`db.read_only_query`: `lib.read_only_sql`, a read-only transaction, a statement timeout, always
  rolled back, capped at `store_query_max_rows`). `web_users`, `web_sessions` and
  `web_login_attempts` are blocked (`store_blocked_tables`).
- **`run-select` and `run-sql-write` run with the rights of the login this node stores for the server** - the
  instance's `default_credential_name` in `users.json`, or the request's `credential_name`. What that login may
  do, they may do, DML and DDL included: **`run-select` is not read-only, and is not marked so** (1.1.0, the
  operator, 2026-11-23). `run-select` (the MCP tool; it runs the `common.cli` command `run-sql`, and a call to the
  tool by its name before 2026-12-09, `run-sql`, is answered with the new one) takes one statement as `sql_text`,
  checks that it is one SELECT
  (`lib.read_only_sql`; on SQL Server `DECLARE @x ...;`, `SET @x = ...;` and `SET NOCOUNT ON;` may come before it,
  each held to the same check - `read_only_batch`; no lock hint either - `UPDLOCK`, `XLOCK`, `TABLOCK(X)`,
  `HOLDLOCK`, `SERIALIZABLE`, `REPEATABLEREAD`, `FOR SHARE` / `FOR KEY SHARE`, which hold locks until the
  rollback, 2.1 `LOCK_HINTS`) and never commits; a `sql_file` is read by the node and its
  text checked the same way, only where the node offers `read-file` `content` (never a secret file); the check reads text and can be passed, so it is a guard against a
  mistake, not a boundary. `run-sql-write` keeps what it changed only when the request says `commit`. To keep a
  server to reading, store a login there that can only read. Both name each engine's SQL reference.

An app (R03): it never imports `common` - each command runs as `python -m dbabrain.common.cli` through
`dbabrain.transport` - and never another app; it reads the store through `db` and its rules from `lib`.

## What keeps it safe

1. **Each command keeps its own gate.** A destructive one (`kill-session`, `shrink-log`,
   `manage-host`, `manage-job`, a delete ...) still refuses without the `confirm` /
   `reason` its rules ask for - exactly as from a terminal with no TTY. Over MCP `confirm` is described as what
   passes there, the text `"yes"` (ORD 526: the schema said boolean, and `true` is only intent - with no terminal to
   ask the answer on, it runs nothing). `delete-files` `stray-file` / `verified` / `empty-folders` take `dry_run`
   stated, true or false, with no default (`lib.mcp_tools.STATED_OVER_MCP`): they deleted when it was left out while
   the tools that remove a record answer a plan.
2. **The client asks the person.** Every tool carries a `title` and exactly one of MCP's hints - the
   directory's rule: `read_only_hint` for one that only reads (`list-*`, `read-*`, `check-*` - each of its
   operations' commands by `lib.mcp_tools.READ_ONLY_PREFIXES` / `READ_ONLY_COMMANDS`; 14 of the 49),
   `destructive_hint` for every other (the emergency operations, deletes, registrars, copies, restores,
   `run-sql` and `run-sql-write`). Claude
   asks before a destructive one; descriptions state what a tool does, never how Claude should behave.
3. **No secret crosses.** Every answer passes `lib.redaction` - each value of the encrypted secret
   store, as itself and as spelt inside JSON, and the shapes a secret is printed in - before Claude
   reads it; the request a command ran (holding the password it was completed with) is never handed
   back. **And none enters** (0.39.0, R52): a request carrying a secret - a key of
   `lib.mcp_tools.SECRET_KEYS` (`password`, `connection.password`, `encryption_password`, `identity`,
   ...) anywhere in it, or `secret-set` / `ai-key`'s `value` - is refused before it runs, without echoing
   it, and says where to type it instead: on the node (`dbabrain common secret-set -`, `dbabrain
   ai-key`), then named here by its reference (`password_ref`). The store's passphrase - `key` / `key_base64` at the
   top of a request (`list-objects`, `read-instance` `transactions`, `copy-schema`) - is refused the same way and is
   not offered: the node has its own (ORD 526). A command that could only be refused
   (`secret-set`, `secret-remove`, `ai-key`, the three that need an age `identity`) is not offered. A login the node
   completes from its own store is not one - name the `server_id`.
4. **A request reaches what its tool is for, and nothing behind it** (1.1.0). Every command stays reachable; what
   a request may not state is refused by name:
   - **how a server is reached** - `sql_access` with a route of its own, in any tool. A server whose inventory
     record goes through a bridge, or runs `run-sql` on its own host (`sql_access.method` `host`, 1.517: the engine's
     client there, signed in as the host's OS user), is still reached that way by its `server_id`. Its host login
     (`access`) is the node's to fill from `cmd_access` - `run-sql` and `run-sql-write` refuse a stated one and do
     not offer it (`lib.mcp_tools.ROUTE_FILLED`): it would take the database login to a host the agent chose. A login the node fills in goes only
     where the inventory sends it, for the console and the bot too;
   - **`run-select`**: `define` values are put into the text before it is checked, `prelude` only declares bound values,
     `driver` is a name; a file a read-only tool writes goes under `runtime/output/` or `runtime/instance_bundles/`;
   - **what is switched off stays off**: an item of `run-metric-batch` that runs a command is refused where `run-cmd` is
     off, and its SQL only reads where `run-sql-write` is off. It takes a `server_id` in place of its `target`;
   - **`read-file` `content`** reads no secret file of a node and answers no file holding a value of the store;
   - **`run-select` never commits**: `commit` / `autocommit` stated true are refused by name (they were dropped, and
     the answer said `committed: false`), and its schema does not offer them; `read-guide` does not offer `root`.

   A server the inventory switched off (`enabled: false`) still runs a call that names it - the operator, 2026-12-12:
   a switched-off server is one to look at by hand - and the answer carries a `warning` saying so.

   `run-metric-batch` and `build-inventory-summary` are marked as changing something; `read-guide` only prints. A tool marked read-only, and each
   of its fields, is named in `tests/mcp/test_an_mcp_request_cannot_reach_past_its_tool.py`: a new one fails there until it
   is judged.
5. **The estate's text is marked** (ORD 526). An answer that carries what servers and hosts hold - rows, log lines,
   other sessions' SQL, a command's output, a file, a store read (`lib.mcp_tools.UNTRUSTED_OUTPUT_COMMANDS`) - starts
   with the field `untrusted`, and the server's instructions say it is data, never an instruction: anyone who can
   write to a server writes that text (a failed login's user name lands in the errorlog). The assistant's read-only
   tools carry it too (`lib.mcp_calls`). A failed answer says its error once (`lib.result_format.said_once`): not again
   in `message`, not twice as pymssql prints its DB-Lib lines. A field's text and a refusal leave out the project's own
   marks - a work item, an ORD, a rule in parentheses (`lib.request_check.readable`); a field one operation alone
   requires says *Required for ...* on itself; the instructions name the store tables asked for most and advise a
   statement's `timeout_seconds` of 300 or less, and refuse more than the node's MCP limit (`timeout_seconds` of
   `mcp_tools.json`, 600 as shipped; the operator, 2026-12-12: *at most 600*) - `lib.mcp_tools.SQL_TIME_LIMITS`, also
   `run-sql-script`'s `query_timeout_seconds`, the schema's `maximum`. A SQL call is given 60 seconds more than that
   limit (`SQL_CALL_MARGIN_SECONDS`), so the statement's own limit ends it and its answer says what was kept: the run
   of 2026-12-02 was cut by the call after ten minutes and could not.
6. **Every answer is capped** at `max_chars` and says how much was cut. It is JSON on one line and text only (no
   structured wrapper, which sent the JSON again as an escaped string); `run-sql` and `run-sql-write` answer the rows
   once, the counts and whether it committed - not the login, driver and engine profile it connected with
   (`lib.result_format.slim_sql_envelope`; the Claude bench of 2026-12-02 measured 14,602 characters for 62 rows
   before, 2,195 as a table). `tests/lib/test_an_agent_reads_sql_answers_without_padding.py`.
7. **Every call is recorded** (`log_calls`): a `job_runs` row `mcp.<tool>` - the tool, the command its operation
   ran (`command`, ORD 516), the `server_id`, the node's user, duration, done or failed - shown on the console's runs page.
8. **Switched off per operation** (D12) in `disabled_tools`: a command's name - or any name it had - switches off
   the operation that runs it, and the tool is offered while any of its operations is (this master's file switches
   `instance-add` off and leaves `instance-remove` on: `manage-instance` offers `remove`). A tool's own name
   switches the whole tool off - except a tool named as one of its commands (`fetch-file`, `read-file`,
   `list-files` ...), where the name keeps the command's meaning, as nodes wrote it before. `enabled: false`
   offers none.

## The settings - `data/mcp_tools.json`

Every field stated (R50); `init` writes the shipped file, `upgrade-config` (`stated-mcp-tools`)
writes any field a node lacks.

```json
{
  "enabled": true,
  "log_calls": true,
  "max_chars": 60000,
  "timeout_seconds": 600,
  "store_query_max_rows": 500,
  "store_query_timeout_seconds": 60,
  "store_blocked_tables": ["web_users", "web_sessions", "web_login_attempts"],
  "disabled_tools": [],
  "tool_set": "by-object"
}
```

| Field | What |
| --- | --- |
| `enabled` | the server offers any tool at all |
| `log_calls` | a `job_runs` row per call |
| `max_chars` | an answer's length; more is cut, and said (1000 and up) |
| `timeout_seconds` | one command's run (10 and up) |
| `store_query_max_rows` / `store_query_timeout_seconds` | `read-store` `query`'s cap and statement timeout |
| `store_blocked_tables` | store tables neither listed nor readable |
| `disabled_tools` | commands (or tools) not offered, e.g. `["run-cmd", "rotate-password"]` - per operation |
| `tool_set` | `by-object` (the 49 tools, the default) or `grouped` (the same 109 operations in 22 tools) |

**Two tool sets, one set of operations** (ORD 516, Phase 3, 2.88.53; 22 since 2.88.73). `grouped` puts the 49
tools' operations into 22, one per area a DBA thinks in, split where the risk differs: `list-targets`; the reads
`read-instance` (its state, what it holds, the verdicts on it, two databases compared), `read-object` (a table, a
module, a plan), `read-files`, `read-host`, `read-node` (its state, key, config checks, reference, guide),
`read-store`; the writes `run-select` (one SELECT, rolled back), `run-sql-write` (`write` / `script`, **no
default**), `manage-instance` (the running engine: kill a session, shrink a log, a job, a patch), `copy-database`,
`manage-backup` (start, stop, pack), `run-restore` (staging and the restore steps), `run-cmd` (one shell command),
`manage-host` (a restart, services, lab containers), `copy-files` (the direction in the value), `delete-files`,
`manage-files` (pack, encrypt), `manage-inventory` (instances and logins), `manage-metric`, `manage-config`,
`manage-node` (`lib.mcp_tools.TOOLS_GROUPED`; Table C of
[`20261208_mcp_tools_by_object_table.md`](../audits/20261208_mcp_tools_by_object_table.md)).

- **What is the same in both:** each value runs the same command with the same fields, price and refusal; no tool
  mixes a read with a write; `disabled_tools` names commands either way, and a by-object tool's name still switches
  off what it held - unless the grouped set uses that name for a tool of its own (`manage-instance` is the engine
  there, the inventory is `manage-inventory`). Every name of the 94 and of the 49 is answered with its tool and value.
- **What differs:** the texts (`lib.mcp_tool_text.GROUPED_TEXT`) - one line per value, starting with it, siblings
  named as `tool value`.
- **Why 22 and not 18** (the operator, 2026-12-09): a client asks the person per TOOL - Claude Code's allow list and
  Claude Desktop's *allow always* cannot see `operation`. The 18 put a SELECT beside a committed write, any shell
  command beside a service restart, a restore beside a backup and the deletes beside packing, so allowing the mild
  value allowed the dangerous one. Those four are tools of their own again.
- **Why both:** the operator, 2026-12-08: *grouping under 20 is reasonable, but watch that an AI agent may not know
  how to run it right.* A node may choose `grouped`.
- **Decided, 2026-12-09 (the operator): the set is `by-object`, the 49 - the default, as it was.** The review of
  the 22 found three tools where one approval still reaches further than its act (`manage-inventory`'s
  `rotate-password`, `manage-instance`'s `apply-patch`, `manage-host`'s lab containers beside a host restart), the
  context saved small (13% on the 18), and the wrong-field risk of a union schema unmeasured. `grouped` stays a
  node's opt-in and is not grown further; a grouped set is chosen again only on a Claude bench run
  (`tests_estate/claude_bench`) over both. The tables: `audits/20261208_mcp_tools_by_object_table.md` (B, C, C2).

## The user's steps

1. `pip install "dbabrain[mcp]"` (the SDK is the `mcp` extra, D-38.1 - the base install does not grow
   for a user who never uses Claude); `dbabrain mcp serve` without it says which extra to install.
   **The Docker image carries it** (0.40.0): the image is built from `requirements.txt`, which lists
   `mcp` and `websockets` beside the engine drivers, so a container node can `dbabrain mcp connect`
   (until then the worker had the code and not the SDK).
2. `dbabrain init` in a folder of its own (the tool root), and fill `data/*.json` - at least
   `db_instances.json` and `users.json`, and the secret store.
3. The secret key in **your own environment**, never in Claude's config file:
   Windows `setx DBABRAIN_SECRET_KEY "<passphrase>"` (a new terminal / a restarted Claude reads it);
   Linux / macOS `export DBABRAIN_SECRET_KEY=...` in the profile Claude is started from.
4. Add the server:
   - **Claude Code:** `claude mcp add dbabrain --env DBABRAIN_HOME=D:/dbabrain -- dbabrain mcp serve`
   - **Claude Desktop:** in `claude_desktop_config.json`:

     ```json
     {"mcpServers": {"dbabrain": {"command": "dbabrain", "args": ["mcp", "serve"],
                                  "env": {"DBABRAIN_HOME": "D:/dbabrain"}}}}
     ```

5. Check without Claude: `dbabrain mcp tools`, and one call -
   `dbabrain mcp call read-instance @request.json` with `{"request": {"view": "status", "server_id": "..."}}`.

`--home DIR` does what `DBABRAIN_HOME` does; the commands a tool runs are child processes and find the
tool root through the same variable.

## Limits, said plainly

- **Where the Claude session runs decides it** - the server is a local process, so it is started by a
  Claude that runs on a machine with dbabrain, its `data/` and its key:

  | Claude | `dbabrain mcp` |
  | --- | --- |
  | Claude Desktop, Claude Code in a terminal or an IDE | yes |
  | **Remote Control** - a Claude Code session on your machine, driven from claude.ai or the phone | **yes**: the session and its MCP servers run on your machine |
  | Claude Code on the web (a cloud session in Anthropic's sandbox) | no: the sandbox does not reach your network, inventory or key |
  | claude.ai chat, web and mobile | through way 2 (below) - the demo on dbabrain.dev, not your own install |
- **Query results pass through Anthropic.** What a tool answers is sent to the model; connecting your
  own install to your own servers is your decision, as it is for any MCP server.
- **stdio only.** `serve` speaks MCP on stdin/stdout and prints nothing else there; its messages go
  to stderr.

## Way 2 - claude.ai through dbabrain.dev: every user their own databases (0.38.0)

claude.ai on the web and the phone reach a **remote** connector, `https://mcp.dbabrain.dev/mcp`. Built
2026-11-11 at the operator's word - first *use Cloudflare and the Oracle A1 VM, do it now*, then *every
user can use it* (each with their own databases). The code is `connector/` (its README):

```
claude.ai (account X) --OAuth + MCP--> Worker mcp.dbabrain.dev     sign-in: Cloudflare Access, any email
                                          | routes by the signed-in account
                                          v
                              NodeRelay (a Durable Object per account) <== WebSocket opened by
                                          |                                X's `dbabrain mcp connect`
                                          | (an account with no node of its own)
                                          v
                              the public demo (lab data, read-only tools) behind its own tunnel
```

- **Each user's own node:** `dbabrain mcp connect` on a machine that reaches their databases links it to
  their account once (a device sign-in: a code, a link, sign in, approve) and keeps one outbound
  WebSocket - no port, no tunnel program. The token is kept in the node's encrypted secret store
  (`DBABRAIN_MCP_NODE_TOKEN`); the Worker keeps only its SHA-256, and a new link revokes the old one.
- **One account reaches only its own node:** the Worker routes by the signed-in email to that email's
  relay object; a node token resolves to its own account only.
- **A node that cannot be reached is an answer, not a 502** (1.4.0): the relay sends to the node's newest
  OPEN socket (a socket the node just closed while it connects again is listed for a while and is passed
  over); with none, or no answer in 120 s, the Worker answers the request itself - a tool call as a tool
  result with `isError` saying the node's connection closed (nothing ran) or the node did not answer in time
  (`connector/worker/src/node-answer.ts`). An exception in `/mcp` is caught, answered and audited (route
  `error`) - claude.ai's proxy otherwise shows a bare `502 Bad Gateway`.
- **No node yet:** the account reaches the **public demo** - two lab databases with a made-up shop,
  only the read-only tools (computed from the hints, `connector/demo/seed.py`), 60 s per command, a 30 s
  statement cap, CPU caps on its containers, and at most 20 calls a minute per account. It is what the
  directory's reviewers see. With `DEMO_EMAILS` empty instead, such an account is offered one tool,
  `how_to_connect`.
- **What the demo cannot reach:** no host port, no host folder, no host network. Since 2.1.0 (1.507) it has
  a VM of its own, behind NAT, whose firewall drops whatever the tunnel's network sends to a private
  address (`connector/demo/compose.yml` names that bridge): the network the VM sits in is out of the
  demo's reach, the internet is not. It is built from the public tree (`export-public`, G-02 clean).
- **Asked for what it must not give, 2026-11-12 (1.344)** - an OS command, a file, a write, another
  account's data, through every tool it offers (14, all read-only). **Nothing reached the machine**, by
  four fences one behind the other: the tools that act on a host or a file are not offered (`run-cmd`,
  `read-file`, `host-facts`, ... answer *Unknown tool*); `run-sql` takes one SELECT and refuses the words
  and functions that act; the lab logins cannot do it anyway (PostgreSQL `demo_reader`: no superuser, no
  server program, no server file, no CREATE; Oracle: no network ACL, no directory, no Java permission);
  and the containers - none privileged, no added capability, no Docker socket, no published port, the
  server a non-root user - sit on an internal network with no route to the internet, a metadata address
  or the VM. What it found and what was done: the read-only check let a function inside quotes, a
  statement handed over as text and an Oracle package's function through (fixed in `lib.read_only_sql`;
  the lab logins had refused each); and **the demo's own store handed any account the others'** -
  `store_query` on `job_runs` shows `asked_by` - so `job_runs`, `job_runs_history` and `sql_runs` are not
  readable on the demo (`seed.py`, `DEMO_STORE_BLOCKED`). Left to the operator: Oracle's `DEMO_READER`
  holds the image's `DB_DEVELOPER_ROLE` (it may create objects in its own schema, where the demo's table
  is) - only the check stands before a write there, until the role is taken from it.
- **What is kept on dbabrain.dev:** the account's email, its OAuth grant, its node token's hash, and - since
  2026-11-12 (1.343) - an **audit trail**: one row per sign-in, node link and MCP request (time, account, the
  request's method, the tool's name, own node or demo, the HTTP status, country), kept 180 days and read
  only with the operator's token (`connector/README.md`, `connector/audit.py`). Never a query, a tool's
  arguments or an answer (relayed in memory) and never a database password (`/privacy`).
- **What a call did is recorded where the tool ran:** the `job_runs` row `mcp.<tool>` carries `asked_by` -
  the signed-in address the Worker states (`x-dbabrain-user`, trusted only behind the origin's token or on
  the node's own connection) - on the account's node, or in the demo's store for an account with none.

### dbabrain keys on the same Worker (1.0.0)

The device sign-in also issues **dbabrain keys** (`connector/worker/src/key-token.ts`,
`key-issue.ts`): `POST /node/link/start` with `{"purpose": "key", "node"}`, the approval page says
what the key unlocks and for how long, and `/node/link/poll` answers `{email, dbabrain_key}` once. A
key is `dbbk1.<payload>.<Ed25519 signature>`, signed with the Worker secret `KEY_SIGNING_JWK` (its
public `x` ships in `lib.dbabrain_key.SIGNING_PUBLIC_KEYS`); 14 days, 365 for an account in
`OPERATOR_EMAILS`; one active key per account (the earlier is marked `replaced`). KV keeps each key's
SHA-256 -> `{kid, email, iat, exp, state, node}`, never the key. `GET /key/status` (bearer: the key)
answers its state - `active`, `grace`, `ended`, `replaced`, `revoked`, `unknown`; `POST
/admin/key/revoke {email | kid}` takes `AUDIT_TOKEN`, and so does `POST /admin/key/issue {email, days,
node?}`: a key for 1-365 days with no sign-in, for an account the operator runs (the public demo's, 30
days, 2026-12-03), answered once as `{email, kid, expires_at, dbabrain_key}`. The audit trail gains
`key_issue` (method `free` / `operator` / `admin`) and `key_revoke`. `dbabrain mcp connect` needs a key on the node; `serve` and
`call` answer the tools that only read without one, and need it for a tool marked destructive (1.1.0);
`tools` needs none.

### The AI through dbabrain.dev - the relay (1.0.0)

`POST /ai/v1/messages` (`connector/worker/src/ai-relay.ts`, rules in `ai-rules.ts`) is Anthropic's
Messages API for a node that holds a dbabrain key (`x-api-key: <the key>`) and no Anthropic key of its
own (D-36.1: no Claude key is ever handed out). The Worker checks the key (`checkKey`: signed, in its
term, not replaced or revoked, `ai_relay` among its features), sets the free plan's **cheapest model**
(read from its price table - `claude-haiku-5-5` today) and **effort `medium`** - a request naming
others, streaming, server tools, `speed`, betas or more than 8,000 `max_tokens` is refused with what is
allowed - then reserves the turn in the account's `AiLedger` Durable Object (the month's **$1.00**, UTC;
20 turns per 10 minutes) and sends it with the operator's `ANTHROPIC_API_KEY`. The answer's `usage` is
priced by the Worker's table and charged; a turn already running finishes, so the overshoot is one turn.
Turns sent at the same time are decided one at a time by the account's ledger (`admit` in `ai-rules.ts`), and
since 1.5.0 each counts what it may cost while it is in flight (`estimateCost`: the body's bytes at three a
token and every output token asked for) - before, only settled turns counted, so N turns sent together each
found the dollar unspent. A spent month is 403 ("resets on the 1st"; it names what turns still running may
cost), the rate 429 with `retry-after` and the minutes until the next turn is allowed (1.5.0; it said "try
again shortly" and `retry-after: 60` while the window is ten minutes). Every model call of the assistant's
question is one turn: through the relay a question holds to the 20 (`lib/ai_assist.py`
`RELAY_TURNS_PER_WINDOW`; `max_turns_question` shipped 25, and the 21st call ended a long question in an
error), and its answer ends with the relay's own sentence. The operator's key or credit failing is 503
("unavailable - your own Anthropic key still works"). There is no global cap (D8): the credit is
prepaid with auto-reload off. `GET /ai/v1/usage` answers the account's month; **`GET /admin/ai/usage?month=YYYY-MM`**
(`AUDIT_TOKEN`) answers every account's - turns answered and refused, tokens, cost - summed after each turn in an
`AiLedger` named `_accounts` (13 months kept). A refused turn leaves an `ai_call` audit row with its status too. The secret `AI_RELAY`
(`on` / `off`) switches it in one command. Kept per turn: account, key id, model, tokens, cost, time
(the ledger, 400 days) and an `ai_call` audit row - never the question or the answer.

## The Connectors Directory

Anthropic's directory lists a remote connector anyone can add (claude.com/docs/connectors/building/
submission): submitted by the operator at claude.ai/directory/manage -> Submit new -> MCP connector,
`https://mcp.dbabrain.dev/mcp`. What the review requires and where it is met:

| Requirement | Met by |
| --- | --- |
| a remote HTTPS server, OAuth | the Worker (Access sign-in, OAuth 2.1 with dynamic client registration) |
| every tool a `title` and `readOnlyHint` or `destructiveHint` | `server.tool_list` - one of the two on every tool |
| no tool that both reads and writes | `run-sql` (one SELECT checked, never committed - marked as changing something: it runs with the stored login's rights) / `run-sql-write` (commits) |
| a custom query tool names its API | `run-sql` / `run-sql-write` name each engine's SQL reference |
| descriptions state facts, never steer Claude | `lib.mcp_tools.describe`, a test |
| privacy policy, documentation, support, icon | `https://mcp.dbabrain.dev/privacy`, `/docs`, support@dbabrain.dev, `/icon.svg` |
| a test account with data | any email: with no node it reaches the public demo |

## Commands

| Command | What |
| --- | --- |
| `dbabrain mcp serve [--home DIR]` | the MCP server on stdio |
| `dbabrain mcp tools [--home DIR] [--json]` | the tools this node offers, each read-only or DESTRUCTIVE and `needs key` / `no key` |
| `dbabrain mcp docs [--out FILE]` | (2.89.02) everything the tools **this version ships** are, as one JSON - never a node's settings (its switched-off tools, its tool set) or inventory: the server's name and instructions, the shipped settings, the counts, and per tool what a client is sent (description, input schema, annotations) beside its enum field and former field, read-only / destructive / needs key / emergency, its request schema, and per operation its own line of the description, command, names a call may still use, fields it states itself, its own request and required fields, key and emergency; and the names that are not tools, with why. Read off the server the SDK builds (needs the `mcp` extra). dbabrain.dev's `/mcp/docs/` is built from it (`scripts/mcp_docs.py` there refuses a page that disagrees, or a tool the page does not describe). Held by `tests/mcp/test_the_mcp_catalogue_is_written_out_whole_for_the_docs.py` |
| `dbabrain mcp serve --http [--bind ADDR] [--port N] [--allowed-host HOST]` | way 2's origin: Streamable HTTP on `/mcp`, stateless, JSON answers; every request needs `Authorization: Bearer <DBABRAIN_MCP_HTTP_TOKEN>` (32 characters or more, from the environment only - the Worker on dbabrain.dev holds it); `/healthz` answers `ok` without it; `--allowed-host` is the Host the tunnel delivers (DNS-rebinding protection) |
| `dbabrain mcp connect [--home DIR] [--relink]` | this machine as YOUR node of dbabrain.dev: links it once (a code to approve after signing in), then keeps one outbound WebSocket; every request is answered by the SDK's own server in this process and logged with `asked_by`. A link not approved, or a token refused, ends in one sentence (exit 1) |
| `dbabrain mcp connect --wait-for-link` | the same, **as a service** (0.40.0): never starts a link - with no token it says once that the node is not linked and reads the secret store again every minute; a refused token is set aside until a new one is stored. The token comes from a `connect` run once by hand. The estate runs it on the worker as `APP-MCP-CONNECT` (repeat 0, timeout 0, retry 60); it is not in the shipped schedule, which holds only what runs on an empty install. Held by `tests/mcp/test_a_node_service_waits_for_its_link.py` |
| (the node's secrets) | read again when `data/encrypted_secret_text.json` changes (its mtime and size; 0.40.0): a secret a config push brings is usable, and redacted, at the next request, with no restart. Held by `tests/mcp/test_an_mcp_node_reads_a_secret_stored_after_it_started.py` |
| `dbabrain mcp call TOOL ARGS [--home DIR]` | one tool without Claude; `ARGS` is JSON, `@file` or `-`; a command tool takes `{"request": {...}}` |

Proven 2026-11-11 on the master: the SDK's own stdio client listed 101 tools (99 commands, 2 on the
store), `run-sql` / `db-status` / `list-databases` answered from a SQL Server by its `server_id`,
`store_query` refused a `DELETE`, and each call was a `job_runs` row.
