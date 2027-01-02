# First run — from `pip install` to a collected metric

There are **two ways to drive this toolkit**, and they differ in who writes the configuration, not
in what runs afterwards. Both end at the same place: a tool root full of JSON, a store, and a
scheduled collection.

| | Who configures it | Status |
| --- | --- | --- |
| **A person, in a browser** | A web console: add an instance the way a database client does — host, port, user, password — and it collects | **Planned.** See [§4](#4-the-browser-path-what-exists-and-what-does-not) — the console ships, the add-an-instance flow does not |
| **An agent, writing JSON** | Every decision is a file. An agent writes the files and runs three commands | **This is the supported path.** [§2](#2-the-agent-path) is written to be followed by a program |

> **The agent path is the supported one.** The browser path is deliberately later: the
> configuration surface has to be right before something generates it, and a console that writes
> files nobody has agreed the shape of is a second source of truth. `webhost` ships from `v0.2.0`
> and serves the reports and a configuration editor; what it does not yet have is the flow that
> takes a host, a port and a password and produces a collecting target.

---

## 1. What both paths need

**A tool root.** One directory holding `config.json`, `data/` and `secrets/`. Stand in it and every
command finds it — the working directory is the second entry in the resolution order, so no
environment variable is needed. Everything the toolkit writes (`logs/`, `runtime/`) appears there
and nowhere else, so deleting the directory leaves nothing behind.

**`dbabrain init` makes one.** Do not build it by hand:

```bash
mkdir my-estate && cd my-estate
python -m venv .venv && . .venv/bin/activate     # Windows: py -m venv .venv; .venv\Scripts\Activate.ps1
pip install "dbabrain[all]"        # or only the extras you need: [mssql], [postgres], [ssh] ...
dbabrain                           # proves this venv's dbabrain runs: no tool root yet, it names init
dbabrain init
```

It writes `config.json`, `AGENTS.md`, `secrets/secret_text.json` and every `data/*.json` the toolkit
reads, and then prints the next steps. It **never overwrites** a file you edit — those are the ones
you edit immediately afterwards, so a second `init` cannot destroy your work (`AGENTS.md`, below, is
the one it replaces).

**Register this node with dbabrain.dev** - free, with your own email. You can do it first or after the databases are in:
collecting metrics, SQL tasks, SLA checks and the web console run without it. **Reports, the metric alerts, backup /
restore, the SRE commands, the MCP tools that change something and the AI assistant do not**: they run on the
registration certificate.

```bash
read -rsp 'Passphrase: ' DBABRAIN_SECRET_KEY; echo; export DBABRAIN_SECRET_KEY   # yours to choose and keep; typed, not shown
# PowerShell: $env:DBABRAIN_SECRET_KEY = [Net.NetworkCredential]::new('', (Read-Host 'Passphrase' -AsSecureString)).Password
dbabrain key-request '{"server": "https://mcp.dbabrain.dev"}'   # dbabrain.dev's address, stated - no default;
                                                   # open the link it prints, sign in with your email, approve
                                                   # Telegram on, with a chat for the `critical` level (below): every
                                                   # registration is said there, and is refused without one
dbabrain mcp connect                               # links the node with that key, then ends
dbabrain mcp register "@admin.json"                  # the node and its admin (the linked email): the certificate
dbabrain ai-key                                    # optional: the assistant, on your own Anthropic key
dbabrain telegram ai-ask "What do I set up next?"
dbabrain db --config config.json timezone --set <Area/City>   # the clock, before anything is scheduled - init writes UTC
```

- **Register again every 14 days**: nothing renews the certificate by itself (Telegram says so a few days before). The node
  must also have reached dbabrain.dev within the last 6 hours.
- **An AI app** (claude.ai, Claude Code, any MCP app) reaches this node at `https://mcp.dbabrain.dev/mcp`, signed in with
  the same email, while `dbabrain mcp connect` runs here: [the MCP server](./16_mcp_app.md#the-remote-connector---httpsmcpdbabraindevmcp).
  On this machine the app can start `dbabrain mcp serve` instead.
- **The assistant** walks you through everything below. `dbabrain ai-key` takes your own Anthropic key (pasted, not shown).
  It only reads and proposes each command for you to run. Set
  `local_user_id` in `data/mcp_tools.json` to the admin you registered: local MCP calls and the assistant's reads run as
  that user, and `null`, as shipped, refuses them. (The assistant through dbabrain.dev, with no key of yours, is offered
  only to the accounts dbabrain.dev names.)

`key-request` stores the key (14 days; `dbabrain key-renew` for the next) in `data/encrypted_secret_text.json`;
`dbabrain key-status` says how long it has left. **What dbabrain.dev keeps**: your email, the key and the registration by
their SHA-256 - and, if an AI app uses the connector, each request that app sends, the SQL included; never an answer
([security](./security.md)). **One key and one linked node per email**: asking again on a second install replaces the first
one's key, and linking it ends the first one's link. `init` prints the same
lines first.

One of them is **`AGENTS.md`, written into the tool root rather than into any repository**: an
agent that has just run `init` is standing in that directory, and a guide in a repository it never
cloned is a guide it will not read.

**From 0.22.0 it is the whole operating guide for an AI agent** (Codex, Claude, ...), 300-400 lines:
the rules, the key and the clock, adding a database through `instance-add`, the files and their
registrars, `describe-object` / `check-objects` / `check-references`, schedules, the daemon, what to
ask the tool, and which commands change a database or a host and need a person first. Its source is
`dbabrain/common/agents_guide.md` in the package, and every `dbabrain <app> <command>` it names is checked
against that app's `--help` by the suite.

It is the one file `init` **always replaces**, so the guide in a root is the installed version's -
0.22.0 and 0.23.0 renamed too much for an old one to be left in place. Its first line is a stamp with
the build and a hash of the text; a guide somebody edited (or one from before the stamp) is copied to
`runtime/agents_guide/AGENTS.<UTC stamp>.md` first, and `init` prints where. Keep your own notes in
another file. Before a root exists, `dbabrain guide` prints it and
`dbabrain guide '{"write": true}'` puts it in the current directory. The one limit is pip's: a wheel
cannot write into the directory it was installed from, so the file appears on the first `init` or
`guide '{"write": true}'`, never on `pip install` itself. (`init`, `guide`, `encrypt-secret`,
`export-data` and `import-data` take one JSON object since 0.24.0 - an option is a key.)

**One driver is not pip-installable.** SQL Server needs Microsoft's ODBC driver, a system package —
`pyodbc` is a binding, not a driver. PostgreSQL needs nothing: `pg8000` is pure Python, which is why
it is the easiest engine to start with. See [`installation.md`](./installation.md).

**A worked example beats a blank directory.** `examples/sqlserver-quickstart/` and
`examples/postgres-quickstart/` are complete tool roots that run against a throwaway container.
Copy one and edit it rather than starting from nothing — every file below exists there, filled in.

---

## 2. The agent path

Written as a contract: each step says what to write, what to run, and how to know it worked. An
agent should check the verification of each step before starting the next one, because every
failure below is silent in a different way.

### 2.1 What `init` wrote, and which files a command writes

| File | Decides | You edit it |
| --- | --- | :---: |
| `AGENTS.md` | how to drive this tool root — written for whatever comes next | — |
| `config.json` | where logs, runtime and the other config files live, and **`timezone`** | **the timezone** |
| `data/store_config.json` | which database holds the results. **SQLite, always, on a first run** — the file is created for you. (On PostgreSQL later, the database and schema must already exist; only the tables are created.) | — |
| `data/db_instances.json` | **the estate**: one record per monitored instance | by `instance-add` (2.2) |
| `data/users.json` | credentials by name — never a password, only a `password_ref` | by `instance-add` / `remote-credential-add` |
| `data/encrypted_secret_text.json` | the encrypted store: passwords, the bot token, the dbabrain key | by `instance-add`, `secret-set`, `key-request` (2.3) |
| `secrets/secret_text.json` | a plaintext file for loading many secrets at once; holds none after `init` | **no** - see 2.3 |
| `data/metric_definitions.json` | which metrics exist and how each grades — **the whole catalogue** | only to add metrics |
| `data/reports_config.json` | which reports exist and how often — daily, hourly warning, hourly critical | only to retime them |
| `data/telegram_support_commands.json` | the bot commands the toolkit answers in a chat | — |
| `data/app_commands.json` | **what the daemon runs and how often** | to enable or retime |
| `data/telegram_config.json`, `data/telegram_groups.json` | delivery — only if you want alerts | by `telegram group-add` (2.5) |

**Set `timezone` before the first scheduled run.** `init` writes `"timezone": "UTC"`, because it
runs wherever you happen to be standing and the daemon runs wherever it is deployed — a default
read off the installing machine is how a tool ends up with three different clocks. It decides two
things: what every displayed time says (`2026-09-07 07:32:56 +07` — the offset is always
printed), and what a `time_window`'s `from_hour`/`to_hour` mean. Give it an IANA name
(`Asia/Ho_Chi_Minh`, `America/New_York` — these follow daylight saving) or a fixed offset
(`+07:00`). Changing it later moves every schedule that names an hour, so it is cheaper now.
Stored timestamps are UTC and stay UTC either way.

```bash
dbabrain db --config config.json timezone --set Asia/Ho_Chi_Minh   # your Area/City, or +07:00
dbabrain db timezone --format txt              # what this node resolved (db.cli's since 0.24.0)
```

**SQLite on a first run is a decision, not a convenience.** Expecting PostgreSQL would mean the
first thing a new user meets is installing a database to hold the results of monitoring a database.
The `postgresql` block is written out in full and inert, so moving later is an edit rather than a
discovery of which fields exist.

**A scaffold is not an example.** `init` writes the *least* that is already valid; the
`data/*.example.json` files in the repository are documentation — every field, with notes. Read the
example when you want to know what a field is for; edit the scaffold when you want to run.

**Four of those files are product data and arrive complete**, because they describe what the
toolkit can do rather than what you monitor: the whole metric catalogue (`metrics list` counts it), the report
definitions, the bot commands, and the schedule. You never write them from scratch. Before
2026-08-23 three of the four were missing after `init`, and the daemon failed on every cycle
against a file nobody had been told to create.

### 2.2 Name the instance - one command

`instance-add` writes the inventory record, its login and the encrypted password in one call; the
password never reaches the disk in the clear. Write the request to a file and run it - the password is not in it, it is asked for:

```json
{
  "server_id": "ACME-192-0-2-115-MSSQL-1433",
  "db_type": "sqlserver",
  "ip": "192.0.2.115",
  "port": 1433,
  "site": "HQ",
  "environment": "prod",
  "instance_name": "MSSQLSERVER",
  "major_version": 16,
  "service_name": "SALESDB-PROD",
  "os": "Windows Server 2022",
  "platform": "windows",
  "server_name": "salesdb01",
  "owner": "DBA",
  "username": "monitor_user"
}
```

```bash
dbabrain common instance-add "@instance.json"    # asks for the password on the terminal, not shown
dbabrain common instance-add --help              # every field, per engine
```

On PostgreSQL and MySQL `database_name` is required too - the database to connect to (`postgres` /
`information_schema` to monitor the instance itself); without it the record is refused. A second
login beside the default, a host with no database (`db_type: "host"`), a password already in the
store (`password_ref`): `--help` says how. **Do not hand-edit `db_instances.json` / `users.json`
and run `encrypt-secret`** - 2.3 says why.

Four fields are easy to get wrong, and each fails in a way that does not name itself:

- **`server_id` is the only key.** One machine, one id, never duplicated — everything else joins on
  it. Two records with one id is a silent merge.
- **`service_name` is a label, not a database.** On SQL Server the collector always connects to
  `master` and the metric SQL issues its own `USE`. Passing the label as the connection database
  fails *every* SQL Server target at once with `Cannot open database`.
- **`environment` changes severity.** A metric can be graded differently in `prod` and `lab`; a lab machine
  labelled `prod` pages somebody.
- **`disabled_collector_types`** switches off whole families. `cmd` and `docker` need a shell on
  the machine (`cmd_access`, below); a target without one **skips** those metrics with a line
  saying so, so leaving them enabled costs nothing but tells you nothing either.

`instance-add` writes the credential into `data/users.json` - a `credential_name` (derived from
`server_id` and `db_type` when you give none) and a `password_ref`, never the password - and points
the record's `default_credential_name` at it. Renaming either by hand silently breaks the join.

**Grant the login as little as possible.** [`security.md`](./security.md) has the measured
least-privilege set per engine — two server permissions on SQL Server, `pg_monitor` on PostgreSQL,
and the two that are not guessable on Oracle and MySQL.


### 2.3 The secret store, and one secret at a time

The store is `data/encrypted_secret_text.json`, opened with the passphrase you chose. Every command
that touches it reads the passphrase from **`DBABRAIN_SECRET_KEY`** - set it in the shell, never on a
command line (argv is readable by every process on the machine):

```bash
read -rsp 'Passphrase: ' DBABRAIN_SECRET_KEY; echo; export DBABRAIN_SECRET_KEY
# PowerShell: $env:DBABRAIN_SECRET_KEY = [Net.NetworkCredential]::new('', (Read-Host 'Passphrase' -AsSecureString)).Password
export PYTHONIOENCODING=utf-8                      # a Windows console is cp1252
```

`instance-add` (2.2) and `key-request` (§1) already wrote theirs. Any other secret - an OS login, the
bot token - goes in **one at a time with `secret-set`**, which asks for its value on the terminal and shows nothing
(a script sends `{"ref": ..., "value": ...}` on stdin to `secret-set -`):

```bash
dbabrain common secret-set TELEGRAM_BOT_TOKEN
```

**`encrypt-secret` is for one thing: loading many secrets at once from `secrets/secret_text.json`
into an empty store.** It *replaces* the store with that file, so once `key-request`, `instance-add`
or `secret-set` has put a secret in the store it refuses and names what would be lost - the file
does not hold them. Keep to `secret-set`.

**Verify before moving on:**

```bash
dbabrain check-credentials            # every target has a login; connects to nothing
dbabrain common check-secret '{}'     # each login really signs in
```

### 2.4 Create the store and collect

```bash
dbabrain metrics collect --dry-run
dbabrain metrics collect
dbabrain metrics summary-latest
```

Both read the passphrase from `DBABRAIN_SECRET_KEY` (2.3).

`--dry-run` resolves targets, credentials and metric variants and connects to nothing. Run it first:
it is where a wrong `server_id`, a missing credential or an unmatched metric variant shows up with
the name of the thing that is wrong. **`0 targets` is the answer to an empty inventory, not an
error** — it means 2.2 has not been done yet.

A successful run prints one line per metric and a summary:

```text
METRIC run_id=1 target=ACME-.../sqlserver/SALESDB-PROD metric=INSTANCE_STATUS status=OK rows=1 inserted=1
...
ok_count: 6
warning_count: 1
error_count: 0
```

**`error_count: 0` is the check that matters.** A metric that could not run records an error and the
scan continues — one bad target never aborts the estate — so a non-zero count is the only thing that
says a target is misconfigured rather than healthy.

### 2.5 Deliver it

Put the bot token in the store with `secret-set` (2.3, ref `TELEGRAM_BOT_TOKEN`), message the bot
once from the group (a bot cannot open a conversation), read the chat id with `dbabrain telegram
get-updates`, and register the group at the level its messages are for:

```bash
dbabrain telegram group-add --group-id <chat id> --level error    # warning, critical, sql, control ...
```

`group-add` checks the id with Telegram before writing `data/telegram_groups.json`; a hand-edited
record is checked by nothing.

**The direct way — build the alert from what was collected, and send it:**

```bash
dbabrain metrics  alert-summary --include-warning     # the text, from what was just collected
dbabrain telegram send-message --chat-id <id> --text "<that text>"
```

`alert-summary` reads the stored results rather than re-querying anything, so it says what the last
collection found and costs the monitored instance nothing.

**Or the scheduled way**, which is what you want once this runs unattended — it dedupes, splits
messages over Telegram's 4096-character limit, and routes by severity level. It is the reports app,
so it needs the node's registration certificate from §1:

```bash
dbabrain reports  --config config.json queue-metrics-reports
dbabrain telegram --config config.json send-queue
```

> One thing to know before the first run: **a queue run consumes the metric rows it read whether or
> not it queued anything**, so an attempt made before `data/telegram_groups.json` has a chat marks
> them reported and the next run says "already reported". Collect again and re-queue.

The worked version, against a throwaway container, is
[`examples/sqlserver-quickstart/README.md`](../examples/sqlserver-quickstart/README.md) step 6.

### 2.6 Put it on a schedule

`data/app_commands.json` is what the daemon runs and how often, and `init` already wrote it. Run
the commands above by hand first — the daemon runs *those same commands*, so anything broken is
easier to read in the foreground — then start it:

```bash
dbabrain daemon --config config.json --delay-seconds 10       # DBABRAIN_SECRET_KEY set, as in 2.3
```

Each entry is one app on its own interval, inside its own allowed hours. Trim the list to what you
actually run: the default includes SQL tasks, SLA, backup/restore, the assistant and the web
console. An app you have not configured finishes `done` saying what is missing, and on a node not
registered (no certificate) the reports and backup/restore entries are skipped, said once - quiet, but a line
in every cycle's log for something you never meant to run.

**Two things to know when it appears to do nothing.**

`node_role` decides which machine runs a command. The scaffold ships `"all"`, which runs anywhere.
A two-node estate sets `"master"` or `"worker"` per command and declares each node's role with the
`DBABRAIN_NODE_ROLE` environment variable — deliberately not in `config.json`, so a config copied
between nodes cannot mislabel one. If nothing runs, the daemon says which of the three reasons it
is (nothing defined, nothing active, or everything filtered out by role) and names the fix.

**The role:** with `DBABRAIN_NODE_ROLE` unset a node is the `master` - a single machine needs
nothing. A worker declares `DBABRAIN_NODE_ROLE=worker` (its compose file does). A word that is not
`master` or `worker` is refused.

The daemon runs its children with **its own interpreter**, not whatever `python` means on the
machine. Installing into a virtualenv and scheduling `python -m dbabrain...` used to hand every child
a Python without the toolkit in it — every command failing with `ModuleNotFoundError`, once a
minute, in output nobody reads.

### 2.7 What an agent should assert at each step

| After | Assert |
| --- | --- |
| 2.1 | `dbabrain init` reported the files it wrote, and `AGENTS.md` is one of them |
| 2.2 | `instance-add` answered `success: true`; `dbabrain metrics collect --dry-run` resolves **1 target**, not 0 |
| 2.3 | `dbabrain check-credentials` reports no problem, and `check-secret` says `authenticated` for each login |
| 2.4 | `error_count: 0`, and `result_count` equals the metrics you expect |
| 2.5 | `alert-summary` prints the target you configured; the send returns a `message_id` |
| 2.6 | the daemon logs a run for each app command, and `err=0` |

Each of these fails silently if skipped: a target that cannot be resolved is reported as a target
with no results, a secret that cannot be decrypted looks like an empty store, and a queue that
delivered nothing looks the same as a quiet estate.

That is one database, monitored and delivering. **2.8 adds the other kind of target** — the host
itself, which needs no database credential at all.
### 2.8 The OS metrics: monitoring a host with no database on it

`dbabrain init` writes the whole catalogue, and **some of its metrics read the operating system
rather than a database**: CPU, memory, disk, uptime, load, service state, the top processes by
memory. They are worth doing early for a reason that is easy to miss: **they need no database
credential and no database at all.** A host you cannot log into yet still answers them, and "the
disk is full" explains most of the database alarms you would otherwise go on to debug.

They need two things. **The SSH or WinRM extra**, which is not installed by default:

```bash
pip install 'dbabrain[ssh]'        # or [winrm] for Windows targets
```

Without it every OS metric warns `paramiko is required for SSH`, naming this command.

And **a way onto the machine**: an OS login and the `cmd_access` block that uses it, written
together by one command (the password goes straight into the encrypted store):

```bash
dbabrain common remote-credential-add - <<'JSON'
{"server_id": "ACME-192-0-2-115-MSSQL-1433", "username": "dbaops", "password": "<the password>",
 "auth_type": "password", "method": "ssh", "platform": "linux"}
JSON
dbabrain common remote-credential-add --help     # winrm, wmi, key files, ports
```

It writes this block on the instance, and the login under `remote_credentials` in `data/users.json`:

```json
{
  "server_id": "ACME-192-0-2-115-MSSQL-1433",
  "platform": "linux",
  "cmd_access": {
    "enabled": true,
    "method": "ssh",
    "host": "192.0.2.115",
    "port": 22,
    "shell": "bash",
    "credential_name": "remote_2_115_dbaops",
    "auth_type": "password"
  }
}
```

**`platform` sits on the target, not inside `cmd_access`** — it is a fact about the machine, and
it is what picks the Linux or Windows variant of each OS metric. Leave it out and every `cmd`
metric fails with `Target platform is required`.

**`auth_type` is the field that catches people, and it defaults to `key`.** A password login without
`"auth_type": "password"` is encrypted, stored and never read: paramiko is sent no credential and
answers `No authentication methods available`, which sounds like the server refusing you. The
command requires it with a password for that reason; `"key"` takes a `key_file` instead (a bare
name resolves inside `data/ssh_keys/`).

Then collect, and check that the OS rows arrived:

```bash
dbabrain metrics collect
dbabrain metrics summary-latest
```

**Windows targets take the same command** with `"method": "winrm"` and `"platform": "windows"`
(the shell is `powershell`); the catalogue carries a PowerShell variant of every OS metric and picks
it from `platform`, so nothing else changes.

If a target has no `cmd_access`, nothing breaks — collection skips those metrics and says why:

```
METRIC_SKIP target=... metric=OS_CPU_USAGE reason=unsupported: no cmd_access is configured
on this target (an OS metric needs a way onto the host)
```

---

## 3. Configuration is data, and that is what makes the agent path work

There is no configuration in code. Thresholds, targets, routes, schedules and severity maps are all
files, and the same file is read by a human editor, by the console, and by whatever writes JSON. An
agent driving this toolkit is not using a side door — it is using the only door there is.

Two consequences worth stating for anything generating these files:

- **Every `dbabrain.common.cli` command takes one JSON object** — inline, `@file`, or on stdin — in
  the same shape as the `data/*.json` files. So a value read out of configuration can be passed
  straight into a command without translation.
- **A file the loader does not know is invisible, however present it is on disk.** Adding a record
  to a collection is enough; adding a *new file* means adding it to the catalog too.

---

## 4. The browser path: what exists and what does not

The web console is real and is not the thing described at the top of this page.

**Today** `dbabrain/webhost/` serves the generated reports and a console with login, a dashboard of
the apps, configuration editing and a "Run now" button. It edits files that already exist.

**What is missing** is the flow this project intends: *add an instance the way a database client
does* — host, port, user, password, test the connection, save — with the console writing
`db_instances.json`, `users.json` and the encrypted secret entry itself, so that a person who has
never read this page can get a first collection.

**`webhost` ships from `v0.2.0`.** What is missing is not the app — it serves the reports and a
console that edits configuration today — but the add-an-instance flow above, which is what turns
the console into something a person can start from.

Until then a person configures the same way an agent does — `init`, then one registrar command per
thing (`instance-add`, `remote-credential-add`, `secret-set`, `group-add`) — which is why
[§2](#2-the-agent-path) is written to be readable by both.

---

## 5. Where to go next

| Question | Where |
| --- | --- |
| A worked run against a throwaway container | [`examples/sqlserver-quickstart/`](../examples/sqlserver-quickstart/README.md) |
| What every configuration file decides | [`configuration.md`](./configuration.md) |
| The least-privilege login per engine | [`security.md`](./security.md) |
| The metric catalogue | [`04_metrics_engine.md`](./04_metrics_engine.md) |
| How a request crosses the layers | [`architecture.md`](./architecture.md) |
