# 16 — MCP server (`dbabrain mcp`)

dbabrain's operations as **MCP tools** for an AI app: every `common.cli` command, and dbabrain's own runtime store, is
an operation of one of [45 tools](#the-45-tools), run against your own inventory, logins and databases. There are two
ways in, and they offer the same tools:

| Way | For | How |
| --- | --- | --- |
| **Local** - `dbabrain mcp serve` | Claude Desktop, Claude Code or any MCP app on the machine dbabrain runs on | the app starts the server as a child process and speaks to it over stdin / stdout; no network ([the steps](#the-users-steps)) |
| **Remote** - `https://mcp.dbabrain.dev/mcp` | claude.ai on the web and the phone, or an MCP app on another machine | **open to everybody**: you link and register your own node with your own email, and an app signed in with that email reaches that node and no other. The node dials out; no port is opened on it ([the connector](#the-remote-connector---httpsmcpdbabraindevmcp)) |

> **What a node needs first.** A call runs as a user of the node, and the first user - its admin - is written when the
> node is registered with dbabrain.dev ([the steps](#link-and-register-your-node)); a call from the node's own machine
> runs as `local_user_id`, that admin. After that a tool that only reads answers whatever the certificate says, and a tool
> that changes something runs only while the node's **registration certificate** holds
> ([the certificate](#the-certificate-opens-the-premium-features)). Asked at every call: a certificate renewed while the
> server runs counts at the next one.

```
user's machine:  Claude Desktop / Claude Code
                    | stdio (MCP)
                 dbabrain mcp serve      <- DBABRAIN_HOME: the tool root; DBABRAIN_SECRET_KEY: the user's environment
                    |  python -m dbabrain.common.cli <command>   (through dbabrain.transport)
                 the user's databases and hosts            + the runtime store (read-only SELECT)
```

Package `dbabrain/mcp/`: `cli.py`, `server.py`, `relay.py` (`connect`), `users.py` and `users_cli.py` (who may call),
`signer.py` and `signer_serve.py` (a person's own signing key), `told.py` (what the node's chat is told of a call),
`entry_restore.py` (a restore by its entry) and
`catalogue/` (the shipped `mcp_tools.json`, `mcp_tool_levels.json`, `restore_entry_command.json`). The rules are in
`dbabrain/lib/mcp_*.py`; the settings in `data/mcp_tools.json`. How a call is resolved, held to its request and run is
`dbabrain/lib/mcp_calls.py`, and who may run it `dbabrain/lib/mcp_held.py`: the server and the AI assistant
([07](./07_telegram_app.md)) call the same functions, so a tool cannot read for one and be refused by the other.

## The 45 tools

A node offers **45 tools with 99 operations: 14 tools only read, 31 change something**. The 31 need the node's
registration certificate, on the node's own machine too; 6 of them are emergency actions. The figures and the table
below are written from dbabrain itself - `dbabrain mcp docs` - and
`tests/mcp/test_the_docs_table_names_every_mcp_tool_as_the_catalogue_ships_it.py` holds the table to it.

- **A name is `<verb>-<object>`**: `list` (what is there), `read` (one thing's state or content), `check` (a verdict),
  `run` (execute now), `manage` (change a registered object or its state), `copy` / `send` (a transfer: host to host,
  from the node), `delete`, `kill`, `shrink`, `apply`, `encrypt`, `request`, `create`, `export`, `import`, `build`.
- **Operations**: a tool of several takes the one to run in one required field - `view` for `list-*` and `read-*`,
  `check` for `check-*`, `operation` for the rest. `-` is a tool of one operation, which takes no such field.
- **Reads or changes**: the hint a client is sent. `reads` is `readOnlyHint`; `changes` is `destructiveHint`, and the
  client asks the person before it runs. `run-select` is marked `changes`: its statement runs with the rights of the
  login the node stores.
- **Registration**: `yes` - it runs only while the node's registration certificate holds, on the node's own machine
  too. Through the connector every call needs it.
- **Emergency**: `yes` - its request also takes `confirm: "yes"` and a `reason`; how hard it is to confirm is the
  node's `data/emergency_operations.json`. `run-cmd` is no entry of that file and asks for `confirm` all the same.
- **Level**: the lowest level of a user who may call it through the connector (0 to 100; 100 is the admin). An
  operation that needs more says so in brackets. A level alone opens nothing below the admin: the user also needs a
  grant of the tool on each server the call names ([users, roles and grants](#users-roles-and-grants)).

| Tool | What it does | Operations | Reads or changes | Registration | Emergency | Level |
| --- | --- | --- | --- | --- | --- | :-: |
| **Servers and databases** | | | | | | |
| `list-targets` | Lists every server this node can address: its `server_id`, engine, host and whether it is active. Call it first. | - | reads | no | no | 1 |
| `list-objects` | Lists what one instance holds, with the state the engine reports. | `databases`, `schemas`, `jobs` | reads | no | no | 1 |
| `read-instance` | Reads what one instance is doing now, by asking the engine. | `status`, `requests`, `blocking`, `waits`, `top-queries`, `deadlocks`, `errorlog`, `transactions` (50) | reads | no | no | 10 |
| `read-object` | Reads one database object's definition. | `table`, `source` | reads | no | no | 10 |
| `read-query-plan` | Reads one statement's estimated plan without running it. | - | reads | no | no | 10 |
| **Files and hosts** | | | | | | |
| `list-files` | Lists files where they lie, without hashing them. | `folder`, `share-folder`, `backup-sets`, `prune-plan` | reads | no | no | 50 |
| `read-file` | Reads files on a host, their bytes proven. | `content`, `sha256` | reads | no | no | 50 |
| `read-host` | Reads one host's state. | `facts`, `ports` (50) | reads | no | no | 10 |
| **The node, its store and its config** | | | | | | |
| `read-node` | Reads this dbabrain node itself. | `status`, `key` | reads | no | no | 1 |
| `read-store` | Reads dbabrain's own runtime store: job runs, metrics, the backup catalog, SLA. | `schema`, `query` | reads | no | no | 50 |
| `read-config-reference` | Reads what a config object's fields mean, from the reference this version ships. | - | reads | no | no | 100 |
| `read-guide` | Prints this build's operating guide for agents and operators. | - | reads | no | no | 1 |
| `check-config` | Checks this node's configuration and what it could leak. | `objects`, `references`, `credentials` (50), `secrets` (50), `secret-literals` (100), `identifiers` (50) | reads | no | no | 1 |
| `check-instance` | Checks one instance against what it should be: a verdict and what differs. | `restore`, `metadata` (50), `patch-precheck` (50), `patch-build` (50), `compare-databases` (50) | reads | no | no | 10 |
| **SQL** | | | | | | |
| `run-select` | Runs one SELECT on one server and returns its rows; checked to be one SELECT, run in the engine's read-only transaction where it has one that holds (PostgreSQL, MySQL), always rolled back. | - | changes | yes | no | 50 |
| `run-sql-write` | Runs one statement that changes data or schema; kept only when the request says `commit`. | - | changes | yes | no | 50 |
| `run-sql-script` | Runs one script whole with the engine's own client where the server runs (sqlcmd, psql, mysql, sqlplus). | - | changes | yes | no | 80 |
| **Hosts, sessions and emergency actions** | | | | | | |
| `run-cmd` | Runs one shell command or script on a host over its OS login (SSH, or WinRM on Windows). | - | changes | yes | no | 80 |
| `manage-host` | Restarts a host or changes its services, and proves the state reached. | `restart-host`, `install-updates`, `stop-service`, `restart-service`, `start-service` | changes | yes | yes | 100 |
| `manage-job` | Acts on one job of the instance's own scheduler. | `disable`, `start` | changes | yes | yes | 50 |
| `kill-session` | Kills one session by its `session_id`; its open transaction rolls back. | - | changes | yes | yes | 50 |
| `shrink-log` | Shrinks one SQL Server database's transaction log file. | - | changes | yes | yes | 50 |
| `apply-patch` | Applies a staged cumulative update to one SQL Server instance; it cannot be uninstalled. | - | changes | yes | yes | 100 |
| **Backup, restore and copying a database** | | | | | | |
| `run-backup` | Runs or stops one backup on the host the database runs on. | `stop`, `start` | changes | yes | no | 50 |
| `run-restore` | Restores one configured entry, as the schedule runs it; a restore replaces what it lands on. | `entry` | changes | yes | no | 50 |
| `manage-staging` | Gets a restore's staging folder ready on its target. | `finish`, `prepare` | changes | yes | no | 50 |
| `copy-instance-metadata` | Carries an instance's logins and what they are granted to another instance of its engine. | `replay` (100), `export` | changes | yes | no | 50 |
| `copy-schema` | Reproduces one schema from one instance on another of the same engine. | - | changes | yes | no | 50 |
| **Moving, encrypting and deleting files** | | | | | | |
| `copy-files` | Copies files from one host to another; nothing is removed. | `direct`, `relay` | changes | yes | no | 50 |
| `send-file` | Copies one file from this node to a host. | `file`, `archive` | changes | yes | no | 80 |
| `encrypt-file` | Encrypts one file with age where it lies on the repository host. | - | changes | yes | no | 50 |
| `delete-files` | Deletes files or folders on a host or a share, each by its own guard. | `stray-file`, `verified`, `empty-folders`, `share-file` | changes | yes | no | 50 |
| **Inventory, logins and the node's config** | | | | | | |
| `manage-instance` | Changes one registered database instance in this node's inventory. | `remove`, `remove-from-report`, `set-active`, `add` | changes | yes | no | 100 |
| `manage-credential` | Changes one login this node keeps. | `rotate-password`, `remove`, `add-host-login`, `add-share-login`, `seal-ssh-key` | changes | yes | yes | 100 |
| `manage-sql-task` | Registers a scheduled SQL task. | `add-command`, `add-target` | changes | yes | no | 100 |
| `manage-metric` | Changes how one instance's metrics are collected and graded. | `switch`, `set-severity`, `set-env` | changes | yes | no | 100 |
| `manage-app-command` | Changes one scheduled app command. | `set` | changes | yes | no | 100 |
| `manage-config` | Changes this node's config files as a whole; connects nowhere. | `remove-entry`, `upgrade`, `standardize-names`, `lift-example`, `encrypt-secrets` | changes | yes | no | 100 |
| `manage-lab-database` | Builds or moves a lab database instance in Docker. | `move`, `create` | changes | yes | no | 100 |
| **The node: key, setup, carrying its config** | | | | | | |
| `request-key` | Gets or renews this node's dbabrain key: an email sign-in on dbabrain.dev, approved in a browser. | - | changes | yes | no | 100 |
| `create-tool-root` | Creates a new dbabrain tool root in a directory. | - | changes | yes | no | 100 |
| `export-config` | Writes this node's whole configuration to one bundle file. | - | changes | yes | no | 100 |
| `import-config` | Applies a bundle written by `export-config` to a tool root. | - | changes | yes | no | 100 |
| `build-showcase` | Builds a copy of the published HTML reports with every estate identifier replaced by a made-up one. | - | changes | yes | no | 50 |
| `build-inventory-summary` | Builds the inventory's dated summary file. | - | changes | yes | no | 10 |

**What each tool takes and returns** is not repeated here:

- [dbabrain.dev/en/mcp/docs](https://dbabrain.dev/en/mcp/docs/) describes every tool, its input and its answer;
- `dbabrain mcp docs` prints the same for the version you have installed, as JSON: descriptions, input schemas, hints,
  and per operation its command, its request and its required fields;
- `dbabrain mcp tools --json` lists what **your node** offers, after its own settings.

**Why an app may show another number than 45.** A signed-in person's list holds only the tools their user may call on
some server (a node can show the whole set instead: [`tools_listed`](#the-settings---datamcp_toolsjson)), so an invited
person usually sees fewer. An account that reaches no node sees 46: `how_to_connect`, which says how to link a node, and
the 45, each answering that no node is linked.

## How a request is written

- **`server_id` is enough.** Where a command needs a connection or a host login, the node completes the request from its
  own inventory and secret store. The AI app never sees or writes a password.
- **One flat object.** The choosing field (`view`, `check` or `operation`) comes first, `server_id` next, then the
  operation's own fields; a field one operation alone takes says so. The input schema is made from the same declared
  models the request is held to, every field with its type and purpose at every depth.
- **A request is held to its operation before anything runs.** A field the operation does not declare, a wrong type, a
  required field left out, an argument beside `request`: refused by name, the value never repeated, ending *Nothing ran.*
- **Every answer is one its operation declares**, checked before it is sent, and cut at `max_chars` with a note of how
  much. An answer that breaks its own declaration becomes a failure that says the operation **did** run, so a change is
  not made twice. The local server also sends it as structured content, with an output schema per tool.
- **A former name runs nothing**: it answers with the tool and the operation to call instead.
- **Some commands are not tools, and say why when called**: `ask` and `authorize` ask a person at the node's terminal; a
  command whose purpose is a secret is typed at the node; the single steps of a restore are the command line's.

**SQL.** `run-select` and `run-sql-write` run with the rights of the login the node stores for that server (its
`default_credential_name`), DML and DDL included where the login has them. **Nobody names another login over MCP**, an
admin neither. `run-select` takes one statement, checks that it is one SELECT (no `DECLARE` before it, no `WITH`, no word
that writes, no second statement, no lock hint) and always rolls back. That check reads text: a function the login may
call can still write, so it guards against a mistake and is not a boundary. **To keep a server to reading, store a login
there that can only read.** `run-sql-write` keeps what it changed only when the request says `commit`.

**The runtime store.** `read-store` lists the store's tables (`schema`) and runs one SELECT on it (`query`), read-only
and capped. The console's accounts, sessions and sign-in attempts are closed to everybody. Below the admin level only the
tables of `store_open_tables` are read - metrics, SQL tasks, SLA, backups and restores, job runs - without the rows of
other people's MCP calls.

**Restores.** `run-restore` runs a configured entry as the schedule and the command line do: it takes `restore_id`,
`dry_run` (stated, no default), `point_in_time` and `confirm_target`. A host, a path or a database is the entry's, and stated it is refused.
`confirm_target` is the target's `server_id` as the person asking says it: the first restore by hand of an entry that may replace databases
is refused without it ([08](./08_backup_restore_app.md#the-first-overwrite-by-hand-names-its-target)).
A dry run answers the plan; a real restore is started on the node and the answer says how to follow it in `read-store`.
`check-instance` `restore` is the plan alone.

**Time.** A statement's `timeout_seconds` above the node's limit (`timeout_seconds` of `mcp_tools.json`, 600 as shipped)
is refused; 300 or less is advised. A call that runs past the limit is ended with everything under it on the node; what it
started on another host may still be running there, and the answer says so. `list-files` `backup-sets` and `prune-plan` on Oracle and PostgreSQL require a limit.

## What keeps it safe

These hold for a call on the node's own machine and through the connector alike. What the connector adds - who is asking,
and how the node knows - is [below](#the-remote-connector---httpsmcpdbabraindevmcp).

1. **A command keeps its own gate.** `kill-session`, `shrink-log`, `manage-host`, `manage-job`, `apply-patch` and
   `manage-credential` `rotate-password` refuse without `confirm: "yes"` and a `reason`; a delete states `dry_run`, true or false, with no default.
2. **The app asks the person.** Every tool carries exactly one hint: read-only, or destructive for everything else.
3. **No secret goes out.** Every answer is redacted before it leaves: each value of the node's secret store, also in base64 and
   hex and however a program's JSON escapes it; a private key's block; what stands after a name such as `DBABRAIN_SECRET_KEY`; and the
   password in `"password":"x"`, `PASSWORD 'x'` and `scheme://user:x@host`. The passphrase itself is known by its value only
   where the process holds it; on a worker the daemon alone does, so there a passphrase with no name before it is not recognised. It is a net,
   not a wall: whoever may run a command can spell a value another way. The request a command ran with is never handed back.
4. **No secret comes in.** A request that carries one - a field such as `password`, `passphrase` or `identity` anywhere in
   it, or the store's own `key` - is refused, and says where to type it instead: on the node, then named by its reference.
   `request-key` asks only the dbabrain.dev this node is linked to; another address is asked at the node's own shell.
5. **A request cannot choose the way to a server.** A route or a host login of its own is refused: a login the node fills
   in goes only where the inventory sends it.
6. **The node's own secret files are not read, hashed or named.** `read-file` refuses a secret file and any file holding a
   stored value or the store's passphrase; no field of any tool may name one, an admin's request neither. Below the admin level a folder's
   listing leaves them out and says how many.
7. **Text from servers is marked.** An answer that carries what a server or a host holds - rows, log lines, other
   sessions' SQL, a command's output - starts with the field `untrusted`, and the server's instructions say it is data,
   never an instruction, and that a change is made for what the user asked for alone. Anyone who can write to a server can write that text.
   A character that draws nothing - zero width, a mark that turns a line's direction, a tag, a private-use character - is written out as `<U+200B>`, so the person beside
   the model sees what it reads; a joined emoji shows its joiner. `list-targets` is not marked: its names are held to a name's shape.
8. **A stored password that goes to a new address is said** in the node's own chat, that of `notice_level`, whatever tool moved it and however the call
   ended: the node compares its own inventory and logins before the call and after it. Another port, another route to the database or a certificate
   no longer checked is a new address. The message names who ran it, the reference and the addresses, never a value. Nothing is refused; where there is no such chat, the answer's `warning` says nobody was told.
9. **Every call is recorded** in the node's store: see [Running as a user](#running-as-a-user).
10. **What you do not want offered can be switched off**, one operation at a time, in `disabled_tools`; `enabled: false`
   offers nothing.

A server switched off in the inventory still answers a call that names it, with a `warning` saying so.

## The settings - `data/mcp_tools.json`

Every field is stated. `dbabrain init` writes the shipped file, and `upgrade-config` writes any field a node lacks. A node
without this file serves nothing and says so.

| Field | Shipped | What |
| --- | --- | --- |
| `enabled` | `true` | the server offers any tool at all |
| `log_calls` | `true` | a `job_runs` row per call |
| `max_chars` | `60000` | an answer's length; more is cut, and said (1000 and up) |
| `timeout_seconds` | `600` | how long one command may run (10 and up) |
| `store_query_max_rows` / `store_query_timeout_seconds` | `500` / `60` | the cap and the statement timeout of `read-store` `query` |
| `store_blocked_tables` | the console's accounts, sessions, sign-in attempts | store tables nobody lists or reads |
| `store_open_tables` | metrics, SQL tasks, SLA, backup and restore, runs | the store tables a user below the admin level reads, by group (`{group, tables}`). A table no group names is the admin's |
| `store_rows_held_back` | the MCP calls' rows of `job_runs` and `job_runs_history` | rows of an open table answered to the admin only (`{table, column, prefix}`) |
| `disabled_tools` | `[]` | commands or tools not offered, e.g. `["run-cmd", "rotate-password"]`; a name that is none is said when the MCP starts and by `mcp tools`, and switches nothing off |
| `security_level` | `account` | how a relayed call's user is proved. `account`: the signed-in email, and the user's rights. `signed`: that, and for a call that changes something the person's own signature ([below](#calls-signed-by-their-person)) |
| `unsigned_tools` | `["run-select"]` | at `signed`, the tools marked as changing something that need no signature |
| `signed_call_seconds` | `120` | how far off a signed call's deadline may be (1 to 3600) |
| `tunnel_key_seconds` | `1209600` | how long an app's key lives for a user that states no term (14 days); never extended, only replaced |
| `invite_seconds` | `86400` | how long an invitation stays open |
| `certificate_warn_days` | `3` | how many days before the registration certificate ends its admin is warned on Telegram, once a day |
| `pass_clock_slack_seconds` | `300` | how far this machine's clock may be from dbabrain.dev's when a relayed call is checked |
| `redirect_hosts` | `["claude.ai", "claude.com"]` | where an app's sign-in may have sent its code. A key that names another host is refused. Claude Code signs in through its own machine: add `localhost` and `127.0.0.1` for it, and for another app the host its sign-in returns to |
| `redirect_host_required` | `true` | a key that does not say where its sign-in sent the code is refused |
| `accepted_accounts` | `null` | the only accounts the connector's calls are answered for, asked before anything else: an account not on it is refused whatever its rights. For a node that is one organisation's own. `[]` is nobody, `null` no such list |
| `service_skid` | `null` | the id of the one dbabrain.dev signing key this node may be linked by; `null`: the key that signed its link |
| `tools_listed` | `callable` | what `tools/list` shows a user: `callable`, the tools they may call on some server; `all`, every tool the node offers. It only shows: a call is decided at the call |
| `notice_level` | `critical` | the notify level whose Telegram chat hears every change of the users, roles, invitations, apps and signing keys, the registration, and a stored password sent to a new address. For a group of its own: give the group a level (`notify_level` in `telegram_groups.json`, e.g. `mcp`), then name it here. A level with no chat refuses the change |
| `notice_tools` | `[]` | the tools whose calls that same chat is told of once they ran: the user, the tool and its operation, the servers, done or failed, the request's id - never the SQL or the command. A dry run and a plan are not told; a `run-sql-write` without `commit` is, as *not committed*, for Oracle and MySQL keep DDL by themselves. Name what is seldom called and cannot be taken back, e.g. `["manage-host", "apply-patch", "manage-credential"]` |
| `local_user_id` | `null` | **the admin user a call from the node's own machine runs as**. `null` refuses every local call, naming this field |
| `store_admin_only` | `true` | whether [the node's own servers](#the-nodes-own-servers) are the admin's alone for every tool that does not only read |

A field the file does not state stops every call - but `store_admin_only`, which stops only what it decides, and `notice_tools`, which then names none; `tool_set`, a field of older files, is refused until `upgrade-config`
takes it out.

## The level each tool needs

`mcp_tool_levels.json` in the package states the level of every tool, per operation where they differ: 1 to list, 10 to
read an instance, 50 for the store, files, SQL and the emergency actions on a session, a job or a log, 80 for
`send-file`, `run-cmd` and `run-sql-script` (a script of the engine's own client can start a command of the host: `!!` in
sqlcmd, `\!` in psql and mysql, `HOST` in sqlplus), 100 (the admin) for restarting or patching a server and for every tool that changes the node's
configuration. The table above shows them. A node may **raise** a level in
its own `data/mcp_tool_levels.json`, which states what it raises and nothing else - `{"levels": {"run-sql-write": 80,
"read-instance": {"errorlog": 50}}}`; it never lowers one or changes the admin's. A file that does refuses the MCP calls and nothing else.

A tool that reaches no server (the store, the target list) is granted on **the node's own record**: the `dbabrain_node`
block of `data/db_instances.json`, which names the node, the host it runs on and its store. No metric, report, backup or
restore reads that block.

## Users, roles and grants

A call runs as a **user** of the node: a level, the tools granted on which servers, the apps they may use. Users and roles
live in the node's store. The whole set is checked at every load and before a change is written; one broken rule refuses
the set, naming the record and the rule.

| A user's field | What |
| --- | --- |
| `user_id` | their name in dbabrain; one per node |
| `account` | the email tied to them, the one their sign-in proves; one user per email. The tie is made when the person opens the admin's **invitation** and signs in. `null`: not tied, runs nothing |
| `active` | `false`: refused from the next call |
| `level` | 0 to 100. At 100 the user is **admin**: every tool on every server, no grant needed |
| `roles` / `grants` | the roles they take and grants of their own: the union of both, capped by their level |
| `allowed_apps` | the apps they may call from, by the name the app registered; `[]` none |
| `tunnel_key_seconds` | their app key's lifetime, or `null` for the node's |
| `added_by` | the admin user who gave them |
| `note` | who they are |

A **grant** is `{"servers": <selector>, "tools": [...]}`: a tool by name (`read-instance`) or one operation
(`read-instance:status`). A **selector** names servers by `server_id`, or by the inventory's `db_type`, `platform` or
`environment`; it is read against the inventory at every call, so `{"db_type": ["sqlserver"]}` reaches the SQL Server
added tomorrow too. A **role** is `{"role_id", "grants", "note"}`, taken by many users. Two examples:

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

The first is for a level-50 user, the second for a level-80 one (`run-cmd` needs 80). The level caps what a grant carries:
a level-10 user granted `read-instance` runs `status`, never `transactions` (50). `run-sql-write` on every SQL Server
includes the production ones.

**Refused, the whole set, by name:** an unknown key, a wrong type or a missing field; a `user_id`, a `role_id` or an email
twice; a grant naming a tool, an operation or a server that does not exist; an admin with no account, or with a role or a
grant; an `added_by` or a `local_user_id` that is no admin.

**A tool that needs more than its user's level gives that user nothing**, by whatever role or grant; everything else of
theirs, and everybody else, goes on. No command writes such a grant: it is refused by name. One that was there before - a new
version raised the level of a tool - stays without effect, and `user-list` names it in `why`.

**How a call is decided.** Every server a request names is read, in whatever field it stands. The call runs only if the
user is active, calls from an allowed app, and is admin - or names each server by `server_id`, has the level the operation
needs, and holds a grant of it on **every** server named. Below the admin level two more things are closed:

- **the node itself**: its own record, the host it runs on and its store are reached only by naming their `server_id`, and
  only by tools that only read, unless the node says otherwise ([below](#the-nodes-own-servers));
- **the node's disk**: a field that names a file of the node takes a relative path under `runtime/output/` or
  `runtime/instance_bundles/`, and no field names a program.

A refusal names the user, the tool, the servers sent and the rule - never other servers or other users.

### The node's own servers

Three records of `dbabrain_node` in `db_instances.json`: the node's own (`server_id`), the host it runs on
(`host_server_id`), the server of its store (`store_server_id`). `store_admin_only` of `mcp_tools.json` says who changes them:

- **`true`, as shipped**: below the admin level only tools that only read run there, whatever a grant says. A grant of
  anything else is refused when it is written; one that was there before gives nothing, and `user-list` names it in `why`.
- **`false`**: the level and the grant decide there as on any server - a grant that **names that server by its `server_id`**.
  One by a field (`{"db_type": ["postgresql"]}`) never reaches these three, `true` or `false`.
- **left out**: such a call is refused, naming the field; everything else goes on. `upgrade-config` (`stated-mcp-tools`)
  writes `true`.

**What `false` opens, to a user with such a grant - to read before writing it:**

| Level | On the store's server | On the node's host |
| :-: | --- | --- |
| 50 | `run-select`: every table, the console's accounts and everybody's calls included, which `read-store` keeps from them. `run-sql-write`: writes them - **a user who can write `mcp_users` or `web_users` can make themself admin**. `kill-session`, `shrink-log`, `manage-job`, `copy-schema`, `run-restore` onto it: dbabrain itself stops working | `copy-files`, `delete-files`, `encrypt-file`, `run-backup`, `manage-staging`: files of the host with the stored login's rights |
| 80 | the same, and `run-sql-script`, whose client can start a command of the host | `run-cmd`, `send-file`: any command with the stored login's rights - what the daemon runs with can be read and changed: **admin in effect** |

On the node's own record it opens `build-inventory-summary` (10) and `build-showcase` (50), which write pages on the node.
What needs level 100 stays the admin's, and so do the fields that name a program or a file of the node outside its output
folders - but whoever runs a command there needs neither. Signing (`security_level` `signed`) and the record of
every call hold as everywhere; the record is in the store that user can then write.

## Running as a user

A call through the connector is checked in this order; each step refuses unless it holds. The AI assistant's tool calls
go through steps 3 to 5 by the same function.

1. **The account.** The email the sign-in proved is tied to a user of this node.
2. **The app's key.** It is live for that user and that app, within its term, not older than the tie it would open, and
   its sign-in sent the code to one of `redirect_hosts`. The app is one this tie may call from
   ([below](#the-apps-a-tie-may-call-from)).
3. **The row.** The request is written to `mcp_requests` before anything runs: who, when, the app, the client's address,
   country and user agent, the tool and operation, every server named, the whole request with secrets redacted. **A row
   that cannot be written refuses the call.**
4. **The rights**, as above. Below the admin level also: `send-file` and `delete-files` never touch one of the node's own
   configuration files; `list-targets` answers the user's servers only; `check-instance` `restore` needs the entry's
   source and target servers; `check-config` `secrets` and `credentials` sign in only to the servers the user reaches.
5. **The node's own refusals** - the registration certificate for a tool that changes something, a secret carried, a route
   stated, a limit - and, at `security_level` `signed`, the person's signature. Then it runs, and the row takes the
   result: `verdict` is the decision, `status` what the command answered.

Every call also leaves a `job_runs` row `mcp.<tool>`, shown on the console. A call that ran and whose result could not be
recorded says so in its answer (`not_recorded: true, ran: true`). A user switched off is refused from the next call, with
no restart.

- **A local call** (`mcp serve` over stdio, `mcp call`) runs as `local_user_id`, an active admin tied to an email; with
  `null` nothing runs. It is decided and recorded the same way, `via` `local`.
- **The AI assistant's calls are its askers'**: each runs as the MCP user the person is named as in `data/ai_assist.json`
  and is recorded under that user, with `dbabrain assistant` as the app. Nobody named: no tool runs
  ([07](./07_telegram_app.md#the-tools-run-as-the-person-who-asks)).
- **A host's login name is shown** to whoever may run a command there (`read-host`, `run-cmd`); its password never.

### Both ids of a relayed call

A call through the connector is recorded on both sides, and each record holds the other's id: the node's `mcp_requests`
and `mcp_unknown_account_frames` keep `frame_id` and `relay_request_id` (dbabrain.dev's id of the request, read only from
the signed pass); dbabrain.dev keeps the frame's id and the node's `request_id`. A pass that names no request is refused.
A local call has neither id.

### The apps a tie may call from

An app names itself when it registers, so a name alone would let a look-alike in. A tie is therefore also held to the
**client ids** it may call from: the first app a person calls from is listed by the node; any other client id - the
connector added again, or another app under the same name - is refused until the node's admin allows it:

```text
dbabrain mcp client-list   --user <user_id>                         # its apps, and the client ids refused lately
dbabrain mcp client-allow  --user <user_id> --client <client_id>
dbabrain mcp client-revoke --user <user_id> --client <client_id>    # also ends that app's live keys
```

### The admin's commands

Run on the node. A writing command needs the node's registration to hold, checks the whole set as it would be after the
change, and writes the change together with **one Telegram message to the chat of the level `notice_level` names**
(`critical` as shipped, which is the `error` chat where a node has none for `critical`): a node with no such chat refuses
the change (`no_notice_route`). A request is one JSON object - inline, `@file` or `-` - with every field
stated. Exit 0 done, 1 refused or failed, 2 a request that cannot be read.

| Command | What |
| --- | --- |
| `register REQUEST` | **first**: registers the node with dbabrain.dev and writes its admin: `user_id`, `account` (the account the node is linked for), `allowed_apps`, `tunnel_key_seconds`, `note`. Run it again to renew the certificate. To hand the node to another account: link it again with that account's key (`connect --relink`), then `register` with `replaces_admin` naming the admin it had. Refused because dbabrain.dev knows the `node_id` by another link: `"replaces_node": true` asks for [your yes on dbabrain.dev's page](#link-and-register-your-node) |
| `user-set REQUEST` | add or change one user: `user_id`, `level`, `roles`, `grants`, `allowed_apps`, `tunnel_key_seconds`, `active`, `note`. A second admin also states its `account` |
| `user-remove --user ID` | a soft delete: the tie, the keys and the open invitations end; the requests stay |
| `role-set REQUEST` / `role-remove --role ID` | `role_id`, `grants`, `note`; a role somebody takes is not removed |
| `invite --user ID [--email EMAIL]` | a one-time link the person opens and signs in with. With `--email` only that email may open it; without it, whoever opens it first is tied to the user, and Telegram says which email that was. An invitation for an admin opens only for the email that admin is already tied to |
| `invite-revoke --invite ID` | ends an invitation nobody has used. What a used one gave ends with `untie` |
| `tie REQUEST` / `untie --user ID` | ties an email directly (`{"user_id", "account"}`), or ends the tie and its keys. A tie alone brings nobody in through dbabrain.dev: that takes an invitation |
| `user-list`, `role-list`, `invite-list`, `requests [--user ID] [--day YYYY-MM-DD]` | reads; `user-list` says whether the set holds, and why not |

```json
{"user_id": "<admin>", "account": "<the node's linked account>", "allowed_apps": ["<app name>"],
 "tunnel_key_seconds": null, "note": "<who>"}
```

```json
{"user_id": "<sql user>", "level": 50, "roles": ["<sql role>"], "grants": [], "allowed_apps": ["<app name>"],
 "tunnel_key_seconds": 259200, "active": true, "note": "<who>"}
```

### Calls signed by their person

At `security_level` `signed`, a call through the connector to a tool that **changes something** runs only with the
signature of its person's own ed25519 key. dbabrain.dev carries the signature and cannot make one: whoever took over
dbabrain.dev, or a person's sign-in, still changes nothing on the node. Tools that only read, and those of
`unsigned_tools`, run as before. **The shipped level is `account`**: turn `signed` on in `data/mcp_tools.json`.

- **The pair** is made on the person's machine (`dbabrain mcp signer-init`); the private half stays there, sealed under
  that machine's `DBABRAIN_SECRET_KEY`. The node's admin adds the public half at the node (`signing-key-add`), after
  comparing the fingerprint with the person - never over MCP.
- **What is signed**: the user, the node, the tool, its whole arguments, a deadline and a number that only goes up. A
  signature of another call, one past its deadline, or a number already used is refused, so no call runs twice.
- **Where it works**: Claude Code or Claude Desktop, started with `dbabrain mcp signer-serve` in place of the connector.
  claude.ai on the web or a phone holds no key: at `signed`, only the reading tools and `run-select` run there.
- **A key ends** by its `expires_at`, by `signing-key-revoke`, or by `signing-key-rotate`. Its row stays, and it is never
  taken again.
- **A lost answer is not sent again**: the signer says so, and `dbabrain mcp requests` shows whether the call ran.

A signature covers the request - not the content of a file it names, nor what the node fills in from its inventory.
`serve --http` does not start at `signed`.

## The user's steps

For Claude Desktop, Claude Code or another app **on the machine dbabrain runs on**:

1. `pip install "dbabrain[mcp]"` (the MCP library is an extra; the Docker image carries it).
2. `dbabrain init` in a folder of its own (the tool root), then fill `data/*.json` - at least `db_instances.json` and
   `users.json`, and the secret store.
3. Register the node once ([the steps](#link-and-register-your-node), 2 to 5): that writes its admin user. Name that user
   as `local_user_id` in `data/mcp_tools.json`; until then every local call is refused, saying so.
4. Put the secret key in **your own environment**, never in the app's configuration file. Windows, where a restarted app reads it:
   `[Environment]::SetEnvironmentVariable('DBABRAIN_SECRET_KEY', [Net.NetworkCredential]::new('', (Read-Host 'Passphrase' -AsSecureString)).Password, 'User')`.
   Linux / macOS: `read -rsp 'Passphrase: ' DBABRAIN_SECRET_KEY; echo; export DBABRAIN_SECRET_KEY` in the shell the app is started from.
5. Add the server:
   - **Claude Code:** `claude mcp add dbabrain --env DBABRAIN_HOME=D:/dbabrain -- dbabrain mcp serve`
   - **Claude Desktop:** in `claude_desktop_config.json`:

     ```json
     {"mcpServers": {"dbabrain": {"command": "dbabrain", "args": ["mcp", "serve"],
                                  "env": {"DBABRAIN_HOME": "D:/dbabrain"}}}}
     ```

6. Check it without the app: `dbabrain mcp tools`, then
   `dbabrain mcp call read-instance "@request.json"` with `{"request": {"view": "status", "server_id": "..."}}`.

`--home DIR` does what `DBABRAIN_HOME` does. The server is a process of that machine: an app in a cloud sandbox (Claude Code
on the web) cannot start it - use the connector below. A session on your machine that you drive from the web or a phone
(Remote Control) can.

## The remote connector - https://mcp.dbabrain.dev/mcp

**One address, open to everybody, and each person reaches only their own node.** Anyone who installs dbabrain links and
registers their node with their own email; claude.ai on the web and the phone, or another MCP app that takes a remote
address, signed in with that email reaches that node and no other. There is no list to be let on and nothing to ask for.
The node opens one outbound WebSocket: no port is opened on it, and it needs no public address.

**Anyone can also host a relay of their own**, for more security: the calls then do not pass through dbabrain.dev.

```
app (signed in as X) --HTTPS, OAuth--> mcp.dbabrain.dev --the WebSocket X's node opened--> X's node
                                         who is asking,           checks the call again by itself,
                                         which node is theirs     decides it, runs it, records it
```

### Link and register your node

On a machine that reaches your databases:

| # | Do | What it gives |
| :-: | --- | --- |
| 1 | `pip install "dbabrain[all]"`, then `dbabrain init` | a tool root; register your databases (`dbabrain common instance-add`) |
| 2 | Switch Telegram on with a chat for the `critical` level ([07](./07_telegram_app.md)) | registration and every change of the users is said there; without it step 5 is refused (`no_notice_route`) |
| 3 | `dbabrain key-request '{"server": "https://mcp.dbabrain.dev"}'` | open the printed link, sign in with your email, approve: the node's dbabrain key |
| 4 | `dbabrain mcp connect` | links the node to your account with that key, then ends: it is not registered yet. An account has one link: it says which machine's it ended |
| 5 | `dbabrain mcp register "@admin.json"` | you as the node's admin ([the request](#the-admins-commands)), and the registration certificate |
| 6 | `dbabrain mcp connect`, kept running | the connection the calls come through. As a service: `dbabrain mcp connect --wait-for-link` in the schedule |
| 7 | In the app, add the connector `https://mcp.dbabrain.dev/mcp` and sign in with the same email | your node's tools |

**Other people on your node** come in by your invitation alone: `user-set` gives them a level, roles and apps, then
`dbabrain mcp invite --user ID --email EMAIL` prints a link. They open it, sign in with **their own** email, and connect the
app. After the sign-in a page names your node and you as its admin, and nothing is connected before they say yes there; a person who
already reaches another node is shown both. An
account that has a node of its own is never moved to another's. When the connection breaks while your node takes an invitation,
the page says that it may have been taken: the same person opens the link again with the same email, and your node says yes again -
to nobody else, and not once the invitation has ended, or you have untied, removed or switched off that user.

**One node per account**: linking another machine ends the link of the one before.

**Linking again keeps the node, and only the node.** A link is made with the account's dbabrain key, so whoever holds
that key can link a machine - but that machine is not thereby your node. After `dbabrain mcp connect --relink` the node
keeps, sealed in its store, the link it had before; `dbabrain mcp register` sends it once, dbabrain.dev compares it with
the link it knows the node by, and only then does the `node_id` - and with it every account that reaches the node - go to
the new link. You do nothing for it. A machine that cannot show it is refused: *this node_id is held by another node token*.

**A node that lost it** - its store restored from a backup older than its last registration, or linked again by a
dbabrain before 2.9, which kept nothing (upgrade first, then link again, and this never comes up) - is put back by you,
knowingly:

| # | Do | What happens |
| :-: | --- | --- |
| 1 | `dbabrain mcp register` with `"replaces_node": true` in the request | refused as `replacement_asked`: the answer names a page of dbabrain.dev and a code. Nothing is changed |
| 2 | Open the page, compare the code, sign in as the node's admin | the page names the node, where the machine asked from, how many accounts reach the node, and what a yes does. It is not the page where a key is approved, and its button is not that one |
| 3 | *Replace my node with that machine* | dbabrain.dev records the yes - who, when, for which machine. It is good for ten minutes and one registration |
| 4 | `dbabrain mcp register` again, the same request | the machine is the node. The one that was is the node no longer |

The machine that was the node asks dbabrain.dev about once an hour while it waits for a link, and says on its chat that
another machine took its place, and when. If you see that page or that message and did not start it, say no, get a new
key (`dbabrain key-request`) and link your node again: somebody holds your key.

### One call, step by step

| Where | What is checked |
| --- | --- |
| **Sign-in** | The app sends the person to dbabrain.dev, which asks each time whether this app may run dbabrain as them, then to the sign-in page (OAuth 2.1 with PKCE). It proves an email by a one-time code sent to that mailbox, and offers no other way in: that is what the proof rests on. A sign-in that says its email is not verified is refused; one that does not say is taken, for Cloudflare does not document whether its sign-in says so. The app gets a key of its own for that person, never the email's password |
| **dbabrain.dev, each request** | The app's key is live and within its term; the account has a node - its own, or the one whose invitation it took. The registry is read for **every** request: the account's one current node, its link and its certificate. The call goes to that node's own connection or nowhere; a registry that cannot be read refuses it |
| **The pass** | dbabrain.dev signs a pass (Ed25519) for this one call: the node, its link, who asks, the app and its key, the hash of the body, the time |
| **The node, each call** | It does not take the routing on trust. The pass is signed by the one dbabrain.dev key this node was linked by, names the address it is linked at, **this** node, its link and its account, is for this body, is fresh (120 seconds and the clock's slack) and was never used before - also not before a restart. The node's own registration holds. Otherwise: *refused by your dbabrain node*, and nothing runs |
| **The user** | The checks of [Running as a user](#running-as-a-user): the email's tie, the app and its key, the level, a grant on every server named, and at `signed` the person's own signature |
| **The run** | The request is recorded first, then run with the login the node stores; the answer is redacted, marked `untrusted` where it carries a server's text, recorded, and sent back on the same connection |

### What lives how long, and what ends it

| What | Lives | Ends by |
| --- | --- | --- |
| dbabrain key (links a node) | 14 days | its term, or a newer key of the same account |
| the node's link | until replaced | `dbabrain mcp connect --relink`, or linking another machine |
| the link before a relink, kept by the node | until its next registration is stored | that registration: it is sent once, and held no longer |
| the admin's yes to put a machine in the node's place | 10 minutes | its one registration |
| registration certificate | 14 days | its term - the admin runs `dbabrain mcp register` again, nothing renews it by itself; or a newer one |
| dbabrain.dev's confirmation of it | 6 hours | the node asks again by itself, well before |
| an app's key for a person | 14 days, or less where the node says so | its term; signing in again through the same app; `untie`, `user-remove`, `client-revoke` |
| the pass of one call | 120 seconds | its one use |
| an invitation | 1 day (`invite_seconds`) | its one use; `invite-revoke` |

An app's key is never refreshed: when it ends the app asks the person to sign in again.

### What is kept, and where

dbabrain.dev keeps what the table says for two purposes: security, and the development of dbabrain
([its privacy page](https://dbabrain.dev/mcp/privacy/)).

| Where | Kept | Not kept |
| --- | --- | --- |
| **Your node** | inventory, logins and passwords (sealed with your passphrase); every call with its request, decision and whole answer | - |
| **dbabrain.dev** | your email; keys, links and invitations as SHA-256; and **every request it receives, before it acts on it**: the time, account, address, country, the app, and the body of the request - for a tool call its arguments, the SQL text or the command included. A field named like a secret (`password`, `token`, ...) is kept as its SHA-256 | **answers**: only their status and size (a refusal's text, up to 1,000 characters). Database passwords: no request carries one |

Do not write a secret inside a statement or a command (`CREATE LOGIN ... PASSWORD = '...'`): it is part of the text, and
no field name says it is one. Type such a statement at the server or on the node, not into a chat.

### What it does not protect from

- **dbabrain.dev sees what passes through it.** The connection is encrypted to dbabrain.dev and from it to your node; it
  is not encrypted from the app to the node. The answers pass through its memory and are not stored.
- **At `security_level` `account`, as shipped, the node believes dbabrain.dev about who is asking.** Whoever controlled that
  service could call as one of the node's users, with that user's rights. At `signed` they could read and not change.
- **What a tool answers goes to the AI app**, and to the model behind it. Connecting your node to it is your decision.
- **A login's rights are the limit, not the tool's name.** A person who may run SQL or a command on a server can do there
  what the stored login can. Store a login with the rights you mean to give.
- **The node's admin sees everything on that node**: every request and every answer of the people invited to it.
- **When dbabrain.dev cannot be reached**, nothing comes through the connector, and once its last confirmation is 6 hours
  old the certificate stops counting ([below](#the-certificate-opens-the-premium-features)): **backups, reports and metric
  alerts stop** until it can be reached again. Metrics are still collected, SQL tasks and SLA checks run, and the reading
  tools still answer on the node itself.
- **If you do not want this at all**, use dbabrain on your own machine only ([the steps](#the-users-steps)): your calls then
  never pass through dbabrain.dev.

### When something is missing

| What the app shows | Why |
| --- | --- |
| it asks to sign in | no key, or the key ended. The refusal lists the tool names, so a directory can read them |
| `how_to_connect` and the 45 tools, each saying no node is linked | the account has no node and took no invitation |
| *not connected now* | the account has a node and `dbabrain mcp connect` is not running there |
| *its connection closed a moment ago* | the call waited for the node to connect again, and it did not in time. *Nothing ran* |
| *the node's answer did not arrive*, on an invitation's page | the node was asked and its connection broke: it may have taken the invitation. Open the link again with the same email. A node of 2.8 or before does not say yes twice: its admin sends a new invitation |
| *closed while it was working on this request* | the call had reached the node when its connection broke: **it may have run**. Read `job_runs` before you ask again for anything that changes something |
| *refused by your dbabrain node: ...* | the node received the call and refused it; the rest of the sentence says why, and *Nothing ran* |

**A connection is known by the node's token and its `node_id` alone.** When another one takes the node's calls and the scheduler did not
move to another node, the chat of `notice_level` is told, with the address dbabrain.dev saw - and it is told when dbabrain.dev takes the node's token no
more, which is what linking another machine with the same account does; `dbabrain mcp connect --relink` gives the node a new
token and ends the old one. That other machine does not get the node's `node_id` by its link: it would need the node's own
store, or [your yes on dbabrain.dev's page](#link-and-register-your-node) - and if it got that, the chat is told too.

dbabrain.dev keeps every request whole, so what one account may send has a most: 600 requests a minute with one key, and 256 MiB
in 24 hours - past that a request longer than 16 KB is refused (429), a shorter one goes on. Your node's own confirmation is never cut off by it.

`dbabrain mcp connect` connects again by itself after a network fault, waiting up to a minute between tries. When
dbabrain.dev refuses the registration it says why once, and waits for a new certificate.

**When the connection goes, a call waits.** For 30 seconds after a node's connection went, dbabrain.dev keeps a new call and
sends it on the next connection of that same node - at most 32 for one node, and 16 of one person, so that nobody takes every
place; the others are refused at once. It keeps none for a node that was not connected just before, or whose link or certificate has ended. A call the node was sent
already is never sent again.

**When the service is told to stop** (Linux: SIGTERM from the daemon; on an estate of two nodes, each time the scheduler's lease
moves) it takes nothing new, answers the calls it holds and then closes. As a service of the schedule its record states
`"timeout": 0`, `"on_standby": false` and `"beside_another_node": true`: the other node's connection opens at once and takes the calls
over ([11](11_control_app.md)).

## The certificate opens the premium features

Reports, **the metric alerts**, backup and restore, the SRE commands, the MCP tools that change something and the AI
assistant run only while the node's **registration certificate** holds. Collecting metrics, SQL tasks, SLA checks, the
scheduler and the console need none.

1. `dbabrain key-request`, `dbabrain mcp connect`, `dbabrain mcp register`: [the steps](#link-and-register-your-node).
2. **Every 14 days the admin runs `dbabrain mcp register` again.** The node says so on Telegram once a day during the last
   `certificate_warn_days`.

It holds while all of this is true, asked at every gated run: dbabrain.dev's signature by the key the node was linked by;
this node and its current link; its term; its admin still an active admin of the node; **dbabrain.dev's signed
confirmation, no older than the contact window** (6 hours, written in the certificate and set by nobody on the node); and
the node's data key. The node asks for that confirmation every quarter of the window. A check that fails keeps nothing: the
last good answer simply grows old, and the features stop, saying why. There is no grace, and a restore somebody asks for
is refused too - so renew before the term, not after.

A hand run without a certificate, or with one that no longer holds, says how to get one and exits 3.

**Where it lives.** The link, the account, dbabrain.dev's address, the certificate and its confirmation - and, from a
relink until the registration after it, the link before - are one row of the
runtime store (`mcp_node_registration`), sealed with the store's passphrase and shared by the nodes on that store. Nodes
that share a store are upgraded together: a release before 2.9 does not read a row that holds the link before. The
address is not in the code: it comes signed in the dbabrain key, then in the record dbabrain.dev answers at the link, and
is verified at every read. A row that does not hold is refused, naming `dbabrain mcp connect --relink`.

### The build and the data key

- **The build.** `register` sends the version, the digest and the file list of the installed package; each later contact
  sends the version and the digest. dbabrain.dev records what is stated, and it is compared with the release on PyPI
  afterwards: `release`, `changed` or `unknown_version`. It is never a reason to refuse.
- **The data key.** With each certificate the node receives a key of its own, encrypted to it (age, X25519). It signs the
  facts a restore acts on - the backup catalog's rows - so a row changed by hand is recognised
  ([08](./08_backup_restore_app.md#the-catalogs-facts-are-signed-with-the-nodes-data-key)). Earlier keys are kept, so
  what they signed still verifies. A certificate without one opens nothing: register again.

What this does not prevent is said in [security](./security.md#a-changed-build-and-the-data-key).

### The AI through dbabrain.dev

The assistant can use an Anthropic key of your own, or dbabrain.dev as its provider. **The second is offered only to the
accounts dbabrain.dev names**; any other is answered *not offered to this account - use an AI key of your own*. It takes the
node's dbabrain key, sets the model and the effort itself, holds each account to a monthly amount and to 20 turns in ten
minutes, and keeps per turn the account, the model, the tokens and the time - the text of a turn only as its SHA-256 and
size. [07](./07_telegram_app.md) has the assistant.

## Commands

| Command | What |
| --- | --- |
| `dbabrain mcp serve [--home DIR]` | the MCP server on stdio |
| `dbabrain mcp serve --http [--bind ADDR] [--port N] [--allowed-host HOST]` | the server over HTTP on `/mcp`, for an app or a proxy of your own. Every request needs `Authorization: Bearer <DBABRAIN_MCP_HTTP_TOKEN>` (32 characters or more, from the environment only); `/healthz` answers `ok` without it; `--allowed-host` is the `Host` a proxy delivers. **Whoever holds the token is this node's admin**: a call over HTTP runs as `local_user_id` |
| `dbabrain mcp connect [--relink] [--wait-for-link]` | links this machine once with its dbabrain key, then keeps the connection. `--relink` links again - run `register` after it, and the node keeps its `node_id` by itself; `--wait-for-link` is the service: it never links by itself and waits, reading only the store, for what is missing |
| `dbabrain mcp tools [--json]` | the tools this node offers: read-only or DESTRUCTIVE, `needs certificate` or `no certificate` |
| `dbabrain mcp docs [--out FILE]` | everything the installed version's tools are, as one JSON |
| `dbabrain mcp call TOOL ARGS` | one tool without an app; `ARGS` is JSON, `@file` or `-`; exit 1 when the tool refuses |
| `register`, `user-*`, `role-*`, `tie`, `untie`, `invite*`, `client-*`, `requests` | [the admin's commands](#the-admins-commands) |
| `signing-key-*`, `signer-*` | [calls signed by their person](#calls-signed-by-their-person) |

A secret stored after the server started is used, and redacted, from the next request on, with no restart. On Linux
`kill -USR1 <pid>` makes `dbabrain mcp connect` write every thread's stack to its stderr and go on.
