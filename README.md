<!-- mcp-name: dev.dbabrain/dbabrain -->
# DBA Brain

**[dbabrain.dev](https://dbabrain.dev/)** · [PyPI](https://pypi.org/project/dbabrain/) ·
[Downloads](https://pypistats.org/packages/dbabrain) · `pip install dbabrain` ·
MCP: [mcpservers.org](https://mcpservers.org/servers/tanthanhkaka01/dba-brain) ·
[Glama](https://glama.ai/mcp/servers/tanthanhkaka01/dba-brain) ·
[Glama connector](https://glama.ai/mcp/connectors/dev.dbabrain/dbabrain)

[![Listed on mcpservers.org](https://mcpservers.org/badge.svg)](https://mcpservers.org/servers/tanthanhkaka01/dba-brain)
[![tanthanhkaka01/dba-brain MCP server](https://glama.ai/mcp/servers/tanthanhkaka01/dba-brain/badges/score.svg)](https://glama.ai/mcp/servers/tanthanhkaka01/dba-brain)
[![DBA Brain MCP connector on Glama](https://glama.ai/mcp/connectors/dev.dbabrain/dbabrain/badges/score.svg)](https://glama.ai/mcp/connectors/dev.dbabrain/dbabrain)

**Open-source multi-engine DBA ops & MCP control plane** - one multi-purpose tool for DBAs, SREs and
DevOps engineers who run several database engines. It is the on-call DBA for SQL Server, Oracle,
PostgreSQL and MySQL from one place: it watches their health and grades it against policies you write,
runs each engine's own backup tools and *proves every backup by restoring it*, keeping the evidence
signed. It also runs your scheduled SQL, reports, SLA checks against real measurement history, host
commands, schema copies and lab databases, and alerts you in Telegram - on a schedule, without an
agent on any monitored machine. An AI works through the same commands over MCP.

**It sends nothing you did not switch on.** No telemetry, no usage reporting, no update check. It
connects to the databases and hosts you list; once the node is linked and registered, to dbabrain.dev every hour or two to
confirm that registration (its node_id, its version and the digest of its package - nothing about your databases); and only
if you turn each on, to a chat service, to an AI app through the MCP connector, and to the assistant's model. Nothing else.
**What dbabrain.dev keeps**, in its own database: your email, your node's node_id and registration, each
key's and token's fingerprint (SHA-256) and term - never a key itself - and **every request that passes through it**:
who, when, which node, which tool, the outcome, and the body of each MCP request a client sends to your node (the
SQL or command it asks your node to run; fields that carry a secret are kept as their SHA-256). An AI turn is kept as
its tokens, its cost and the SHA-256 and size of what was asked - never the question or the answer. What your node
answers - the rows, the command output - is never kept.

**Better with an AI, complete without one.** dbabrain is the harness an AI model works through. **Its MCP address is open to
everybody: `https://mcp.dbabrain.dev/mcp`.** Register your own node with your own email, and claude.ai or another AI app
signed in with that email works with your databases through [45 tools](./docs/16_mcp_app.md#the-45-tools) - and reaches your
node only. Its own assistant, on your Anthropic key, supports the DBA's and the DevOps engineer's
daily work on databases and servers - it reads what is happening (alerts, backups, jobs, metrics, what
an instance is doing now), explains it, and says the exact command for the next step, in
Telegram or in a terminal; it also guides a new install. It only reads, through the same commands a
person runs, each call with the rights of the person who asks. Switch the assistant off (`"enabled": false` in
`data/ai_assist.json` - it ships on, and answers nothing until the node is registered) and every collection, backup,
report and alert runs exactly the same.

**How a model reaches your estate - no public IP, no inbound port, no server of yours on the
internet.** In every way below the connection is opened FROM your machine, outward; nothing on the
internet connects in, and the commands run on your machine with your credentials:

| Way | What runs where | What the network needs |
| --- | --- | --- |
| **The assistant** (`dbabrain telegram ai-ask`, or Telegram) | Your node sends the question to the model's API on your own Anthropic key (`dbabrain ai-key`; for the accounts dbabrain.dev names, through dbabrain.dev instead); the model answers with the dbabrain tools it wants run; your node runs them (read-only) and sends the results in the next request, until the model answers | Outbound HTTPS to `api.anthropic.com:443` (or `mcp.dbabrain.dev:443`; through `http_proxy` in `data/ai_assist.json` when you need one). Telegram is polled outbound (`getUpdates` to `api.telegram.org:443`) - no webhook |
| **An AI app on the same machine** (Claude Desktop, Claude Code, any MCP client) | The app starts `dbabrain mcp serve` as a child process and talks to it over stdin/stdout | Nothing from dbabrain; the app talks to its own model |
| **claude.ai on the web or a phone**, or any MCP app on another machine | The app connects to `https://mcp.dbabrain.dev/mcp`, open to everybody. Your registered node keeps one WebSocket open to it (`dbabrain mcp connect`), and the requests of whoever signed in with your email - or was invited by you - come down it. Your node checks each one again by itself | Outbound HTTPS/WebSocket to `mcp.dbabrain.dev:443`. The public endpoint is dbabrain.dev's, not yours |

Only `dbabrain mcp serve --http` - serving MCP yourself - needs an address others can reach, and it
is behind a bearer token. What leaves in each case, and what is redacted first:
[`docs/security.md`](./docs/security.md), [`docs/07_telegram_app.md`](./docs/07_telegram_app.md).

**The 45 MCP tools** cover servers and databases, files and hosts, SQL, sessions and emergency actions, backup and restore,
moving and encrypting files, the inventory and its logins, and the node itself. 14 only read; 31 change something, and the
AI app asks you before each of those. [One table](./docs/16_mcp_app.md#the-45-tools) says what each does, what it needs and
who may call it; [dbabrain.dev](https://dbabrain.dev/en/mcp/docs/) has every input and answer.
[How a call is secured](./docs/16_mcp_app.md#one-call-step-by-step), and
[what that does not protect from](./docs/16_mcp_app.md#what-it-does-not-protect-from).

| What it does | |
| --- | --- |
| **Health metrics** | Over a hundred metrics across four engines: availability, capacity, performance, recoverability, security, maintenance. Collected and normalised into one shape. |
| **Graded, not dumped** | Every measurement is graded against a policy you wrote. You read a verdict (OK, WARNING, CRITICAL) and pull the evidence only for what came back bad. |
| **Backups proven by restore** | Proven Backup: runs backups, copies them off the database host and seals them, re-reads what it keeps, restores them onto a disposable target, verifies the result and records what was proven and when. The restore is the proof. |
| **Scheduled SQL** | Your own SQL, on a schedule or on request, against approved targets, delivered as text or a spreadsheet. The SQL is a reviewable file, never a string in configuration. |
| **Reports** | Fleet inventory, per-server metrics, index usage and SLA pages, with a freshness gate so a stale number is never reported as a current one. |
| **SLA / SLO** | Indicators computed from stored measurement history, objectives evaluated with an error budget, and how much of it is left. |
| **Alerts and chat commands** | Telegram delivery, one message at a time. Commands people send back are gated by the person's clearance *and* the chat's. |
| **Configuration as code** | Every decision is a JSON file you keep in version control. A threshold change is a diff and a review, not an edit to somebody's script. |
| **Secrets kept encrypted** | PBKDF2-HMAC-SHA256 and Fernet. The passphrase is supplied at run time and never written to disk, a log or the store. A password travels on stdin, never as a command-line word. |
| **AI assistant (optional)** | Day-to-day support for the DBA and the DevOps engineer, on the databases and servers dbabrain watches. Ask in Telegram or at the terminal - *why is this alert firing*, *did last night's backups run*, *which jobs failed*, *what is slow on this server*, *which query regressed* - and it finds the answer itself: the metrics, runs, backups and restores in dbabrain's store, the configuration and the logs, and what an instance is doing now - it runs no SQL of its own on a server. It analyses queries - the heaviest by CPU, reads and duration, ad-hoc and single-use plans, plan regressions and plan changes (Query Store) - and indexes (usage, unused, fragmented, invalid). It explains what it found and what to do, and gives the exact command for the next step (a CLI line or a `/spbot_` command) - running a backup or a restore by hand included. It also walks a new install through its setup. It only reads and proposes; a person runs anything that changes something. It answers on a registered node, on your own Anthropic key (`dbabrain ai-key`), and reads with the rights of the person who asks; every question, tool call, token and cost is kept, under limits you set. |

**Two ways to read what it is, and both are accurate:**

| | |
| --- | --- |
| **A database tool for SRE / DevOps** | Nothing is installed on a monitored machine — it reaches instances and hosts the way an operator does, over a connection and a credential you already have. Every decision is a JSON file you keep in version control, so a threshold change is a diff and a review rather than an edit to somebody's script. It schedules itself, or your scheduler drives it. |
| **A harness for an AI model** | Every capability is one command that takes **one JSON object and answers with one**, with the same seven keys always present. There is no separate agent API: the command a person runs is byte-for-byte the command an agent runs - its own assistant, an MCP client, or a coding agent in a shell. The model reads graded verdicts instead of raw rows, and every action it proposes is one a person can audit. |

The second is not a later ambition. It is why the shape is what it is — and it is the **supported
path today**, because the console that would let a person add an instance in a browser is not
finished yet (see [Two ways to drive it](#two-ways-to-drive-it)).

**One code path is the point, not a convenience.** An agent cannot reach a capability a human
cannot audit, because there is only one of each. Every run is a row in `job_runs` and a line in a
log with the same shape whoever started it, so "what did the agent do last night" is the same
query as "what did the daemon do last night".

---

## Status

**In production.** The main functions are stable and run in production - on an estate of many SQL Server instances, with a few Oracle and PostgreSQL instances under modest workloads. MySQL and heavier workloads are supported, with less production mileage so far. Reports of how it behaves on other
estates are welcome (GitHub issues).

## The goal

**To be a tool a DBA, a DevOps engineer or an SRE can rely on — one that works alongside an AI
agent and saves a large amount of its tokens, and works just as well with no agent at all.**

Three commitments, and they are meant to be held to:

| | |
| --- | --- |
| **Reliable** | Every operation is typed, logged and repeatable. A scheduled run that failed can be replayed by hand from the same JSON request. Backups are not reported as successful — they are **restored, and the restore is the proof**. |
| **Cheap for an agent to use** | An agent working a database from a shell pays, in context, for every raw result set it reads — on every check, most of them healthy. Here it sends a small request and reads a **graded verdict**, then pulls the evidence only for what came back bad. |
| **Not dependent on one** | No model is required. The assistant makes setup and day-to-day questions easier; without it, no model is contacted, and the daemon, the schedules, the reports and the alerts all still run. The model is a caller, never a component the estate depends on. |

The shape of that, because it is the whole argument in one picture:

```text
  WITHOUT a tool                              WITH DBA Brain
  agent -> raw SQL -> agent                   agent -> DBA Brain -> database

  "check this database"                       "check this database"
    -> SELECT ... dm_os_wait_stats              -> one JSON request
    <- every row, into the context
    -> SELECT ... sys.databases                 <- one graded envelope:
    <- every row, into the context                    41 checks, 40 OK,
    -> SELECT ... backupset                           1 WARNING: appdb  
    <- every row, into the context                    log backup 31h old
    -> ... once per check, per run
    <- all of it, healthy or not               -> fetch the evidence for
                                                  the ONE that came back bad
  The model reads the evidence and
  derives the verdict, every time.            The verdict was derived in
  It pays for the 95% that was fine.          reviewed SQL, once, by a person.
```

The saving is not compression — it is **not sending what nobody needed to read**. Grading a metric
is a fixed decision that belongs in SQL somebody reviewed, not a judgement re-made by a model on
every cycle from raw rows. The agent's context is then spent on the thing that is actually hard:
what to do about the one check that failed.

**And the target that is not met yet:** a person who has never seen this project should go from
`pip install dbabrain` to a collecting install by pointing an AI agent at these docs — no estate
bundle from another machine, and no assumption that they already know what a database ought to be
checked for. Today that path expects more DBA knowledge than it should. Closing that gap is the
current priority; see [`docs/first_run.md`](./docs/first_run.md) for where it stands.

---

## What it is not

- **It is not an AI that runs your estate on its own — it is the harness a model works through.**
  The scheduler, the grading, the backups and the alerts are code and reviewed SQL; no model decides
  any of them, and none is needed for them. The optional assistant answers on a
  registered node, on your own Anthropic key, reads through read-only tools, and proposes commands for a person to run. Every
  capability takes one JSON object and answers with one, and that shape is what lets a human, a
  shell script, a chat command and a model drive the same operation without a translation layer. The
  distinction is worth keeping: an operation that does not reason is one you can audit, and the
  judgement about whether to restore production stays with whoever is accountable for it.
- **It does not replace incident analysis, change approval, or runbooks.** It supports them. A
  restore drill proves a backup is restorable; deciding to restore production is still yours.
- **It is not a dashboard product.** It has a web console for reading reports and editing
  configuration, but the primary interface is a CLI and its primary output is a record in a
  database you own.
- **It installs nothing on your databases.** No agent, no extension, no stored procedure. It logs
  in with a read-only account and asks questions.

## Who it is for

A DBA or small team responsible for a handful to a few dozen instances across more than one
engine, tired of it living in twelve cron jobs and a folder of scripts. If you have one PostgreSQL
cluster and a hosted monitoring product you are happy with, this is more machinery than you need.

Two more, deliberately:

**The person who gets paged about a database without being a DBA** — the DevOps or SRE owner of a
service, in a company that has no DBA at all. They need the same operations and should not have to
design a monitoring strategy to get them, so **the shipped catalogue is meant to be that
expertise**: adopting this should be configuring an estate, not deciding what a healthy database
looks like. That is the intent — `docs/first_run.md` is honest about how far it holds today.

**Whoever is building an agent that has to touch a database** and does not want to hand it a shell.
The alternative to a typed operation is an agent composing SQL and `psql` invocations from prose,
where the blast radius is whatever it happened to write. Here what it can do is the set of commands
that exist: each one reviewed when it was written, each one logged the way a human's run is.

---

## How it works

### One run, end to end

Whoever starts it — the daemon, a person, a chat command or an AI agent — a run takes the same
path. The app hands one JSON request to `transport`, which starts the shared operations CLI; that
CLI reaches the database or host and answers with one JSON envelope. Results land in the runtime
store, and reports and alerts are built from there.

<!-- Every picture in this file is named by its full URL, on purpose: PyPI shows this page too, and
     a relative image path renders there as a broken picture.
     `tests/tree/test_the_readme_shows_pictures_that_ship.py` holds each URL to a file under docs/img. -->
![One run, end to end: a caller starts an app, the app asks transport, transport starts common.cli, common.cli reaches your estate; results land in the runtime store, and reports are built from it](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/one-run-end-to-end.svg)

Every command answers in the same envelope, whether the work succeeded or not:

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

### From a measurement to an alert

| 1. Collect | 2. Normalise | 3. Grade | 4. Store | 5. Report / alert / SLA |
| --- | --- | --- | --- | --- |
| over a hundred metrics, four engines | one shape for every engine | against your policy in `data/*.json` | the runtime store | by severity and error budget |

### Proven Backup: a backup counts once it is restored

dbabrain's backup and restore model is **Proven Backup**: five stages, each proven by bytes and SHA-256,
the last by the engine itself.

| 1. Backup | 2. Offload | 3. Seal | 4. Scrub | 5. Restore drill |
| --- | --- | --- | --- | --- |
| full / diff / log, each file catalogued with its bytes and SHA-256 | copied off the database host to a repository, hashed there; the source released only after | encrypted with `age` for a public key the repository cannot decrypt with, decrypted back to prove it | older files re-hashed, ransomware markers looked for; a hit locks every delete | restored onto a disposable target, latest or a point in time, the databases opened and checked by the engine, the result recorded |

What it meets and what it does not - CIS Controls v8 Control 11 and the 3-2-1-1-0 rule - is in
[docs/08](./docs/08_backup_restore_app.md#the-model-proven-backup): the copies are off-host and sealed,
not yet isolated or immutable.

Each engine, step by step on dbabrain.dev:
[SQL Server](https://dbabrain.dev/en/sql-server-backup-verification/) ·
[PostgreSQL](https://dbabrain.dev/en/postgresql-backup-verification/) ·
[Oracle RMAN](https://dbabrain.dev/en/oracle-rman-backup-validation/).

---

## Capabilities

Ordered to match the reference docs; the **ORD** number links to each one.

**Sixteen components of two kinds.** An **app** (11: `jobs` - run as `dbabrain daemon` -, `metrics`, `sql_tasks`, `reports`, `telegram`, `backup_restore`, `sla`, `sre`, `control`, `webhost`, `mcp`) does one job, has its own `cli.py`, and never imports another app. A **shared layer** (5: `db`, `logging_ops`, `common`, `lib`, `transport`) is what every app stands on, and never imports an app. The root package `dbabrain` is neither: it is the `dbabrain` entry point and only dispatches. The same table, and who may import or run whom, is in [`docs/rules.md`](./docs/rules.md#the-components).

| ORD | Component | Kind | Package / config | Responsibility |
| :---: | --- | --- | --- | --- |
| [01](./docs/01_runtime_store.md) | Runtime store | shared layer | `dbabrain/db`, `data/store_config.json` | The database the toolkit keeps its **own** data in — job runs, measurements, report state, the delivery queue, restore history. SQLite to start, PostgreSQL when you outgrow it; the backend is one word in one file. |
| [02](./docs/02_logging_engine.md) | Logging engine | shared layer | `dbabrain/logging_ops`, `logs/` | Scoped application logs, runtime logs, shared errors, and daily archives. |
| [03](./docs/03_app_command_daemon.md) | App command daemon | app | `dbabrain/jobs` (run as `dbabrain daemon`), `data/app_commands.json` | The scheduler: runs each app on its own interval inside its allowed hours, skips one that is still running, and forwards the secret passphrase to every child process. |
| [04](./docs/04_metrics_engine.md) | Metrics engine | app | `dbabrain/metrics`, `data/db_instances.json`, `data/metric_definitions.json` | Over a hundred metrics across four engines — availability, capacity, performance, recoverability, security, maintenance — collected and normalised into one shape. |
| [05](./docs/05_sql_task_runner.md) | SQL task runner | app | `dbabrain/sql_tasks`, `data/sql_commands.json`, `data/sql_targets.json` | Your own SQL, on a schedule or on request, against approved targets, delivered as text or a spreadsheet. The SQL is a reviewable file, never a string in configuration. |
| [06](./docs/06_reports_app.md) | Reports | app | `dbabrain/reports`, `data/reports_config.json` | Turns measurements into scheduled reports and inventory pages, with a freshness gate so a stale number is never reported as a current one. |
| [07](./docs/07_telegram_app.md) | Chat delivery and commands | app | `dbabrain/telegram`, the Telegram data files | Delivers the outgoing queue one message at a time, and executes the commands people send back — gated by the person's clearance *and* the chat's. |
| [08](./docs/08_backup_restore_app.md) | Backup / restore | app | `dbabrain/backup_restore`, `data/restore_config.json` | Runs backups, restores them onto a disposable target, verifies the result, and records what was proven and when. |
| [09](./docs/09_sla_slo_compliance_app.md) | SLA / SLO compliance | app | `dbabrain/sla`, `data/sla_policies.json` | Computes indicators from stored measurement history, evaluates objectives with an error budget, and reports what is left of it. |
| [10](./docs/10_sre_app.md) | SRE | app | `dbabrain/sre`, `data/sre_config.json` | Provisions the disposable lab databases that drills and rehearsals need — single instances or small HA clusters, in Docker or on VMs. |
| [11](./docs/11_control_app.md) | Control | app | `dbabrain/control`, `config.json` | Builds and deploys the toolkit to another node, and watches the toolkit itself — the one app that reports on the others. |
| [12](./docs/12_webhost_app.md) | Web host | app | `dbabrain/webhost`, `data/webhost_config.json` | Serves the rendered reports over HTTP and hosts the console. Publishes files; never generates them. |
| [13](./docs/13_common.md) | **Common** — shared operations | shared layer | `dbabrain/common` | Reaching a host, running SQL, moving a file, rotating a password, confirming something dangerous. Every command takes one JSON object. **Invoked as a CLI, never imported.** |
| [14](./docs/14_lib.md) | **Lib** — shared rules | shared layer | `dbabrain/lib` | Values and rules that are pure functions of their arguments: time windows, notify routing, severity, formatting. Imports nothing from the rest of the project. **Only ever imported, never run as a CLI.** |
| [16](./docs/16_mcp_app.md) | MCP server | app | `dbabrain/mcp`, `data/mcp_tools.json` | dbabrain for Claude Desktop and Claude Code on your own machine: the `common.cli` commands and the runtime store as 45 MCP tools, one per object (`<verb>-<object>`, each command an operation of one), each command's own gate kept, every answer redacted and capped. |
| [15](./docs/15_transport.md) | **Transport** — the one client | shared layer | `dbabrain/transport` | Starts `common.cli` and `db.cli` for every component: `lib` builds the command and reads the answer, this runs the process between them. Imports only `lib`. |

**Sixteen components, and the list is closed.** Eleven apps and five shared layers, as the Kind column
says; anything new is one of them or a seventeenth ORD with its own directory and its own doc.

> **Every component has a doc, and every doc has a component.** One `docs/NN_*.md` per package,
> both directions, enforced by `tests/tree/test_docs_cover_every_component.py`. A component is not
> finished until its doc exists.
>
> That is a claim few projects can make, and it was written the hard way: one shared layer reached
> 46 modules and roughly 6,500 lines with no documentation and a fully green suite, because nothing
> connected the two directories.

---

## Install

Python **3.12+**. Every database driver is an extra, so a DBA who runs only PostgreSQL is not made
to install an ODBC driver and an Oracle client to start.

```bash
python -m venv .venv                            # Windows: py -m venv .venv
.venv/bin/pip install 'dbabrain[postgres]'      # Windows: .venv\Scripts\pip
. .venv/bin/activate                            # Windows PowerShell: .venv\Scripts\Activate.ps1
dbabrain --version
```

Every command on this page runs in that activated venv: without it `dbabrain` is not on the PATH -
or another install's is, and runs instead.

| Extra | For |
| --- | --- |
| `[postgres]` | PostgreSQL — pure Python, nothing else to install |
| `[mysql]` | MySQL / MariaDB — pure Python |
| `[oracle]` | Oracle — no client library needed for 12.1 and newer |
| `[mssql]` | SQL Server — **also needs Microsoft's system ODBC driver** |
| `[ssh]`, `[winrm]` | OS-level metrics and maintenance on Linux / Windows targets |
| `[wmi]` | old Windows hosts with neither SSH nor WinRM (Windows Server 2003), over WMI (`cmd_access.method: "wmi"`) - a Linux node only |
| `[ai]` | the AI assistant |
| `[mcp]` | `dbabrain mcp serve` and `dbabrain mcp connect` |
| `[all]` | everything but `[wmi]` |

Full instructions, including the two prerequisites that are not pip-installable and the container
image: **[`docs/installation.md`](./docs/installation.md)**.

**Upgrading** an installed root: `pip install --upgrade dbabrain`, then

```bash
python -m dbabrain.db.cli --config config.json init                # the store's schema; safe to repeat
python -m dbabrain.common.cli upgrade-config '{}'                   # the plan: what moves, file by file
python -m dbabrain.common.cli upgrade-config '{"dry_run": false}'   # apply; each file is copied first
```

Run it with every upgrade, before the new version starts. A field that was only renamed is still read by its old name; one the
new version requires is not made up: what needs it refuses by the field's name - a backup or a restore entry, or the
daemon itself - until the files are moved. `init` and `import-data` say when there is something to move. A record whose
two spellings disagree is reported and its file left alone.

## What it produces

Before installing anything, look at the output. **[`examples/showcase/`](./examples/showcase)** holds
the four report families a live estate publishes — fleet inventory, per-server metrics, index usage,
SLA — captured whole, with every name that belongs to that estate replaced by a stable fake one.
Real fleets, real fragmentation, real verdicts; nothing invented and nothing traceable.

Four of those pages, as pictures — click one to open it full size:

[![Fleet inventory and health report: server counts per engine, critical findings ordered by severity with a recommended action](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/fleet-inventory.jpg)](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/fleet-inventory.jpg)

*Fleet inventory: every instance, its health, and a priority list of what to act on first, each
with a recommended next step.*

[![Per-server metrics page: health score, status cards for availability, CPU, memory, disk, backup and security, and a list of problems](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/server-metrics.jpg)](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/server-metrics.jpg)

*Server metrics: one card per health area, showing the worst reading, the rule that graded it and
what it means.*

[![SLA / SLO compliance page with the overall verdict and one card per engine](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/sla.jpg)](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/sla.jpg)

*SLA / SLO compliance: a verdict per engine, computed from stored history with no database
connections.*

[![Index usage report for one SQL Server instance: total, unused, cold and droppable indexes](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/index-usage.jpg)](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/index-usage.jpg)

*Index usage: total, unused, cold and droppable indexes per instance, with how long the counters
cover.*

A repository cannot show you an HTML page — GitHub renders `.html` as source — so they are published
at [dbabrain.dev/reports/](https://dbabrain.dev/reports/) (from 2.1; GitHub Pages served them before), or you can serve
the folder yourself:

```bash
cd examples/showcase
python -m http.server 8000      # then open http://localhost:8000/
```

Most of those pages open straight from disk. The fleet metrics page does not: it is one page for the
whole estate and fetches one series file per server as you pick it, and a browser refuses that from
a `file://` page. That is the browser's rule, not a defect in the copy.

## Five minutes

A throwaway container, a least-privilege login, seven real measurements — and nothing to uninstall
afterwards:

**[`examples/postgres-quickstart/`](./examples/postgres-quickstart)** — needs no system packages.
**[`examples/sqlserver-quickstart/`](./examples/sqlserver-quickstart)** — same shape, and it finds
a real problem with the instance, then clears it once you fix it.

The examples are in the repository, not in the pip package:

```bash
git clone --depth 1 https://github.com/tanthanhkaka01/dba-brain.git   # --branch v<dbabrain --version> to match
cd dba-brain/examples/postgres-quickstart
docker compose up -d
python -m dbabrain.db.cli      --config config.json init
cp secrets/secret_text.example.json secrets/secret_text.json          # the monitor login's password ...
python -m dbabrain.cli encrypt-secret --key-base64 "cXVpY2tzdGFydA=="  # ... into the encrypted store
export DBABRAIN_SECRET_KEY=quickstart     # PowerShell: $env:DBABRAIN_SECRET_KEY = "quickstart"
python -m dbabrain.metrics.cli --config config.json collect --dry-run
python -m dbabrain.metrics.cli --config config.json collect
python -m dbabrain.metrics.cli --config config.json report
```

---

## Two ways to drive it

After `pip install`, someone has to describe the estate — which instances exist, which credentials
reach them, where alerts go. There are two ways to do that, and they differ only in who writes the
files.

| | Who configures it | Status |
| --- | --- | --- |
| **A person, in a browser** | A web console: add an instance the way a database client does — host, port, user, password — and it collects | **Planned.** The console ships and edits configuration; the add-an-instance flow does not |
| **An agent, writing JSON** | Every decision is a file. An agent writes them and runs three commands | **This is the supported path today** |

The agent path is the supported one on purpose: the configuration surface has to be settled before
something generates it, and a console that writes files nobody has agreed the shape of becomes a
second source of truth. The console itself ships — it serves the reports and edits configuration —
but adding an instance from a host, a port and a password is not in it yet.

**Both paths are written out step by step, with what to assert after each one, in
[`docs/first_run.md`](./docs/first_run.md).** It is written to be followed by a program and to be
readable by a person, because until the console lands they do the same thing.

---

## From nothing to a running estate

Every command below is real and in this release. The long form, with what each step proves and what
bites people, is [`examples/standing-up-a-node.md`](./examples/standing-up-a-node.md).

Two things belong in every shell that runs these:

```bash
read -rsp 'Passphrase: ' DBABRAIN_SECRET_KEY; echo; export DBABRAIN_SECRET_KEY   # typed, not shown, in no history
# PowerShell: $env:DBABRAIN_SECRET_KEY = [Net.NetworkCredential]::new('', (Read-Host 'Passphrase' -AsSecureString)).Password
export PYTHONIOENCODING=utf-8                  # a Windows console is cp1252 and dies on the emoji
```

### 1. Install, and write the starting files

```bash
mkdir my-estate && cd my-estate
python -m venv .venv && . .venv/bin/activate     # Windows: py -m venv .venv; .venv\Scripts\Activate.ps1
pip install "dbabrain[all]"                       # or only the extras you need (Install, above)
dbabrain                # proves the venv's dbabrain runs: no tool root here yet, so it names init
dbabrain init           # config.json, data/*.json, secrets/, AGENTS.md, assets/, logs/, runtime/; prints the next steps
```

`[winrm]` is not optional if you monitor a Windows host outside a domain: without `pypsrp` the OS
collectors fall back to a local shell that cannot authenticate, and the run looks fine while proving
nothing.

Then **register the node with dbabrain.dev** - free, with your own email. Reports, backup and restore, the SRE commands, the
MCP tools that change something, the metric alerts and the assistant run only on a registered node; collecting metrics, SQL
tasks, SLA checks and the console need no registration, so you can do this later:

```bash
# DBABRAIN_SECRET_KEY is set (above): the passphrase of this node's secrets, yours to choose and keep
dbabrain key-request '{"server": "https://mcp.dbabrain.dev"}'   # dbabrain.dev's address, stated - no default;
                                                   # open the link it prints, sign in, approve
                                                   # now switch Telegram on, with a chat for the `critical` level (step 6):
                                                   # registering is said there, and is refused without one
dbabrain mcp connect                               # links this node with that key, then ends
dbabrain mcp register "@admin.json"                  # the node and its admin (the linked email): the certificate, 14 days
dbabrain mcp connect                               # keep it running for the MCP connector (or schedule it)
dbabrain ai-key                                    # optional: the assistant, on your own Anthropic key
dbabrain telegram ai-ask "What do I set up next?"
dbabrain db --config config.json timezone --set <Area/City>   # the clock, before anything is scheduled - init writes UTC
```

**Run `dbabrain mcp register` again every 14 days**: nothing renews the certificate by itself (Telegram says so a few days
before), and the node must have reached dbabrain.dev within the last 6 hours. Until it is there the metric alerts, and the
backup, restore and report commands in steps 7 to 9, stop at the door and say so
([docs/16](./docs/16_mcp_app.md#the-certificate-opens-the-premium-features)).

### 2. The store

```bash
python -m dbabrain.db.cli --config config.json init       # optional: the first command that writes makes it
python -m dbabrain.db.cli --config config.json check      # tables, schema_version
```

SQLite under `runtime/` by default — nothing else to install, and the first command that writes creates it;
`init` makes it up front, and is what to run after an upgrade or on PostgreSQL. `data/store_config.json` is where you
move to PostgreSQL later; `db use-store sqlite|postgresql` switches it.

### 3. Prove the schedule runs before configuring anything

```bash
python -m dbabrain.jobs.cli --config config.json --once
```

**Every shipped command must reach `status=done` on a root where nothing is configured**, reporting
what is missing rather than failing. The web host is skipped by `--once` on purpose — it is a
long-running service — and on a node not registered yet the reports and backup / restore
commands are skipped too, said once. If something errors here, stop: it will not get better once there is data.

### 4. Add a database — one command, not four hand-edits

```bash
python -m dbabrain.common.cli instance-add - <<'JSON'
{"server_id": "ACME-192-0-2-9", "db_type": "sqlserver", "ip": "192.0.2.9",
 "port": 1433, "service_name": "MSSQLSERVER", "instance_name": "MSSQLSERVER", "major_version": 16,
 "server_name": "SQL01", "os": "Windows Server 2022", "platform": "windows", "owner": "DBA",
 "site": "ACME", "environment": "prod", "username": "dba_monitor", "password": "<the password>"}
JSON
```

It writes the inventory record, the credential and the **encrypted** secret together; the password
never reaches the disk in the clear. Read it from stdin (`-`) rather than passing it inline, or the
password is in your shell history and in `argv`.

Three fields fail in ways that do not name themselves:

- **`service_name` is a label, not a database.** Metric collection connects to `master` on SQL
  Server, always. Naming a database here fails every target with `Cannot open database (4060)`.
- **`major_version` picks the query variant.** Wrong version, wrong SQL, confusing errors.
- **`default_credential_name` is a reference**, not a password.
- **Each engine has its own required fields** (`describe-object db_instance`, `required_by`): every one
  its `os`, `platform`, `owner`; Oracle on the host its `oracle_home`, PostgreSQL its `pg_data_dir`. A record with
  a gap is refused with every gap named - a restore reads the machine's facts from it.

Adding it is all there is: `active` (the older spelling `enabled` is still read) defaults on and
the flags cascade `active → metrics → reports`, so the instance is collected **and** appears on the fleet
inventory, its own metrics page, the index report and SLA with no second switch. To keep one
registered but off the reports, say `"reports": {"enabled": false}` — that keeps it collected. To keep its
metrics out of the Telegram alerts only, list them in `"report_policy": {"disabled_metric_codes": [...]}` -
`["*"]` for every metric - and it stays collected, on the pages and graded by the SLA.

For an OS-only host (no database), add `cmd_access` with `method: "ssh"` or `"winrm"`, a
`credential_name`, and `auth_type` **stated explicitly** — it defaults to `key`. `method: "local"`
with a remote `host` reports the local machine's CPU under that host's name, and is refused.

```bash
python -m dbabrain.common.cli list-targets '{}'          # what is registered
python -m dbabrain.common.cli check-secret '{}'          # can each credential actually authenticate
python -m dbabrain.metrics.cli --config config.json collect --dry-run
python -m dbabrain.metrics.cli --config config.json collect
```

### 5. Start the daemon

```powershell
Start-Process -FilePath ".venv\Scripts\dbabrain.exe" `
              -ArgumentList "daemon","--config","config.json" `
              -WorkingDirectory (Get-Location) -WindowStyle Hidden
```

The clock set in step 1 (`timezone --set`) decides what a `time_window`'s
`from_hour`/`to_hour` mean, and the default is UTC — on a `+07` estate that puts the heavy nightly
metrics (`DATABASE_CHECKDB`, `MAINTENANCE_INDEX_*`, `OS_REBOOT_PENDING`) in the middle of the
working day.

The reports and the console come up on `http://<host>:8080/report_dba/` and `/dbabrain/`. The first sign-in: `dbabrain webhost bootstrap-admin` on the
node makes `admin` and prints its password, once.

### 6. Telegram — the bot, its groups, and who may command it

```bash
# 1. the token from BotFather, straight into the encrypted store - asked for on the terminal, not shown
python -m dbabrain.common.cli secret-set TELEGRAM_BOT_TOKEN

# 1b. point this node at that token - it reads the bot's id and name back from Telegram
#     (init leaves the ref empty: without this step the token is stored and never used)
python -m dbabrain.telegram.cli --config config.json use-bot --ref TELEGRAM_BOT_TOKEN

# 2. who the token belongs to
python -m dbabrain.telegram.cli --config config.json bot-info

# 3. add the bot to your groups as an ADMIN, post one message in each, then discover them
python -m dbabrain.telegram.cli --config config.json save-updates

# 4. give each discovered group its notify level, and yourself the level that may run commands
python -m dbabrain.telegram.cli --config config.json group-level --group -1001234567890 --level warning
python -m dbabrain.telegram.cli --config config.json user-level  --user @you --level 100

# 5. prove the routing before trusting it - `route` takes the level as a positional argument
python -m dbabrain.telegram.cli --config config.json route warning
python -m dbabrain.telegram.cli --config config.json send-message --chat-id -1001234567890 --text "hello"
```

A **non-admin bot cannot read group messages** unless privacy mode is off — that is the usual reason
`save-updates` finds nothing. Alerts ship on; nothing can be sent before a token exists *and* a
group has a level, so storing the token is the switch. The explicit `level_chat_map` wins over a
group's own `notify_level`, so change both or neither.

**Never type a password into a bot command line.** A command line is stored — in Telegram's history
and in this node's tables. Answer secret prompts at the prompt (they are stored masked) or use a
`secret_ref`.

### 7. Backups

Backups are declared in `data/restore_config.json` under `backups`, each with its jobs and a
`cleanup_retention` **in seconds** — the field is required, because a backup directory nobody prunes
fills a disk and "keep forever" should be something somebody wrote down.

```bash
python -m dbabrain.backup_restore.cli --config config.json list-backups     # what is configured
python -m dbabrain.backup_restore.cli --config config.json backup           # run what is due
python -m dbabrain.backup_restore.cli --config config.json prune-backups    # apply retention
```

One backup from a self-contained spec, without configuring anything:

```bash
python -m dbabrain.common.cli backup-database "@request.json"
python -m dbabrain.common.cli list-backup-files "@request.json"   # full / diff / log, per engine
```

### 8. Restore, and the drill that proves a backup is real

Restores are declared beside the backups under `restores`. A restore is how you learn a backup is a
backup rather than a file.

```bash
python -m dbabrain.backup_restore.cli --config config.json restore-workflow --restore-id <id> --dry-run  # the chain, by LSN
python -m dbabrain.backup_restore.cli --config config.json restore-workflow --restore-id <id>  # copy, restore, check
python -m dbabrain.backup_restore.cli --config config.json restore-workflow --restore-id <id> --point-in-time "2026-09-25 12:00:00 +07:00"
```

**A physical restore carries the source's logins with it.** After a drill the target answers to the
*source's* password, so the credential you stored for the target goes stale — re-point it or rotate
it, and expect that the first collection after a drill fails until you do.

Both halves run on the schedule as `APP-BACKUP-RESTORE`; an install with nothing configured reports
"nothing configured" and finishes `done`.

### 9. Check what you built

```bash
python -m dbabrain.common.cli self-status '{}'                       # this node, and the URLs it serves
python -m dbabrain.reports.cli --config config.json inventory-workflow --days 7 --beauty 1
python -m dbabrain.sla.cli --config config.json validate
```

The fleet page should list every instance you registered, each row linking to its own metrics page
and — for SQL Server targets, once the nightly index metric has run — its index report.

---

## How it is configured

Everything is JSON you own. **A new threshold, target, route, schedule or severity belongs in
`data/*.json`, never as a literal in Python** — the design assumes the person affected by a setting
can read it, change it, and be reviewed on the change.

```text
config.json      → where runtime output goes, and which declaration files to read
data/*.json      → what to run, monitor, report and deliver
secrets/         → the plaintext source of the encrypted secret store (git-ignored)
assets/          → the SQL and scripts that implement it
```

Every configuration file has a `*.example.json` beside it, complete enough to copy, rename and
edit, with a `notes` array explaining what it decides and why.

**The tool finds its configuration by a stated order**, not by where its code sits on disk:
`DBABRAIN_HOME`, then the working directory if it holds `data/` or `config.json`, then the package
location. That is what makes an installed copy work, and it is why standing in an example
directory is enough to run against it.

See **[`docs/configuration.md`](./docs/configuration.md)**.

### Which clock a time is in

Two clocks, never mixed within one page or message, and every time a person reads names its offset.

- **Stored: UTC.** Every moment in the runtime store is UTC, whatever `timezone` says: a PostgreSQL
  store holds it as `timestamptz`, a SQLite store as `YYYY-MM-DDTHH:MM:SSZ` text, and both read it
  back as that text. A stored value has to sort and compare, and it can do that in one zone only.
  Changing `timezone` changes no stored row. Since 2.0.0 that includes a restore's requested moment
  (`restore_runs.point_in_time`; a restore asked for the newest records the moment it was asked, with
  `latest` true) and the moments a restore read off its backups' headers
  (`restore_chain_files.backup_ended_at`, `stopat`), moved from the source server's clock by its
  offset - or left empty when that offset cannot be read, never guessed.
- **Shown and scheduled: the configured timezone.** `config.json` → `timezone` (an IANA name such as
  `Asia/Ho_Chi_Minh`, or a fixed offset such as `+07:00`; `DBABRAIN_TIMEZONE` overrides it on one
  node). It is the clock of:
  - every report page under `/report_dba/` - fleet inventory, server metrics, SLA, index usage, backups,
    restores (the restore calendar's days included) - each page whole in it, e.g.
    `2026-12-03 09:41:00 +07`;
  - Telegram messages and reports, CLI listings, log lines, the console's overview, the
    `YYYYMMDD_HHMMSS` prefix of a generated file and the day a report is archived under (`?date=`);
  - what a clock decides: a `time_window`'s hours and days, SLA month boundaries, the date in a
    backup's file name and the day of the weekly full, the AI assistant's daily and monthly allowance.
- **Two console pages read the store as it is, in UTC**, and say so on every time: *Users* (logins,
  lock-outs) and *AI usage* (requests, its days). Each is UTC throughout.
- **A database's own clock, printed as recorded.** Where a restored database stopped, as the target's
  own `restorehistory` states it, is the SOURCE server's clock: a reading, not a stored moment, and the
  page says whose clock it is. A STOPAT is asked in that clock too, and stored in UTC once the run
  knows the offset (the plan's reading, the catalogued backups' own ends, or the backup files' names).

`dbabrain db timezone --format txt` prints what a node resolved; `docs/configuration.md` §3.1 has the rest.

## Secrets

Passwords and tokens live encrypted in `data/encrypted_secret_text.json` — PBKDF2-HMAC-SHA256 over
a per-file salt, sealed with Fernet. The passphrase is supplied at run time and is never written to
disk, a log, or the store. Configuration names a *reference*; the value is resolved from the
environment first and the encrypted store second, so an organisation with an external secret
manager never has to use the built-in one.

A request carrying a password is passed on **stdin**, never as a command-line word — argv is
world-readable in the process table.

See **[`docs/security.md`](./docs/security.md)**, which also covers the least-privilege login the
toolkit needs on each engine, the audit trail, and running with no outbound network access.

## How it is put together

Sixteen components - eleven apps and five shared layers - and rules about who may call whom, four
of them below - with a guard test beside each rule, because a diagram describes what someone
intended and a test describes what is true this morning.

> `common` **may not be imported** — it is only ever run as a CLI.
> `lib` **may not run a CLI** — it is only ever imported.
> No app imports another app.
> No shared layer imports an app.

![Who may call whom: the eleven apps import transport, db, logging_ops and lib; transport starts common.cli as a process; common and transport import lib](https://raw.githubusercontent.com/tanthanhkaka01/dba-brain/main/docs/img/who-may-call-whom.svg)

See **[`docs/architecture.md`](./docs/architecture.md)**.

---

## Documentation

| Start here | |
| --- | --- |
| [`docs/installation.md`](./docs/installation.md) | pip and Docker, the engine extras, the ODBC and Oracle prerequisites |
| [`docs/first_run.md`](./docs/first_run.md) | From `pip install` to a collected metric — the agent path in full, and what the browser path will be |
| [`docs/configuration.md`](./docs/configuration.md) | Where configuration lives, and what every file decides |
| [`docs/security.md`](./docs/security.md) | Secrets, least privilege, the audit trail, air-gapped operation |
| [`docs/architecture.md`](./docs/architecture.md) | The components, the layers, and the rules that keep them apart |
| [`examples/`](./examples) | Worked configurations you can copy whole |
| [`examples/showcase/`](./examples/showcase) | The pages a real estate publishes, scrubbed — what the output actually looks like |

| Component reference | |
| --- | --- |
| [`docs/01_runtime_store.md`](./docs/01_runtime_store.md) | Store backends, schema, migration, troubleshooting |
| [`docs/02_logging_engine.md`](./docs/02_logging_engine.md) | Log scopes, files, and archive behaviour |
| [`docs/03_app_command_daemon.md`](./docs/03_app_command_daemon.md) | Scheduling, time windows, timeouts, key forwarding |
| [`docs/04_metrics_engine.md`](./docs/04_metrics_engine.md) | The metric catalogue per engine, and least-privilege setup |
| [`docs/05_sql_task_runner.md`](./docs/05_sql_task_runner.md) | SQL task configuration, parameters, and execution |
| [`docs/06_reports_app.md`](./docs/06_reports_app.md) | Report creation, schedules, and finding delivery |
| [`docs/07_telegram_app.md`](./docs/07_telegram_app.md) | Delivery, bot commands, and permissions |
| [`docs/08_backup_restore_app.md`](./docs/08_backup_restore_app.md) | Backup, restore, verification, and history |
| [`docs/09_sla_slo_compliance_app.md`](./docs/09_sla_slo_compliance_app.md) | Objectives, indicators, and error budgets |
| [`docs/10_sre_app.md`](./docs/10_sre_app.md) | Lab provisioning, HA topologies, and delegated workflows |
| [`docs/11_control_app.md`](./docs/11_control_app.md) | Build, deploy, and watching the toolkit itself |
| [`docs/12_webhost_app.md`](./docs/12_webhost_app.md) | Serving reports, the stable `latest` link, snapshot selection |
| [`docs/13_common.md`](./docs/13_common.md) | The shared operations layer, command by command |
| [`docs/14_lib.md`](./docs/14_lib.md) | The pure rules layer, the purity guarantee, and the module index |
| [`docs/15_transport.md`](./docs/15_transport.md) | The one client of `common.cli` and `db.cli`, and why the launch has a layer of its own |
| [`docs/16_mcp_app.md`](./docs/16_mcp_app.md) | dbabrain as an MCP server for Claude Desktop and Claude Code |
| [`docs/rules.md`](./docs/rules.md) | Every rule the project keeps, numbered, with the test that guards it |

| Project | |
| --- | --- |
| [`CONTRIBUTING.md`](./CONTRIBUTING.md) | How to contribute, and the rules that exist because something broke |
| [`SECURITY.md`](./SECURITY.md) | Reporting a vulnerability |
| [`CHANGELOG.md`](./CHANGELOG.md) | What changed, written for someone deciding whether to upgrade - the last four versions; older ones in [`docs/releases/CHANGELOG_ARCHIVE.md`](./docs/releases/CHANGELOG_ARCHIVE.md) |
| [`CODE_OF_CONDUCT.md`](./CODE_OF_CONDUCT.md) | |

---

## Tests

The suite is **offline**: no database, no network, no delivery. That is why it runs anywhere and
why you can refactor with it.

```bash
.venv/bin/python -m pytest tests -q                         # full suite
.venv/bin/python -m pytest tests/<component> -q             # one component: tests/metrics, tests/mcp ...
.venv/bin/python -m pytest tests -q -m guard                # the guards of docs/rules.md
```

Each file sits in the folder of the `dbabrain` package it tests (`tests/<package>/`), the guards of the tree as a whole
in `tests/tree/`. Each test also carries its file's kind as a marker - `guard` (named in `docs/rules.md`), `contract`
(a shape others rely on), `case` (written for one ORD, incident or bench case) or `unit` - read by `tests/kinds.py`
from what the tree already says, never written on a test by hand.

Tests read as prose — a module docstring explaining *why the behaviour matters*, then test names
that are sentences.

## Contact: investors, sponsors and developers welcome

DBA Brain is free and open source, developed and maintained by DBA Brain Studio - and open to people who want to build
it further together. **Investors and sponsors**: talk about investment, partnership or sponsorship.
**Developers**: engines, metrics, reports, fixes - read [`CONTRIBUTING.md`](./CONTRIBUTING.md) and open
an issue or a pull request, or write first. Get in touch directly:

| | |
| --- | --- |
| Website | [dbabrain.dev](https://dbabrain.dev/) |
| Email | [tanthanhkaka01@dbabrain.dev](mailto:tanthanhkaka01@dbabrain.dev) |
| Email | [tanthanhkaka01@gmail.com](mailto:tanthanhkaka01@gmail.com) |
| Phone | +84 888 783 789 (0888 783 789) |

For bugs and feature requests, please use GitHub issues. For a security problem, follow
[`SECURITY.md`](./SECURITY.md) rather than email.

## License

[Apache License 2.0](https://github.com/tanthanhkaka01/dba-brain/blob/main/LICENSE). See
[`NOTICE`](https://github.com/tanthanhkaka01/dba-brain/blob/main/NOTICE), and
[`THIRD_PARTY_NOTICES.md`](https://github.com/tanthanhkaka01/dba-brain/blob/main/THIRD_PARTY_NOTICES.md) for the
libraries it uses and the software in the container image - which includes Microsoft ODBC Driver 17 and 18 for SQL
Server under Microsoft's license terms (using the image means accepting them) and Microsoft's MIT-licensed go-sqlcmd.
