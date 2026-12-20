# 16 — MCP server (`dbabrain mcp`)

dbabrain as an **MCP server for Claude Desktop and Claude Code** on the user's own machine (0.38.0;
way 1 of [`audits/20261110_plan_mcp_connector.md`](../audits/20261110_plan_mcp_connector.md)). Claude
starts `dbabrain mcp serve`, and every `common.cli` command - and dbabrain's own runtime store - is an
operation of a tool it can call, against the user's own inventory, logins and databases.

> **The node's registration certificate for what changes something (2.3; a dbabrain key from 1.1.0, the whole server in 1.0.0).** `dbabrain mcp serve` and `call` start with no certificate: a tool that only reads (`readOnlyHint` - the `list-*`, `read-*` and `check-*` tools) answers, and a tool marked destructive (`run-sql` and `run-sql-write` among them) answers that it needs this node's registration certificate and how to get one - the node's admin runs `dbabrain mcp register`, and again before each certificate's term ends (14 days at most) - and none of it runs, **whatever dbabrain key the node holds**. It is the same for a call on the node's own machine and a relayed one, on top of a relayed user's own rights. `serve` says so once on stderr. The line is the tool's hint (`lib.mcp_tools.needs_key`); each call asks the same door as every gated command (`db.node_certificate.gate_here`, at every call since 2.3 - it was kept a minute), so a certificate stored while the server runs counts at the next call, and once it expires, is revoked, superseded or no longer confirmed within the node's contact window the destructive tools stop again while the readers go on. A call from the node's own machine runs as `local_user_id` (2.3; null refuses it). **`connect`** - linking the node to dbabrain.dev's connector - is the one door the **dbabrain key** still holds (`lib.dbabrain_key.link_gate_here`; `dbabrain key-request`, free, an email sign-in - [13](./13_common.md#a-dbabrain-key-key-request-key-renew-key-status-100)): a node is linked before it can register. Without a key a run by hand says how to get one and exits 0, once the key's term ends (no grace since 2.3) it refuses with exit 3, and the scheduler does not start it. `dbabrain mcp tools` lists every tool, marked `needs key` / `no key` (the certificate, since 2.3). [03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23) has the gate; [the certificate](#the-certificate-opens-the-premium-features-23) below.

```
user's machine:  Claude Desktop / Claude Code
                    | stdio (MCP)
                 dbabrain mcp serve      <- DBABRAIN_HOME: the tool root; DBABRAIN_SECRET_KEY: the user's environment
                    |  python -m dbabrain.common.cli <command>   (through dbabrain.transport)
                 the user's databases and hosts            + the runtime store (read-only SELECT)
```

Package `dbabrain/mcp/` (`cli.py`, `server.py`, `relay.py` - way 2's `connect` -, `entry_restore.py` - a restore by its entry, 2.2 -, `catalogue/mcp_tools.json`, `catalogue/mcp_tool_levels.json` - the level each tool needs, 2.3 -); rules in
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
  | `check-instance` | `check` | restore (an entry's plan: `restore-workflow --dry-run`, 2.2 1.593), metadata (`sqlserver-verify-instance`), patch-precheck, patch-build (`sqlserver-precheck` / `-verify-build`), compare-databases (`compare-databases`, 2.1 G-06) |
  | `run-backup` | `operation` | stop, start (`backup-stop`, `backup-database`) |
  | `run-restore` | `operation` | entry (`backup_restore restore-workflow --restore-id`, 2.2 1.593) |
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
  (*restore-log is the MCP tool run-restore with operation 'entry'*), over the protocol too: a name the SDK's server has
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
- **A restore runs its entry, as the schedule and the CLI run it** (2.2, item 1.593; the operator, 2026-12-14: *MCP
  must run as dbabrain runs on the CLI and on the schedule*). `run-restore` `entry` takes `restore_id`, `dry_run`
  (stated, no default) and `point_in_time`, and runs `backup_restore restore-workflow --restore-id` on the node
  (`dbabrain.mcp.entry_restore`) - the line configured in `catalogue/restore_entry_command.json`
  (`mcp_restore_entry_command`: `command_argv` and `conditional_args`, as the bot's commands are; rules R42, 1.637): the key, the chain, the metadata and the check are each the entry's, as
  `restore_by_id` builds them. A dry run is the plan, answered within the call; a real restore is **started** on the
  node - detached, its output in `logs/mcp_restores/` - and the answer says how to follow it in `read-store`
  (`job_runs`, `restore_runs`): a restore outlasts the call's limit, and a call cut off could not say what it had done.
  `check-instance` `restore` is the same entry's plan, read only. A `host`, `server_id`, `oracle_home`,
  `oracle_sid`, a backup path or the databases are the entry's: stated, the call is refused by name and nothing runs
  (an incident restore is an entry of its own). The steps one by one - `restore-full` / `-diff` / `-log` / `-key` /
  `-metadata`, `verify-restore` - took those values from the request (R09); they stay `common.cli` commands for the
  node's CLI, are not offered over MCP (`ENTRY_ONLY_OVER_MCP`), and a call by their old operation is answered with
  `entry`. The assistant's read-only list leaves the plan out: it reaches `common.cli` only.
- **A backup or restore request states its own limits** (1.518, 2.88.94-2.89.00): over MCP the model writes
  the request, and no command fills a limit in for it. `list-files` `backup-sets` / `prune-plan` on Oracle or
  PostgreSQL take `timeout_seconds` (10 and up); a restore takes its limits from its entry (below). A call without one is refused by name, before any host is reached - the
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
  `web_login_attempts` are blocked (`store_blocked_tables`) for everybody. **Below the admin level** (2.6.0.2, the
  operator 2026-12-19) only the tables `store_open_tables` names are listed and read - the metrics, SQL tasks, SLA,
  backups and restores and the job runs; a table no group names (one a later version adds) is closed - and a statement
  naming any other table of the store, however written (joined, in a subquery or CTE, quoted, schema-qualified, behind
  a UNION), or the store's catalog (`pg_*`, `information_schema`, `sqlite_master`), is refused saying the table is the
  admin's. The rows `store_rows_held_back` names - each MCP call's `job_runs` / `job_runs_history` row (`job_code`
  starting `mcp.`) - are answered as if absent, through a temporary view of the table's own name for the one
  transaction (`lib.store_reading`); a held-back table qualified by its schema is refused. An admin, and a local call,
  reads every table but the blocked ones.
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
   back. The node's linked account (an email) is not a secret: it is left in, so `asked_by` reads as the account
   (2.2, ORD 535 P14 - it read `***`). Since 2.3 it and the node token live in the node's row of the runtime store
   (`mcp_node_registration`), sealed, not in the secret file the redaction is made from - no tool reads that row in
   clear (`read-store` shows its envelope), so the token is not among the values taken out. **And none enters** (0.39.0, R52): a request carrying a secret - a key of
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
  "store_open_tables": [{"group": "metrics", "tables": ["metric_results", "metric_results_all", "..."]},
                        {"group": "sql_tasks", "tables": ["sql_runs"]}, "..."],
  "store_rows_held_back": [{"table": "job_runs", "column": "job_code", "prefix": "mcp."}, "..."],
  "disabled_tools": [],
  "tool_set": "by-object",
  "security_level": "account",
  "tunnel_key_seconds": 1209600,
  "invite_seconds": 86400,
  "certificate_warn_days": 3,
  "pass_clock_slack_seconds": 300,
  "redirect_hosts": ["claude.ai", "claude.com"],
  "redirect_host_required": true,
  "local_user_id": null
}
```

| Field | What |
| --- | --- |
| `enabled` | the server offers any tool at all |
| `log_calls` | a `job_runs` row per call |
| `max_chars` | an answer's length; more is cut, and said (1000 and up) |
| `timeout_seconds` | one command's run (10 and up) |
| `store_query_max_rows` / `store_query_timeout_seconds` | `read-store` `query`'s cap and statement timeout |
| `store_blocked_tables` | store tables neither listed nor readable, by anybody |
| `store_open_tables` | (2.6.0.2) the store tables a user below the admin level reads, by group (`{group, tables}`, a table in one group); shipped: `metrics`, `sql_tasks`, `sla`, `backup_restore` (not `repository_keys` nor `backup_certificates`: sealed envelopes) and `runs`. Every `mcp_*`, `web_*`, `telegram_*`, `ai_*`, report, configuration, feedback, key and node table is the admin's |
| `store_rows_held_back` | (2.6.0.2) rows of an open table answered to the admin only (`{table, column, prefix}`, the table an open one): shipped, `job_runs` and `job_runs_history` whose `job_code` starts `mcp.` |
| `disabled_tools` | commands (or tools) not offered, e.g. `["run-cmd", "rotate-password"]` - per operation |
| `tool_set` | `by-object` (the 49 tools, the default) or `grouped` (the same 109 operations in 22 tools) |
| `security_level` | (2.3) how a relayed call's user is proved: `account` - the tunnel's signed-in email and the user's rights; `signed` (that and the user's own signature) is phase b's and refused until built |
| `tunnel_key_seconds` | (2.3) a user's tunnel key lifetime in seconds, for a user that states none (1209600 = 14 days); never extended, only rotated |
| `invite_seconds` | (2.3) how long an invite's URL stays open, in seconds |
| `certificate_warn_days` | (2.3) how many days before the node's registration certificate ends (`valid_until`) its admin is warned on Telegram - once a day inside that window ([03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23)) |
| `pass_clock_slack_seconds` | (2.3) how far this machine's clock may be from dbabrain.dev's when a relayed frame's pass is read (`lib.frame_pass`; 300 as shipped - the worker's clock steps back a minute a day). A constant until 2.3 |
| `redirect_hosts` | (2.90.07, ORD 568) the hosts a relayed call's tunnel key may have sent its sign-in code to. dbabrain.dev signs the host of the key's `redirect_uri` into every pass (`redirect_host`); a host not listed is refused (`refused_redirect_host`, kept apart, the key never recorded). Bare hosts, compared without case or port. Claude Code signs in through `localhost`: add `localhost` and `127.0.0.1` for it |
| `redirect_host_required` | (2.90.07) a pass that names no `redirect_host` - a key made before the Worker signed it - is refused while `true` (shipped); `false` lets such keys through while they run out |
| `local_user_id` | (2.3) **the admin user a call from the node's own machine (stdio, `mcp serve` / `mcp call`) runs as** - checked and stored in `mcp_requests` as a relayed call is (`via: local`). `null` refuses every local call, naming this field (the operator, 2026-12-17: *no exceptions*) |

The eight relay fields are read by `lib.mcp_users.parse_relay_settings`, every one stated - a node that does not state
them runs no call at all, relayed or local; `upgrade-config` (`stated-mcp-tools`) writes them at the shipped file's
values (`local_user_id` null: the admin names the user). **A node with no `mcp_tools.json` of its own serves nothing**
(2.3, `lib.mcp_calls.load_catalog`): `mcp serve`, `call` and `tools` say so naming the file and exit 2, and the
assistant leaves the MCP tools out, saying why on stderr - until 2.3 the shipped file was read in its place.

**Two tool sets, one set of operations** (ORD 516, Phase 3, 2.88.53; 22 since 2.88.73). `grouped` puts the 49
tools' operations into 22, one per area a DBA thinks in, split where the risk differs: `list-targets`; the reads
`read-instance` (its state, what it holds, the verdicts on it, two databases compared), `read-object` (a table, a
module, a plan), `read-files`, `read-host`, `read-node` (its state, key, config checks, reference, guide),
`read-store`; the writes `run-select` (one SELECT, rolled back), `run-sql-write` (`write` / `script`, **no
default**), `manage-instance` (the running engine: kill a session, shrink a log, a job, a patch), `copy-database`,
`manage-backup` (start, stop, pack), `run-restore` (staging and a restore by its entry), `run-cmd` (one shell command),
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

## The level each tool needs - `catalogue/mcp_tool_levels.json` (2.3, being built)

The first piece of *MCP runs per user* (item 2.3.0.1, plan `audits/20261217_plan_mcp_users_levels_grants.md`): every
by-object tool states the level it needs, per operation where one tool holds reads and changes - 1 to list, 10 to read
an instance, 50 for the store, files, SQL and the emergency actions, 80 for `send-file` and `run-cmd`, `admin_level`
100 for every tool that changes a JSON file of the node (the operator, 2026-12-17). `lib.mcp_rights` reads it
(`parse_tool_levels`, `load_tool_levels`): a tool or an operation without a level, a level for what is no tool, a
level outside 0 to `admin_level` - each refused by name. A grouped tool or a former name is read through the by-object
tool that holds the operation it runs. A node may raise a level in `data/mcp_tool_levels.json`, never lower one, drop
one or restate `admin_level`.

A tool that reaches no server (the store, the target list) is granted on **this node's own record**, the
`dbabrain_node` block of `data/db_instances.json` (`server_id` `"0"` on the worker, the operator's word): a block beside
the `db_instances` list, naming the store's record and the host's, read by `lib.node_record`. No reader of the list
sees it, so no metric, report, SLA, backup or restore reads it.

## Users, roles and grants (2.3, being built)

A relayed call runs as a **user**: a level, the tools granted on which servers, the apps they may use. Users and roles
live in the node's **store** (the operator, 2026-12-17); the node assembles them as one set and `lib.mcp_users`
(`parse_mcp_users`) holds it **whole** - at every load, and before a change is written - refusing it on the first rule
it breaks, naming the record and the rule. The model is the reference's `mcp_users_settings` (`roles`, `users`),
`mcp_role`, `mcp_user`, `mcp_grant` and `mcp_server_selector`.

| A user's field | What |
| --- | --- |
| `user_id` | their name in dbabrain; one per node |
| `account` | the email tied to them - the one the tunnel proves, compared stripped and lower-cased, one user per email; the tie is made when the person answers the admin's **invite** by signing in with their own email, and kept in the store. `null`: not tied, runs nothing |
| `active` | `false`: refused from the next call |
| `level` | 0 to `admin_level` of the tool-level table; at `admin_level` the user is **admin** - every tool on every server, no grant |
| `roles` / `grants` | the roles they take and grants of their own; their reach is the union, capped by their level |
| `allowed_apps` | the apps (as the Worker registered them) they may call from; `[]` none |
| `tunnel_key_seconds` | their tunnel key's lifetime, or `null` for `mcp_tools.json`'s |
| `added_by` | the admin user who gave them |
| `note` | who they are |

A **grant** is `{"servers": <selector>, "tools": [...]}`: a tool by its by-object name (`read-instance`) or one
operation (`read-instance:status`). A **selector** names records by `server_id`, or by the inventory's `db_type`,
`platform`, `environment` - a record is reached when it has one listed value of every field stated - read against
`db_instances.json` **at every call**: `{"db_type": ["sqlserver"]}` reaches the SQL Server added tomorrow too. A
**role** is `{"role_id", "grants", "note"}`, taken by many users.

The two kinds of user beside the admin (plan 2.1a), as roles:

```json
{"roles": [
  {"role_id": "<sql role>", "note": "any SQL on every SQL Server; reads the store", "grants": [
    {"servers": {"db_type": ["sqlserver"]},
     "tools": ["list-objects", "read-instance", "read-object", "read-query-plan", "run-select", "run-sql-write",
               "run-sql-script"]},
    {"servers": {"server_id": ["<the node's own server_id>"]}, "tools": ["read-store", "list-targets"]}]},
  {"role_id": "<cmd role>", "note": "any command on every OS; reads the store", "grants": [
    {"servers": {"platform": ["windows", "linux"]}, "tools": ["read-host", "run-cmd"]},
    {"servers": {"server_id": ["<the node's own server_id>"]}, "tools": ["read-store", "list-targets"]}]}]}
```

The first is taken by a level-50 user (the SQL tools are 50), the second by a level-80 one (`run-cmd` is 80). A
level caps what a whole-tool grant carries: a level-10 user granted `read-instance` runs `status` (10), never
`transactions` (50). `run-sql-write` on every SQL Server includes production ones, if the inventory has them.

**Refused, the whole set, by name**: an undeclared key, a wrong type, a missing field; a `user_id` or a `role_id`
twice; one email tied to two users (after strip and lower-case); a level above `admin_level`; a grant naming a tool,
an operation or a `server_id` that does not exist, a tool twice, one server in two grants of one role or user, a
selector with no field, an empty list or a value neither the reference declares nor any record has; a role or a grant
whose tool needs a level above its user's; an admin with no account, or with a role or a grant; an `added_by` that is
no admin; a `local_user_id` that is no admin. **The node's own record, the host it runs on and the store's own
database** (`dbabrain_node`'s `server_id`, `host_server_id`, `store_server_id`) are reached only by `server_id`, never
by a selector field, and below admin only by operations that only read (the catalogue's `readOnlyHint`): `run-cmd`
there could rewrite the node, `run-sql-write` on the store the users themselves (T07, T29). `check_admins` holds the
node's linked account (the account of its dbabrain key) to be an admin, and every other admin to be added by it - the
relay does not start otherwise.

**A call's servers and its decision** (`lib.mcp_access`). Every server a request names is read by the reference's
`names_server` mark on each input field - `server_id` (the value names a record), `endpoint` (one side of a
two-server request, its `target` names the record), `machine` (the value states an address or a login itself) - and
a top-level `server_id` always (R21). A tool naming no server is checked on the node's own record. `decide` refuses
unless the user is active (`refused_inactive`), calls from an allowed app (`refused_app`), and is admin - or names
every server by `server_id` and states no machine, has the level the resolved operation needs (`refused_level`;
checked on what the call runs, never the name sent), a grant of it on **each** server named (`refused_grant`), and
on the node's record, its host or its store runs only what reads (`refused_node_host`, said as which of the three the
server is and that the tool is not one that only reads - `run-select` among them: it runs with the stored login's
rights). A refusal names the user, the tool, the server_ids sent and the rule - nothing else. `reachable_server_ids` and `tools_reachable` give what a
user's `list-targets` and tool list show.

## Running as a user (2.3, being built)

A call relayed by dbabrain.dev (its frame carried a verified pass, `server.PASS`) runs as its user
(`server.call_tool`, the runtime view `mcp/users.py`). Checked in this order, each step "refused unless":

1. **The account** the pass names is tied to a user of the store. An email of no user is refused before any tool is
   looked up, and kept apart in `mcp_unknown_account_frames` (no user, so no row of `mcp_requests`).
2. **The tunnel key**: the pass names its key (`key_id`, `key_iat`, `key_exp`) and its app (`client_id`); the key is
   recorded at its first sight (`mcp_user_keys`) and must be live for that user and app - `refused_key_expired`,
   `refused_key_ended` (rotated or revoked), `refused_key_too_long`, `refused_key_before_tie` (2.6.0.3). Its lifetime is the **shorter** of the user's
   `tunnel_key_seconds` (or `mcp_tools.json`'s) and what dbabrain.dev last answered it routes for that account
   (`accounts-ok`, kept by the relay's process): a key never lives longer than either side says. A pass that names no
   key or app (a Worker before 2.3), or a key of another user or app, is refused `refused_key_unknown` and kept apart
   too - a relayed request row must name a key the node has seen. **A key issued before the tie it would open**
   (2.6.0.3) is recorded ended `before_tie` at its first sight and refused, telling the person to connect the app again:
   untying ends only the keys the node has seen, so one it had not seen yet came alive when the same email was tied
   again - to the same user or another (the review of 2026-12-19: a live key issued 7.5 minutes before its tie). The
   two moments are two clocks - `key_iat` dbabrain.dev's, `bound_at` the node's - and `pass_clock_slack_seconds` is
   what is allowed between them (the operator, 2026-12-19). Only at a first sight: a key already live is never ended
   by it. An invite makes the tie before any key: the person signs in (Cloudflare Access) and redeems, and the app's
   key is issued when it connects afterwards.
3. **The request row** is written (`mcp_requests`, `received`): who, which email and tie, when, the app, the client's
   address, country and user agent, the tool and operation **as resolved**, every server the request names, the whole
   request redacted. A call that resolves to nothing (a field another operation takes, an operation the tool does
   not have) still names what can be read from what was sent: the tool (always, when it is one of the node's), the
   operation and its command when the choosing field names one, and the request's `server_id` / `target` (until
   2026-12-17 such a row said tool NULL and server_ids `[]`). **A row that cannot be written refuses the call** - `refused_not_stored`, nothing runs.
4. **The set holds** (`refused_users_file` otherwise - for every relayed call, never a fallback to the linked
   account), and `lib.mcp_access.decide` says yes: active, an allowed app, the level and a grant on each server named
   (above). Below admin, `send-file` and `delete-files` never name one of the node's own configuration files - a file
   of its data manifest, `config.json`, a secret file, or any path in its tool root (`refused_config_file`), and
   `list-targets` answers JSON with the user's servers only (`format: txt` is `refused_request`).
5. **Today's refusals** - the key's door for a destructive tool, a secret carried, a route stated, a limit
   (`refused_request`) - then the run: the row is `allowed` and `running` right before the process starts, then `done`
   or `failed` with the whole answer sent and its `job_runs` row. `verdict` is the rights' decision and `status` what
   the command answered: a call the command itself did not carry out (`success: false` - a confirmation not given,
   a login refused) is `allowed` and `failed`, its `error_text` the command's own `error_kind: error`.

A refusal's answer is `{"success": false, "tool", "refused": <verdict>, "error"}`; its text names the user, the tool,
the server_ids sent and the rule - never other servers, other users, or why the set does not hold (the admin reads
that in `user-list`). Every call is also a `job_runs` row `mcp.<tool>` as before, with `user_id` and `verdict`; a
refusal is `REFUSED`, its rule in `error_text`, never the request's values. Only one `COUNT(*)` of
`mcp_user_changes` is read per relayed call: the set is rebuilt when it moved, or when `db_instances.json`,
`mcp_tools.json` or `mcp_tool_levels.json` changed - a user switched off is refused from the next call, with no
restart. Rows a crash of this host left `received` / `running` are closed `interrupted` at the server's first call.

A relayed client's **tool list** (`tools/list`) holds only the tools its user may call somewhere; a stranger's is
empty. `list-targets` says how many it lists first, then how many of them are active and switched off ("41
target(s) you can address: 29 active, 12 switched off ..." - its `metrics` `target_count` and `active_count`).

**The host's login name is shown to whoever may run a command there.** `read-host` and `run-cmd` answer the host
login they used (`access.username`, `whoami`; the password never) to a user below admin too: a user granted
`run-cmd` on a host can run `whoami` there anyway, and security here is against whoever has no rights, not a
second layer inside the rights a user holds (the operator, 2026-12-17). The user is read from each frame's own pass, so two people's calls at once keep their own rights.

### Both ids of a relayed call, in both places (oracle/0005, store schema 10)

The operator, 2026-12-17: *store both ids in both places*. A relayed call is recorded twice - on dbabrain.dev in
Oracle (`DBB_REQUESTS`, `request_id` = the Worker's uuid) and here in `mcp_requests` (`request_id` = the node's uuid) -
and each record holds the other's id, so either side can be read from the other:

| Where | Column | What, and from where |
| --- | --- | --- |
| node, `mcp_requests` (and `mcp_unknown_account_frames`) | `frame_id` | the frame's id - the pass's `id` |
| node, `mcp_requests` (and `mcp_unknown_account_frames`) | `relay_request_id` | dbabrain.dev's `DBB_REQUESTS.request_id` - the pass's **`request_id`**, signed by dbabrain.dev and read only from the verified pass, never from anything unsigned (store schema 10) |
| dbabrain.dev, `DBB_REQUESTS` | `frame_id` | the frame's id, written by the relay **before the frame is sent** - a frame whose id cannot be written is not sent (503, *could not record*) |
| dbabrain.dev, `DBB_REQUESTS` | `node_request_id` | the node's `mcp_requests.request_id`, from the node's answer frame, written with the request's outcome |

- **The pass names its request** - `lib.frame_pass.check_pass` refuses a pass without a uuid `request_id` (*the pass
  names no dbabrain.dev request it was made for*), the owner's too: no exception for a Worker that does not sign one.
- **The answer frame** is `{"id", "status", "headers", "body", "node_request_id"}`: `node_request_id` sits beside the
  MCP answer, never inside the JSON-RPC result the client reads (`relay.node_request_id`, from the rows the frame
  made - `server.FRAME_REQUESTS`). It is `null` for a frame that made no `mcp_requests` row: `initialize`,
  `tools/list`, an email of no user (kept apart in `mcp_unknown_account_frames`, which holds both ids too), a frame
  whose pass was refused. The relay hands it to the Worker in a header of its own that the app never receives.
- **A local call** (stdio, `mcp serve` / `mcp call`) came through no dbabrain.dev request: its `frame_id` and
  `relay_request_id` are `NULL`. Rows written before schema 10 keep `NULL` too - the column is added, nothing is
  rebuilt ([01](./01_runtime_store.md)).

**Deploy order** - each step safe with the other side still old, none of them a fallback:

1. **Oracle `0005_request_ids_both_ways.sql`** (`connector/apply_migration.py`): two nullable columns, two CHECKs,
   two indexes. The Worker live before it writes neither column.
2. **The Worker.** It writes `frame_id` before each frame and `node_request_id` with each outcome - before step 1
   every relayed call would be refused 503. Its pass's new `request_id` is no trouble for a node of 2.89.94: that
   node's `check_pass` returns the payload whole and refuses no field it does not know; its answer names no
   `node_request_id`, so the row says `NULL`.
3. **The node.** It refuses a pass without `request_id`, so it goes after the Worker - before it, every relayed call
   would be refused by the node.

**Where the frame went, and what a check was told (oracle/0006, 2026-12-18).** The operator: *node_id must be managed
clearly so that no command is ever routed to a node_id other than the user's current node_id*. `DBB_REQUESTS` also
keeps `frame_node_id` and `frame_connection_id` - the node_id of the socket the frame was sent on (the one its pass
names) and that socket's `DBB_NODE_CONNECTIONS` row, written with `frame_id` before the frame is sent - and, for a
node's `/node/status`, `/key/status` and `/node/register`, `answer_state` (what the node was told) and
`registration_id` (the certificate). Until 0006 `routed_node_id` of the account's own node was its route as the
registry held it when the outcome was written, not the socket the relay chose. ops.dbabrain.dev reads all of it
through `GET /admin/registry` (connector/README.md); nothing of the node changes.

**No connection open that is not (oracle/0007, 2026-12-18).** The registry showed 3 open connections for the worker
node with one socket: a relay restarted by a deploy, or a socket dead with no close event, never closed its row. When a
relay accepts a node's connection it now closes, in the same block, every other open row of its account it holds no
socket for (`close_reason` *ended unseen*, naming the connection that replaced it), and the sockets it holds itself
(4000); every close keeps its why in `close_reason` - a 4003's whole reason, the node's side's code, a socket error.
The rows left open before it were closed once by the same rule (oracle/0008: at the next connection of their account,
the latest they can have ended): the deploy kept the node's hibernated socket, so no accept fired.

A **local** caller (stdio, `mcp serve` / `mcp call`) runs **as `local_user_id`** (2.3, the operator 2026-12-17:
*a local MCP call runs as a stated user*): that user must be an active admin of a set that holds, tied to an email;
the call is decided and stored as a relayed call is (`via: local`), and with
`local_user_id` null, a set that does not hold or a user that is no active admin, nothing runs - the refusal names
the field (`refused_local_user`). Until 2.3 a local caller was the machine's owner, with no users at all.

**Nothing runs unrecorded** (2.3): a call whose request row cannot be written does not run (`refused_not_stored`);
one that ran and whose result or `job_runs` row could not be written answers `not_recorded: true, ran: true` beside
its answer, so the person knows it ran - never silently. A secret store that cannot be read refuses the call
(`refused_secret_store`) - until 2.3 it read as empty. A user's tunnel-key term the node cannot keep refuses that
user's calls (`refused_key_term_not_held`). The door (the certificate) is asked at every call - until 2.3 its answer
was kept for a minute.

**Every change of the users is said on Telegram in the same transaction** (2.3): the notice row is written in the
change's own store transaction (`mcp_requests.Notice`, `said_with` for a change outside the users' rows - a certificate
rotated by `register`), so a change that could not be said is not made, and a node with no Telegram route for its admin refuses the
change (`no_notice_route`).

**The relay** (A7, A8) takes from `mcp/users.py`'s `NodeUsers`: `accounts_of()` (each active user tied to an email,
with `tunnel_key_seconds` and `allowed_apps`; a set that does not hold routes nobody), `pending_invites()` (the open
invites by their token's SHA-256), `redeem_invite(token_sha256, email, pass)` (ties the email the person signed in
with - once; never an admin; the set as it would be after is held first; said on Telegram) and
`check_linked_admin(account)` - the relay does not start while the node's linked account is not an admin of the set.

### The apps a tie may call from (2.90.07, ORD 568)

An app names itself when it registers with dbabrain.dev (`client_name`), so `allowed_apps` alone lets through any
app that registers under an allowed name. Since 2.90.07 a tie is also held to the **client_ids** it may call from
(`mcp_user_clients`, store schema 13): the first app a tie calls from is listed by the node; a tie whose keys
predate the table keeps the apps of its keys; any other client_id - a connector added again, or a look-alike under
the same name - is refused (`refused_key_client_not_allowed`, kept apart) until the node's admin allows it:

```text
dbabrain mcp client-list   --user <user_id>                        # apps, and client_ids refused lately
dbabrain mcp client-allow  --user <user_id> --client <client_id>
dbabrain mcp client-revoke --user <user_id> --client <client_id>    # also revokes that app's live keys
```

Each change is a `mcp_user_changes` row (object `tie`) and a Telegram line, as the other admin commands.

### The admin's commands

Each writing command refuses unless the node's **registration holds whole** (`relay.registration_of`: the
certificate - with the contact window N dbabrain.dev signed into it - its admin an active admin user of the store, and
dbabrain.dev's confirmation within N; no command sets N, plan 0b item 16); holds the **whole set** as it would be after the
change (`parse_mcp_users`, `check_admins`) before one write - refused, nothing is written and the rule is named;
records `by` = this machine's OS user and host; and says the change in one Telegram message to the critical level's
chat, **written in the change's own store transaction** (2.3): a node with no route for that chat refuses the change
(`no_notice_route`) - until 2.3 "not configured" was said in the answer and the change made. A request is one JSON object - inline, `@file` or `-` -
every field stated. Answers are JSON - a store or network failure too (`failed`, the error and what is `written`; until
2.3 a traceback); exit 0 done, 1 refused or failed, 2 a request that cannot be read.

| Command | What |
| --- | --- |
| `register REQUEST` | **first**: the node's admin - `user_id`, `account` (must be the node's linked account), `allowed_apps`, `tunnel_key_seconds`, `note`; its level is the tool table's `admin_level`, `added_by` itself. Registers the node with dbabrain.dev, and only then writes the admin and its tie. Again with the same admin: nothing to do; another account: refused. Since 2.3 it asks at the address of the node's server record (none, or one that does not hold: refused naming `dbabrain mcp connect --relink`), keeps the certificate with the server record the answer carries (both checked, one write; either missing: `registration_refused`), and keeps dbabrain.dev's signed status for the new certificate - one that cannot be kept refuses (`status_not_kept`) and no user is written |
| `user-set REQUEST` | add or change one user: `user_id`, `level`, `roles`, `grants`, `allowed_apps`, `tunnel_key_seconds`, `active`, `note` (`added_by` is the registration's admin). A user at the admin level - a second admin - also states its `account`, and its record and its tie are written in one store transaction or not at all; any other user states no account (it is tied by `tie` or an invite) |
| `user-remove --user ID` | soft delete: its tie and keys end, its open invites are revoked, its requests stay |
| `role-set REQUEST` / `role-remove --role ID` | `role_id`, `grants`, `note`; a role a user still takes is not removed |
| `tie REQUEST` / `untie --user ID` | `{"user_id", "account"}` - a direct tie, one live tie per user and per email; the admin is never untied |
| `invite --user ID` | a one-time URL `<dbabrain.dev>/invite/<node_id>/<token>` - the address of the node's server record (2.3: no `--server`, no default; none held: `refused: no_server_record`, naming the relink) - open `invite_seconds`; the token is random and only its SHA-256 is stored; a running relay states it to dbabrain.dev within its next turn. **An admin's invite ties nobody** (T21, 2.5): it is made only for an admin already tied to its email (`user-set`; else `refused: admin_not_tied`), opens only for that email - another is refused and the invite stays open - and leaves the tie and its keys as they are. An admin added by `user-set` needs it once: dbabrain.dev makes an email's route from a redeemed invite alone, and until then that person's connector shows only `how_to_connect` |
| `invite-revoke --invite ID` | ends an invite nobody redeemed |
| `user-list`, `role-list`, `invite-list`, `requests [--user ID] [--day YYYY-MM-DD]` | reads - no registration needed; `user-list` says whether the set holds and why not, and each user's `tunnel_key_seconds` `stated` and `effective` (dbabrain.dev's answer, held by the relay's process - "not yet answered" from another one) |

The admin, then the two kinds of user (placeholders - no real email in a shipped file):

```json
{"user_id": "<admin>", "account": "<the node's linked account>", "allowed_apps": ["<app name>"],
 "tunnel_key_seconds": null, "note": "<who>"}
```

```json
{"user_id": "<sql user>", "level": 50, "roles": ["<sql role>"], "grants": [], "allowed_apps": ["<app name>"],
 "tunnel_key_seconds": 259200, "active": true, "note": "<who>"}
```

```json
{"user_id": "<cmd user>", "level": 80, "roles": ["<cmd role>"], "grants": [], "allowed_apps": ["<app name>"],
 "tunnel_key_seconds": null, "active": true, "note": "<who>"}
```

Then `dbabrain mcp invite --user <sql user>` and send the URL; or, for a person whose email the admin knows,
`dbabrain mcp tie '{"user_id": "<cmd user>", "account": "<their email>"}'`.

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
  | claude.ai chat, web and mobile | through way 2 (below) - your own install, linked with `dbabrain mcp connect` |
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
                                                                           X's `dbabrain mcp connect`
```

- **Each user's own node:** `dbabrain mcp connect` on a machine that reaches their databases links it to
  their account **with the node's own dbabrain key** (2.2, ORD 535): the key - approved once at
  `key-request` - is sent to `POST /node/link/key`, and the Worker answers a node token for **the account the
  key was signed for**, never one a request names. No browser, no second approval (the operator was asked to
  approve twice on pages alike, and read the second as a key handed out again). **There is no other way in**
  (2.3, the operator 2026-12-17: *no fallback*): a service without that route is refused, nothing stored - the
  device sign-in of 0.38 is gone from `connect`. A key the Worker refuses (replaced, revoked, ended) ends in a
  sentence naming `key-request`. **A node linked before dbabrain.dev's registry (2.3) runs `dbabrain mcp connect`
  again** - its node token lived only in KV and is no longer known - and then `dbabrain mcp register`; a 401
  on the relay's socket sets the token aside and the service waits for that. A **403 or 409** at connect is the
  registration, not the token (403: the node_id is not registered for this token; 409: not the account's current node
  - its certificate revoked, ended, or another one live): said once with dbabrain.dev's own why and `dbabrain mcp
  register` (2026-12-18 - until then a 403 set the token aside, which a new registration never cleared, and a 409 was
  tried again every minute for ever, each try a `DBB_REQUESTS` row); the service then reads only its store every
  minute until it holds another certificate or token, and connects again with it - dbabrain.dev is not asked
  meanwhile. Any other end (503: the registry not read or the connection not recorded; a network fault) is tried
  again after a wait doubling from 1 s to 60 s, back to 1 s only after a connection that stayed open a minute - a
  socket closed right after its accept, again and again, is never a loop. The token and the
  account it was linked for are kept in the node's row of the runtime store (`mcp_node_registration`, sealed with the
  store's passphrase - 2.3, see *One place* below); the Worker keeps only the token's SHA-256, and a new link revokes
  the account's earlier one (one linked machine per account). The service (`--wait-for-link`) never links by
  itself. Plan and test cases: `audits/20261214_plan_mcp_connect_by_the_nodes_key.md`.
- **One account reaches only its own node - checked twice** (the operator, 2026-12-14: *two layers, one at
  Cloudflare, one at the node, which checks by itself that the call is valid, the token right, the user
  right*):
  1. **The Worker:** claude.ai's request goes to the relay object of the signed-in email; a node's socket to
     the relay of its token's account; a frame goes only to **the account's current node** (2026-12-18, the operator:
     *security comes first*). Until then a socket's node_id and token were checked once, at connect, and an account's
     own request went to any open socket of the account - after a relink or a revoked certificate the old socket kept
     getting frames until a new one connected. Now, for **every frame**, the relay reads from the registry the
     account's one live node token, the node_id it is registered for, and that node's live certificate for that very
     token (neither revoked nor past its end) (`routes.ts` `currentNodeOf`), and sends only on a socket whose account,
     node_id **and** token are those (`node-answer.ts` `isCurrentSocket`, `frameTarget` - a routed account's route, the
     relay's record of it and the owner's current node must all name the same node_id). Every open socket that is not
     is closed (code 4003) at that frame; no current socket, or no current node: the request is refused, route
     `node-mismatch`, a JSON-RPC error naming why - never sent to another socket; the registry unreadable: refused,
     `registry-unread`, nothing sent unchecked. The node_id checked is the request's `routed_node_id` (the frame's
     `frame_node_id` when it went). A **relink** and an operator's **revocation** close the node's sockets at once (the
     relay's `/sever`; the revocation's answer says `connections_closed`); a certificate's **end** closes them at that
     moment (the relay's alarm, held to the registry again - a certificate renewed meanwhile keeps the socket).
     `/node/connect` lets in only the current node: a revoked or ended certificate is refused **409** with why (not
     401, which the node reads as *unlinked*): the node says it once and waits for a new certificate in its store,
     then connects once registered again. The node's own
     messages (`accounts`, `invite`, `invite-revoke`) and an invitation's redeem frame are held to the same check, and a
     node's answer settles only a frame sent on **its own connection**, of its kind (`answerTakes`) - a socket cannot
     answer a frame sent to another. Held by `connector/worker/test/node-check.test.mts` and section N of
     `local_e2e.py`.
  2. **The node:** each frame carries a **pass** the Worker signs with the key that signs dbabrain keys
     (`dbbf1.`, its own prefix: never read as a key). The node answers only when the pass is signed by a
     key it ships, is for this frame and this body, names **this node's token** (its SHA-256), names an
     asker who is the socket's account, the frame's header and the account this node was linked for, is
     within its term (120 s, `pass_clock_slack_seconds` for the clock), was not seen before and names the
     dbabrain.dev request it was made for (`request_id`, 2.3) (`lib.frame_pass`). Anything else is answered *refused by your dbabrain node: ... Nothing ran.* and no
     tool runs. A node that does not know the account it was linked for, or its node_id, relays nothing (2.3 -
     until then a node linked before 2.2 was let through on its token and socket alone). **Every frame - a call
     or an invitation - is also answered only while the node's registration holds** (2.3: the certificate,
     its admin and the contact window, `relay.registration_why`, checked for each one); the accounts the node
     states and dbabrain.dev's terms for them are required of every relay, and a term the node cannot keep
     stops the relay.
  Held by `tests/mcp/test_a_node_checks_each_frame_itself.py`, `tests/mcp/test_mcp_connect_links_by_the_nodes_key.py`
  and section H of `connector/worker/test/local_e2e.py` (two accounts, two nodes on real WebSockets, forged,
  foreign, replaced and revoked keys, a frame of one node put before the other).
- **What of a request crosses to the node**: its body, the user the Worker signed in (`x-dbabrain-user`) and the
  MCP Streamable HTTP transport's own headers - `content-type`, `accept`, `mcp-protocol-version`, `mcp-session-id`,
  `last-event-id`, and since 2026-12-17 `mcp-method`, `mcp-name` and every `mcp-param-*`
  (`node-answer.ts` `forwardedHeaders`); nothing else (no `authorization`, no cookie). From the 2026-07-28 protocol
  revision the node's MCP SDK holds the body to those headers, and with the method dropped on the way claude.ai's
  `server/discover` probe was answered 400 (-32020, *mcp-method header does not match the request body's method*)
  for every account; it now reaches the SDK, which answers it.
- **One frame, one answer - and the node's loop is never held by one** (2.3, after the worker's relay hung on
  2026-12-17, 2.89.98): the node answers each frame through the SDK's server in-process (`relay.LocalMcp`), giving it
  the body once and then, as ASGI says, waiting until the frame's one answer is decided. Until then it handed the body
  back again at once on every call, and the SDK's watch on a streamed answer's client (the 2026-07-28 protocol's
  `subscriptions/listen`) looped on it without ever yielding: the relay stayed alive at full CPU, answering nothing,
  never pinging or reconnecting, saying nothing, until it was killed. An answer that streams (`text/event-stream`)
  has no frame to ride on: it is ended at once and the person reads *refused by your dbabrain node: its relay carries
  one answer per frame ...* (said once on stderr). When a connection ends, the tasks of its frames end with it - their
  answers have nowhere to go; a tool already running in its thread finishes there and is recorded as it ends - so
  nothing of the old socket shares the loop with the next one. Held by
  `tests/mcp/test_a_relay_frame_never_holds_the_nodes_loop.py`.
- **A hang is read without tools** (2.3): `dbabrain mcp connect` registers `faulthandler` on `SIGUSR1` (Linux; Windows
  has no such signal), so every thread's stack is written to the process's stderr and the process goes on -
  written by `faulthandler`'s own C handler, so it comes even while Python code spins. On the worker the daemon gives
  the service's stderr an unnamed temporary file, read through `/proc`:

  ```bash
  docker exec dbabrain sh -c 'ps -eo pid,args | grep "[m]cp.cli connect"'   # the service's pid
  docker exec dbabrain sh -c 'kill -USR1 <pid>; sleep 1; tail -n 120 /proc/<pid>/fd/2'
  ```

  The newest lines are the dump: `Current thread ...` is the thread that took the signal, every `Thread 0x...` block
  one thread, most recent call first - a loop held by Python code shows the same frame at the top on each dump; the
  event loop's thread is the one whose stack ends in `asyncio/base_events.py ... run_forever`.
- **A node that cannot be reached is an answer, not a 502** (1.4.0): the relay sends to the node's newest
  OPEN socket (a socket the node just closed while it connects again is listed for a while and is passed
  over); with none, or no answer in 120 s, the Worker answers the request itself - a tool call as a tool
  result with `isError` saying the node's connection closed (nothing ran) or the node did not answer in time
  (`connector/worker/src/node-answer.ts`). An exception in `/mcp` is caught, answered and audited (route
  `error`) - claude.ai's proxy otherwise shows a bare `502 Bad Gateway`.
- **No node yet:** the account is offered one tool, `how_to_connect` - **only an account with no node** (2.3): one
  whose own linked node (a live node token) is not connected now - restarting, stopped, not registered yet - is
  answered a JSON-RPC error saying so, with `Retry-After: 30` and route `node-offline`, never that one tool, which a
  client kept as the node's tool list. **The public demo is retired**
  (the operator, 2026-12-16): the Worker no longer routes to it (`DEMO_EMAILS`, `ORIGIN_URL`,
  `ORIGIN_TOKEN` and the per-account call limit are gone) and its VM `mcp-demo-01` on the lab host was stopped
  and deleted with its autostart task; the secrets `DEMO_EMAILS` / `ORIGIN_TOKEN`, the tunnel
  `dbabrain-mcp-demo` and the DNS name `mcp-origin.dbabrain.dev` were removed the same day. Every account
  with no node - a person or a directory's check alike - meets the same setup server, which answers
  `resources/list` and `prompts/list` with empty lists, as a node's own server does. The two points below are the record of what the demo was;
  `connector/demo/` is kept as its source.
- **What the demo could not reach (retired):** no host port, no host folder, no host network. Since 2.1.0 (1.507) it has
  a VM of its own, behind NAT, whose firewall drops whatever the tunnel's network sends to a private
  address (`connector/demo/compose.yml` names that bridge): the network the VM sits in is out of the
  demo's reach, the internet is not. It is built from the public tree (`export-public`, G-02 clean).
- **The demo, asked for what it must not give, 2026-11-12 (1.344, retired 2026-12-16)** - an OS command, a file, a write, another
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
  request's method, the tool's name, own node or setup (demo before 2026-12-16), the HTTP status, country), kept 180 days and read
  only with the operator's token (`connector/README.md`, `connector/audit.py`). Never a query, a tool's
  arguments or an answer (relayed in memory) and never a database password (`/privacy`).
- **What a call did is recorded where the tool ran:** the `job_runs` row `mcp.<tool>` carries `asked_by` -
  the signed-in address the Worker states (`x-dbabrain-user`, trusted only behind the origin's token or on
  the node's own connection) - on the account's node.

### Several accounts on one node (2.3 A8 - built, the Worker not deployed)

Other people, each signed in at Cloudflare Access with their own email, reach **one** node, which decides each
person's rights (plan `audits/20261217_plan_mcp_users_levels_grants.md` 1.6, 2.5, 2.6). Code: the Worker's
`connector/worker/src/routes.ts`, `node-relay.ts`, `node-link.ts`, `registry.ts`, `oracle.ts`; the node's
`relay.py`, `lib.frame_pass` and `lib.node_registration`.

- **Registration first** (the operator, 2026-12-17: *first the admin registers the node, registering the admin
  email with it; only after that can other emails register to that same node*). The node_id is one UUID for the
  master and the worker, a one-row table of the store they share (`db.mcp_requests.node_id`). `dbabrain mcp
  register [--admin EMAIL]` sends `POST /node/register` (Bearer node token) `{node_id, admin_account,
  cert_seconds?}`; the admin must be the account the token belongs to. The Worker binds `dbb:nodeid:<id>` ->
  `{owner, node (token SHA-256), registered_at}` and the admin's own route in one step and answers a certificate
  `dbbr1.<payload>.<Ed25519>` signed with the pass key: `{v, node_id, admin_account, node, registered_at, cert_id,
  issued_at, valid_until, tunnel_key_seconds, tunnel_key_max_seconds, contact_seconds, skid}` - `contact_seconds`
  is the contact window N, dbabrain.dev's `NODE_CONTACT_SECONDS` (21600), signed, never the node admin's. Refused: a node_id bound to another
  live token (a copied store cannot register a second identity), a second node_id for an account whose registered
  node's token is live (relink to move it); a relink keeps the node_id. The node checks the certificate offline
  (`node_registration.check_certificate` / `verify_certificate`: signature, node_id, admin, token hash, term, N) - and
  the server record the answer carries (`server_record`, below) - before storing both in one write of the node's row;
  `relay.registration_of(node)` re-checks it - a relink or an expiry makes it none.
- **The certificate is the key to the node's premium features** (the operator, 2026-12-17): it lives
  `NODE_CERT_SECONDS` (a longer ask answered at `NODE_CERT_MAX_SECONDS`; both 14 days, `vars`), the admin rotates it
  by registering again - the one before is superseded, nothing renews by itself. `GET /node/status` (Bearer node
  token) answers `{node_id, cert_id, issued_at, valid_until, state: active|expired|revoked|none, revoked}` and its
  signed form (`relay.keep_status`, `db.node_certificate.keep_status`); the operator revokes with `POST /admin/node/revoke {node_id | email}`
  (`AUDIT_TOKEN`).
- **The node connects with its node_id** (`x-dbabrain-node-id`); the Worker counts it only when registered for that
  very token. A node never registered connects as before - its linked account alone - and its `accounts` and
  `invite` messages are refused with why.
- **A route to another person's node is made only by redeeming that node's invitation.** The node states
  `{"type": "invite", "token_sha256", "expires_at"}` (at most 30 days; `invite-revoke` withdraws it); the person
  opens `<dbabrain.dev>/invite/<node_id>/<token>` - the address of the node's server record (`relay.invite_url`) -
  signs in at Access, and the
  Worker sends that node_id's socket `{"type": "invite-redeem", ...}` with a pass over `{"email","token_sha256",
  "type"}`; the node's `redeem_invite` answers `invite-result`. On ok the email is routed (`dbb:route:<email>` ->
  `{owner, node_id, tunnel_key_seconds, allowed_apps, at}`, 7 days from the last statement); a route to another
  node moves (the page says so); an account with its own linked node is never routed away. One-time is the node's.
- **The node's list** `{"type": "accounts", "accounts": [{"account", "tunnel_key_seconds", "allowed_apps"}]}` (at
  connect, within 15 s of a change, at least daily) sets the term and apps of emails routed to this node_id and
  drops those it no longer names - it never makes a route. The answer `accounts-ok` carries `routed`, `refused` and
  `accounts: [{account, tunnel_key_seconds_stated, tunnel_key_seconds}]`.
- **The pass** adds, signed: `node_id`, `client_id`, `client_name`, `key_id` (hex SHA-256 of the access token),
  `key_iat`, `key_exp`, `ip`, `country`, `ua`, and `request_id` (the call's `DBB_REQUESTS` row - see *Both ids of a
  relayed call*); `account` is the node's admin, `user` who asked.
  `frame_pass.check_pass` refuses a pass for another node_id, and a routed user's pass that does not name its own.
  The verified pass is the frame's `server.PASS`.
- **The tunnel key** (the OAuth access token) lives min(the account's stated `tunnel_key_seconds` or
  `TUNNEL_KEY_SECONDS`, `TUNNEL_KEY_MAX_SECONDS`) - both 14 days, `vars`; the admin's too, no exemption. A longer
  stated term is accepted and answered at the most. No refresh token; a refresh of a grant from before 2.3 is
  refused `invalid_grant`; a new sign-in through the same app revokes that app's earlier grant. **The Worker checks
  each key's age at every `/mcp` request** against the lifetime as of now: past it, or made for longer than it now
  allows, is refused 401 (`WWW-Authenticate: Bearer error="invalid_token"`, the app signs in again), its grant
  revoked, an audit row `key_expired_by_policy`. A key from before 2.3 carries no issue moment and is taken as its
  end less the library's hour. A max below its default (key or certificate) stops the Worker from starting.
- **The registry is Oracle, and only Oracle** (2.3, the operator 2026-12-17: *no exceptions, no fallback*):
  `REGISTRY` must be `oracle` with the secrets `ORDS_URL`, `ORDS_USER`, `ORDS_PASSWORD` - anything else stops the
  Worker at start; there is no KV mode, no cache and no "last answer" (`local_e2e.py` runs against a made-up ORDS,
  `connector/worker/test/fake_ords.py`). Tables (`connector/worker/oracle/0001_node_registry.sql`,
  `0002_keys_and_ai_ledger.sql`): `DBB_NODES`, `DBB_NODE_TOKENS`, `DBB_NODE_KEYS`, `DBB_NODE_REGISTRATIONS`,
  `DBB_NODE_CONNECTIONS`, `DBB_INVITES`, `DBB_ACCOUNT_ROUTES` (stated and effective term), `DBB_ACCOUNT_SETTINGS`
  (history), `DBB_TUNNEL_KEY_ENDS`, the dbabrain keys and the AI ledger - tokens, keys and invitations by SHA-256
  only; nothing deleted, an ended row gets its moment. Unread or unwritten is refused - 503, nothing done; a node
  connects only registered (`x-dbabrain-node-id` registered for that node token). `connector/README.md` has the
  whole.
- Held by `connector/worker/test/routes.test.mts`, `connector/worker/test/registry.test.mts`,
  `tests/mcp/test_a_node_checks_each_frame_itself.py`, `tests/mcp/test_a_node_states_the_accounts_that_reach_it.py`,
  `tests/mcp/test_a_node_registers_before_anyone_is_added.py` and section I of `connector/worker/test/local_e2e.py`.

### The certificate opens the premium features (2.3)

The operator, 2026-12-17 (plan `audits/20261217_plan_mcp_users_levels_grants.md` 0b, item 10): *the node's key, with
the admin email, is the key that runs the premium features*; *a node not registered does not run them at all*. The
node's registration certificate - not the dbabrain key - opens reports, backup / restore, SRE, the MCP tools that
change something and the assistant; **there is no transition**: a node without a valid certificate runs none of them,
whatever key it holds. The dbabrain key stays what links a node the first time (`connect`).

- **The order on a node:** `dbabrain key-request` (the key) -> `dbabrain mcp connect` (the link) -> `dbabrain mcp
  register` (the certificate, 14 days at most) -> the premium features run. **Every 14 days** the admin runs
  `dbabrain mcp register` again: the new certificate supersedes the one before; nothing renews it by itself.
- **What holds** (`lib.node_registration.certificate_standing`, read by `db.node_certificate.node_standing`): the
  signature of a key this release ships; this node's node_id (the store's); the SHA-256 of the node token held now;
  `valid_until` ahead; the contact window N in it (below); its admin the account the node is linked for and an **active admin user of the store**
  (`active`, `level` at the tool table's `admin_level`); and **dbabrain.dev's confirmation within N seconds** (2.3,
  plan 0b.12): the node keeps dbabrain.dev's signed `GET /node/status` answer (`dbbs1.<payload>.<Ed25519>`, the
  key and `skid` of `dbbr1`; `connector/README.md` has the format) in its row of the store, and it must be for this
  node_id and node token, about **this** `cert_id`, say
  `active`, and have `checked_at` no more than N seconds ago. A state this release does not know is refused, never
  read as active.
- **N, the contact window, is dbabrain.dev's** (plan 0b item 16, the operator 2026-12-17: *it should be only usable,
  never changed or set*): the Worker signs its policy into every certificate as `contact_seconds` (a JSON integer,
  seconds; `NODE_CONTACT_SECONDS`), and the node reads N from the verified certificate and from nowhere else
  (`lib.node_registration.contact_seconds_of`). A certificate that carries none - every one made before this release
  - or one that is not a whole number of seconds, 1 or more (0, negative, a fraction, a string), is **invalid**, the
  refusal naming `dbabrain mcp register` for a current one; there is no default. Until this release N was the node
  admin's word (the `mcp contact-set` command, kept sealed in the node's row): an admin who can set N can set it so large
  that the contact check means nothing, so the command is gone. A row written then still holds the field: it opens,
  and its value is never read (`db.node_certificate.RETIRED_FIELDS`; the row's next write leaves it out).
- **Refused, said why:** no certificate (a state: a hand run exits 0), expired at a moment, for another node_id or
  another token, its admin not the linked account or not an active admin, revoked, superseded, no signed answer, an
  answer older than N, no N in the certificate - each naming `dbabrain mcp register` (a hand run exits 3). A
  restore a person asks for is refused too (the operator, 2026-12-17).
- **Asked online every N/4 seconds** by the scheduler's watch (`db.node_certificate.keep_status_on`, on the store
  its scan reads, N read from the certificate), and at `dbabrain mcp register` and `connect`. A signed answer is kept only once its signature, its node_id and its token
  check. **A check that fails keeps nothing** - a 503 with no `signed` field from a registry or signing key out of
  reach included - and is never "the last answer": the kept proof ages out N seconds after dbabrain.dev made it, and
  the features stop, said. Until 2.3 the answer lived in `runtime/node_certificate_status.json` and an unreachable
  dbabrain.dev kept the last one for up to 14 days.
- **Register refuses what it cannot finish:** an answer with no certificate or no server record, a certificate,
  server record or signed status that
  cannot be stored and read back the same, or a status that does not confirm the new certificate - no user is
  written, and the refusal (`status_not_kept`, `not_stored`) says which.
- **Warned before:** the admin is told on Telegram once a day inside `certificate_warn_days` (`data/mcp_tools.json`)
  before `valid_until` ([03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23)).
- **Deploy order** (plan 0b item 10): this code reaches a node only once it can register at once - the Worker
  deployed first, then the node's code, then `dbabrain mcp register` before its next scan - or its backups stop at
  the first scan.

### One place, and dbabrain.dev's address signed (2.3, plan 0b.15)

The operator, 2026-12-17: *don't keep one thing in each place - it is inconsistent*; and *dbabrain.dev's address is a
signed record*.

- **One row of the store.** Everything a node holds from dbabrain.dev - the node token, the linked account, the server
  record, the registration certificate (which carries N) and dbabrain.dev's last signed status - is one row of
  `mcp_node_registration` ([01](./01_runtime_store.md)) beside the node_id (`mcp_node_identity`), all five in **one
  envelope** sealed with the store's passphrase (`lib.secret_text`, as the repository keys and the backup
  certificates are) - one key derivation per read, and no read sees half a write. `db.node_certificate.held` reads
  it, `hold` writes some fields over the version it read (`state_version`; a writer that lost the race reads again
  and writes over the newer row, three tries), reads back and compares. `dbabrain control rotate-passphrase` re-seals
  it as a new row and retires the old (`db.passphrase_rotation`, like the other envelopes). Until 2.3 five of them were
  refs of the secret file (`DBABRAIN_MCP_NODE_TOKEN`, `_ACCOUNT`, `_REGISTRATION`, `_STATUS`,
  `DBABRAIN_MCP_CONTACT_SECONDS`) that a deploy re-made from the master's plaintext source and a `--merge` had to carry
  back; **nothing reads those refs now, and nothing falls back to them** - a node linked before runs `dbabrain mcp
  connect --relink`, then `dbabrain mcp register`.
- **No address in the code.** `lib.dbabrain_key.DEFAULT_SERVER` is gone. The dbabrain key carries the address it was
  issued for, signed (`srv`, an https origin); a key without one links nothing and says to get a new key
  (`dbabrain key-request '{"server": "https://..."}'` - `server` is required there, and the key must name it).
  `mcp connect` (and `--relink`) goes to the key's `srv`.
- **The server record** - `dbbu1.<b64url JSON>.<b64url Ed25519 over "dbbu1.<b64url JSON>">`, payload `{v: 1, skid,
  server, node: <SHA-256 hex of the node token>, issued_at}` - is answered by the Worker with the link
  (`/node/link/key`) and with `register`. The node keeps it only when (`lib.node_registration.verify_server_record`)
  the prefix is exactly `dbbu1`, the signature is a key this release ships (by `skid`), `node` is the SHA-256 of the
  token it holds, and `server` is an https origin **equal to the address it called**. Its own prefix: never read as a
  key (`dbbk1`), a certificate (`dbbr1`), a status (`dbbs1`) or a pass (`dbbf1`), nor they as it.
- **Every later call** to dbabrain.dev - the relay's WebSocket, `register`, `/node/status`, the invitations and the
  accounts on the socket, the assistant's AI relay - takes the address from the stored record, **verified again on
  every read**. No record, or one that does not hold (another token after a relink, a forged one), is refused naming
  `dbabrain mcp connect --relink`; never a default. (`key-status` asks `/key/status` at the key's own `srv`: a
  `common.cli` command cannot read the store, R04.)
- Held by `tests/lib/test_dbabrain_devs_address_is_a_signed_record.py`,
  `tests/db/test_the_gate_reads_the_node_certificate_where_it_lives.py`,
  `tests/db/test_a_passphrase_change_retires_the_old_envelopes_and_keeps_them.py`,
  `tests/mcp/test_mcp_connect_links_by_the_nodes_key.py` and `tests/mcp/test_a_node_registers_before_anyone_is_added.py`.
- Held by `tests/lib/test_a_node_certificate_opens_the_premium_features.py`,
  `tests/mcp/test_a_node_registers_before_anyone_is_added.py`, `tests/mcp/test_the_mcp_users_admin_commands.py`
  (no `contact-set`), `tests/db/test_the_gate_reads_the_node_certificate_where_it_lives.py`,
  `tests/jobs/test_a_keys_end_is_said_before_and_after_it.py` and
  `tests/reports/test_the_scheduler_starts_gated_work_only_with_a_key.py`.

### The build and the data key (2.4.0.1)

The operator, 2026-12-18 (plan `audits/20261217_plan_premium_features_hard_to_bypass.md`, layers 2 and 3 - his
answers win over the plan's design): *record the build only*; *every registered node gets its data key*, wrapped with
`age`. Built here: layer 3 whole, and layer 2's phases 2.1 and 2.2 - the identity, the keyring, the gate and the
signature format. **Nothing signs a catalog row yet** (phases 2.3-2.6: the catalog's writers, the rows written
before, the readers, the reports).

- **The build is stated, recorded and compared on the operator's master - never a reason to refuse.** `dbabrain mcp register` sends `build`
  in its body - `{digest, version, file_count, files: [[path, size, sha256], ...]}`, this process's package measured
  by `lib.build_digest` ([13](./13_common.md#which-build-this-is-build-digest-2401)); every status ask (the
  scheduler's watch, `register`, `connect`) sends `x-dbabrain-build` and `x-dbabrain-version`. A build that cannot be
  measured (a symbolic link in the package) is said, and nothing is sent. dbabrain.dev signs the build as stated into
  the certificate (`build: {digest, version}`), and the node refuses a certificate that signs another one. After its
  answer, dbabrain.dev records the build **as stated** (`DBB_NODE_BUILDS`, with the files at register) and compares
  nothing: measuring a wheel took 300-550 ms of CPU and the operator's Workers plan gives 10 ms a request. The
  operator's master compares (`connector/compare_builds.py`, the connector's README says how it is run):
  it downloads the wheel PyPI publishes for that version, checks it against PyPI's own sha256, measures it with
  `lib.build_digest.wheel_files` and records `release`, `changed` (the differing files named, as many as it is asked)
  or `unknown_version` (PyPI publishes no such version - every private-tree build, whose version is not a public
  one) back with the operator's token; PyPI out of reach is said by name there and nothing is recorded. The status
  answer carries an unsigned `build` field - the master's latest verdict on the stated build, or `stated` (recorded,
  not compared yet) - which the node keeps in `mcp_node_builds`, a row per change
  (`db.data_keys.record_build_answer`; `stated` is no verdict, so its `state` column stays empty and the answer
  keeps the word). A word that is not about the build stated, or none (a Worker before
  2.4.0.1), is said and not kept; **it never undoes the proof of contact**, which is about the certificate.
  `mcp register` answers `build` (`{stated, answer, recorded, why}`) and `data_key` (the dkid); `db.cli node-status`
  says the build measured, the build the certificate states and dbabrain.dev's verdict, each or why it is not known.
- **The data identity** (`mcp_node_data_identity`, schema 11, [01](./01_runtime_store.md)): an age X25519 key pair,
  made once by `register` (`db.data_keys.recipient`), sealed with the store's passphrase like the registration row,
  shared by the master and the worker, kept across a relink, re-sealed by `dbabrain control rotate-passphrase`.
  `register` sends its public half as `data_recipient`.
- **The data key.** dbabrain.dev makes a fresh random 32-byte key for every certificate, wraps it with age to that
  recipient (`connector/worker/src/data-key.ts`, the `age-encryption` package) and signs it in as `data_key: {dkid,
  recipient, wrapped}` - `dkid` the first 16 hex of SHA-256(`"dbbd1-dkid"` || key). It keeps only the dkid and the
  recipient (oracle/0010). The node opens it with its identity before anything is stored: wrapped to another
  recipient, not opening, not 32 bytes or not the key its dkid names refuses the whole registration
  (`db.data_keys.checked_data_key`); then the key goes into the **keyring** (`mcp_node_data_keys`, by dkid, with the
  certificate it came in - its proof; never deleted) and only then the certificate into the registration row.
  `db.data_keys.load` opens every key again into memory, each certificate checked (dbabrain.dev's signature, this
  node, this recipient) but not against the token or the term held now - a key from before a rotation or a relink
  still verifies what it signed. The key itself is never written. typage wraps and pyrage opens: held to
  `tests/fixtures/data_key_wrap_vector.json` on both sides.
- **The gate: `no_data_key`.** A certificate that carries no data key (a node that sent no recipient), or one whose
  key the keyring does not hold, opens nothing - judged after the contact, refused naming `dbabrain mcp register`
  (`lib.node_registration.certificate_standing`, `data_key_ids` read from the keyring by `db.node_certificate`).
- **The signature** (`lib.data_signature`, [14](./14_lib.md)): `dbbd1.<dkid>.<base64url HMAC-SHA256>` over the kind,
  the node_id and the fact's fields; verdicts `ok`, `unsigned`, `mis_signed`, `unknown_key`, `refused_at_migration`.
- **The catalog signs** (phase 2.3, `db.data_signing`, [08](./08_backup_restore_app.md#the-catalogs-facts-are-signed-with-the-nodes-data-key-2401)):
  every writer of a fact a restore acts on signs it in its transaction with the key the held certificate names
  (`signer_here`, opened from the node's store, kept by a process for 300 s); the `backup_restore` door opens it right
  after the gate, so a node that cannot sign refuses before a file is written on any server.
- **What this does not make impossible** ([security](./security.md#a-changed-build-and-the-data-key-2401)): a copy
  changed to state the published digest states it; the record makes a change visible and costly, the key makes a
  catalog written without registering not verify on a registered node.
- **Deploy order:** Oracle `0009_builds.sql`, then `0010_data_keys.sql` (`connector/apply_migration.py`), then the
  Worker, then the node's code, then `dbabrain mcp register` on each node before
  its next scan - a node of this release with a certificate from before holds no data key, and its gate is closed
  until it registers again.
- Held by `tests/lib/test_a_build_is_measured_by_its_files.py`, `tests/lib/test_the_master_compares_each_stated_build_with_pypi.py`,
  `tests/lib/test_a_data_signature_says_what_it_covers.py`,
  `tests/db/test_the_node_keeps_every_data_key_it_was_given.py`,
  `tests/db/test_node_status_says_the_build_and_what_dbabrain_dev_recorded.py`,
  `tests/mcp/test_a_node_registers_before_anyone_is_added.py`, `tests/lib/test_a_node_certificate_opens_the_premium_features.py`,
  `tests/db/test_the_gate_reads_the_node_certificate_where_it_lives.py`, and the Worker's `test/builds.test.mts`,
  `test/data-key.test.mts` and `test/local_e2e.py` section O.

### dbabrain keys on the same Worker (1.0.0)

The device sign-in also issues **dbabrain keys** (`connector/worker/src/key-token.ts`,
`key-issue.ts`): `POST /node/link/start` with `{"purpose": "key", "node"}`, the approval page says
what the key unlocks and for how long, and `/node/link/poll` answers `{email, dbabrain_key}` once. A
key is `dbbk1.<payload>.<Ed25519 signature>`, signed with the Worker secret `KEY_SIGNING_JWK` (its
public `x` ships in `lib.dbabrain_key.SIGNING_PUBLIC_KEYS`); 14 days, 365 for an account in
`OPERATOR_EMAILS`; one active key per account (the earlier is marked `replaced`). KV keeps each key's
SHA-256 -> `{kid, email, iat, exp, state, node}`, never the key. `GET /key/status` (bearer: the key)
answers its state - `active`, `grace`, `ended`, `replaced`, `revoked`, `unknown`; `POST
/admin/key/revoke {email | kid}` takes `AUDIT_TOKEN`. The sign-in is the only way a key is issued - for
the public demo's account too (the operator, 2026-12-17: *every key must be issued on dbabrain.dev*);
the operator's `POST /admin/key/issue` is gone. The audit trail gains `key_issue` (method `free` /
`operator`; `admin` only in rows of before 2026-12-17) and `key_revoke`. `dbabrain mcp connect` needs a key on the node; `serve` and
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
| `dbabrain mcp connect [--home DIR] [--relink]` | this machine as YOUR node of dbabrain.dev: links it once with the node's own dbabrain key, at the address the key names (its signed `srv`; no `--server` since 2.3) - no browser; a service without that route links nothing - keeps the token, the account and the server record dbabrain.dev answers in the node's row of the store, then keeps one outbound WebSocket at the record's address; every frame's pass is checked before a tool runs; every request is answered by the SDK's own server in this process and logged with `asked_by`. A link not approved, or a token refused, ends in one sentence (exit 1) |
| `dbabrain mcp connect --wait-for-link` | the same, **as a service** (0.40.0): never starts a link - with no token it says once that the node is not linked and reads the store again every minute; a refused token is set aside until a new one is stored; a refused registration (403 / 409 at connect) waits, reading only the store, until a new certificate (or token) is there. The token comes from a `connect` run once by hand. The estate runs it on the worker as `APP-MCP-CONNECT` (repeat 0, timeout 0, retry 60); it is not in the shipped schedule, which holds only what runs on an empty install. `kill -USR1 <pid>` writes every thread's stack to its stderr (2.3, [above](#way-2---claudeai-through-dbabraindev-every-user-their-own-databases-0380)). Held by `tests/mcp/test_a_node_service_waits_for_its_link.py` |
| (the node's secrets) | read again when `data/encrypted_secret_text.json` changes (its mtime and size; 0.40.0): a secret a config push brings is usable, and redacted, at the next request, with no restart. Held by `tests/mcp/test_an_mcp_node_reads_a_secret_stored_after_it_started.py` |
| `dbabrain mcp call TOOL ARGS [--home DIR]` | one tool without Claude; `ARGS` is JSON, `@file` or `-`; a command tool takes `{"request": {...}}`, read-store its fields flat or wrapped the same way (2.2); exit 1 when the tool refuses |

Proven 2026-11-11 on the master: the SDK's own stdio client listed 101 tools (99 commands, 2 on the
store), `run-sql` / `db-status` / `list-databases` answered from a SQL Server by its `server_id`,
`store_query` refused a `DELETE`, and each call was a `job_runs` row.
