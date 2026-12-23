# Architecture

Sixteen components - eleven apps and five shared layers - with the rules about who may call whom numbered in
[`rules.md`](./rules.md). Every rule has
a test beside it, which is the only reason a stated architecture is worth reading — a diagram
describes what someone intended, a guard test describes what is true this morning.


---

## 1. The components

Eleven apps (ORD 03-12 and 16) and five shared layers (`db` 01, `logging_ops` 02, `common` 13, `lib` 14,
`transport` 15) - the kinds are listed in [`rules.md`](./rules.md#the-components). Each app is one
directory under `dbabrain/` with its own `cli.py`; every component has exactly one reference page under `docs/`.

| ORD | Component | Package | What it is |
| :---: | --- | --- | --- |
| [01](./01_runtime_store.md) | Runtime store | `dbabrain/db` | The database the toolkit keeps its own data in: job runs, measurements, reports, the delivery queue, the backup catalog, and the configuration mirror. Also holds the row shapes the store persists. |
| [02](./02_logging_engine.md) | Logging engine | `dbabrain/logging_ops` | One logger per app: files under `logs/`, rows in `job_runs`, and the notify level that decides which chat hears about it. |
| [03](./03_app_command_daemon.md) | App command daemon | `dbabrain/jobs` (run as `dbabrain daemon`) | The scheduler. Reads `app_commands.json` and runs every other app on its own interval; a child gets the passphrase from the scheduler, never from a command line. |
| [04](./04_metrics_engine.md) | Metrics engine | `dbabrain/metrics` | Collects every metric from every enabled target and writes the results. Reports and SLA both read what it produces. |
| [05](./05_sql_task_runner.md) | SQL task runner | `dbabrain/sql_tasks` | Runs the scheduled SQL scripts against their configured targets and delivers the output. |
| [06](./06_reports_app.md) | Reports | `dbabrain/reports` | Turns collected measurements into the scheduled reports and the inventory pages. |
| [07](./07_telegram_app.md) | Telegram | `dbabrain/telegram` | Delivers the outgoing queue one message at a time, and executes the commands people send back. |
| [08](./08_backup_restore_app.md) | Backup / restore | `dbabrain/backup_restore` | Runs backups, proves them by restoring, and records what was verified and when. |
| [09](./09_sla_slo_compliance_app.md) | SLA / SLO compliance | `dbabrain/sla` | Validates the objectives against collected measurements and reports the error budget left on each. |
| [10](./10_sre_app.md) | SRE | `dbabrain/sre` | Provisions and moves the disposable lab databases that drills and rehearsals run against. |
| [11](./11_control_app.md) | Control | `dbabrain/control` | Builds and deploys the toolkit to another node, and watches the toolkit itself. |
| [12](./12_webhost_app.md) | Web host | `dbabrain/webhost` | Serves the rendered reports over HTTP and hosts the console. |
| [13](./13_common.md) | **Common** — shared operations | `dbabrain/common` | Reaching a host, running SQL, moving a file, handling a secret. Invoked as a CLI, never imported. |
| [14](./14_lib.md) | **Lib** — shared rules | `dbabrain/lib` | Values and rules that are pure functions of their arguments. Imported everywhere, runs nothing. |
| [15](./15_transport.md) | **Transport** — the one client | `dbabrain/transport` | Starts `common.cli` and `db.cli` for every component: `lib` builds the command and reads the answer, this runs the process between them. Imports only `lib`. |
| [16](./16_mcp_app.md) | MCP server | `dbabrain/mcp` | dbabrain as an MCP server: the `common.cli` commands and the runtime store as tools, over stdio for a local client or linked to the dbabrain.dev connector (`dbabrain mcp connect`). |

The root package `dbabrain` is **not** a component and holds nothing of its own (R41): `dbabrain/cli.py`
is the `dbabrain` entry point and only dispatches - `dbabrain <component> ...` to that
component's CLI, and `init`, `guide`, `encrypt-secret`, `ai-key`, `export-data`, `import-data`,
`key-request`, `key-renew`, `key-status` to the `common.cli` commands of those names (its `dbabrain.config` alias of `dbabrain.lib.config` was deleted in 0.25.0);
`dbabrain/__init__.py` re-exports the version from `lib/version.py`. The last command the root
answered itself, `check-credentials`, is a `common.cli` command since 0.24.0 - the target loader and
the Telegram resolver it asks moved to `lib.data_sources` - and `dbabrain check-credentials` is an
alias of it.

**The list is closed.** Anything new is one of the sixteen or it is a seventeenth ORD with its own
directory, its own CLI and its own doc. There is no component that quietly is neither.

> **Every component has a doc, and every doc has a component** — both directions, enforced by
> `tests/tree/test_docs_cover_every_component.py`. A component is not finished until its doc exists.
>
> That guard exists because of `lib`. It was split out of `common`, grew to 46 modules and roughly
> 6,500 lines — the second-largest thing in the tree — and stayed undocumented for two days with a
> fully green suite, because nothing connected the two directories. The reverse direction matters
> as much: a doc whose component was deleted reads as current reference and describes nothing.

---

## 2. The shared layers: `common` does, `lib` decides, `transport` connects

> **`common` (ORD 13) may not be imported — it is only ever run as a CLI.**
> **`lib` (ORD 14) may not run a CLI — it is only ever imported.**
> **`transport` (ORD 15) starts `common.cli` and `db.cli` — and nothing else starts them.**

```
  app ──import──▶ transport ──import──▶ lib ◀──import── common
   │                  │ starts                            ▲
   │                  └──── python -m dbabrain.common.cli ──┘   (JSON on stdin, envelope back)
   └──import──▶ lib, db
```

`lib` builds the command and reads the answer; `transport` starts the process between them
([`15_transport.md`](./15_transport.md)). The launch had to live somewhere every app can import that
is neither `lib` (which is imported everywhere and starts nothing) nor `common` (which apps may not
import, and which never starts a process) - so it is a layer of its own, the smallest in the tree.

The split is by what a thing **is**, not by who calls it.

`common` **does** things. Reaching a host, running SQL, rotating a password: those are operations,
and an operation can be a process. Putting it across a process boundary is what forces the request
to be a complete, inspectable JSON object and the answer to be a response envelope — which is why
the same call works for a scheduled run and for a one-off recovery against a machine that is in no
inventory at all.

`lib` **decides** things from its arguments. `policy_engine` classifies every measurement — tens of
thousands of rows for one index inventory — and `time_window` is consulted on every scheduler tick.
A process per call there is not a slower design, it is a broken one. And a class does not come back
from a subprocess.

---

## 3. The rules, and the test for each

**The complete, numbered list is [`rules.md`](./rules.md)** - every rule, its guard and the
exceptions that exist today. This section explains why the layering rules (R01-R11 there) are
shaped as they are.

### An app never imports another app

`tests/tree/test_import_boundaries.py::test_an_app_never_imports_another_app`

Nor does it run another app's CLI (R42, empty since 0.24.0): what two apps share is a rule in
`lib` - reading a piece of configuration included - or an operation in `common`, reached through
`transport`. An app never reads another app's files by hand; it reads them through the `lib`
function that owns their shape.

### A shared layer never imports an app

`tests/tree/test_import_boundaries.py::test_a_shared_layer_never_imports_an_app`

`common`, `db`, `logging_ops`, `lib` and `transport` sit *below* every app, so an import pointing back up
inverts the layering. This one is checked because it is invisible at run time: Python resolves the
cycle happily, the tests pass, and the layering is gone. One audit found seven such edges, each
added by someone who needed a single function and reached for the nearest copy.

`ALLOWED_UPWARD_IMPORTS` is the escape hatch, and it is deliberately awkward to extend: adding an
entry means writing down why an app-independent operation could not be expressed without an app.
It has been empty since 2026-08-15 - both entries it held were closed by moving code down.
The default answer is to move the shared thing **down**. Two more tests keep the list honest —
one deletes an allowance whose module is gone, one deletes an allowance nobody uses any more.

### An app does not import `common`

`tests/tree/test_app_common_imports.py::test_an_app_imports_no_common_module_outside_the_baseline`

It runs `python -m dbabrain.common.cli <command> '<json>'` instead, through `transport`. The
baseline was a shrinking allow-list with a per-entry reason, and a second test fails when an entry
stops being used, so the list could only get smaller - and it is empty now.

**No app is exempt any more.** Three were, each named at the guard, and each has gone:

- **`lib.data_sources`** — the single reader of the `data/` folder. It was `common`'s; since 0.24.0
  it is `lib`'s, which an app imports freely.
- **`control`** — the deploy tool, left out because it builds the image and the bundle. Since
  2026-09-26 it runs `common.cli` like every other app.
- **`metrics`, for the four modules it executed through** — gone since 0.24.0, when execution moved
  to `common.cli metric-batch`: one process for a batch of a target's due metrics, not one per
  measurement.

### `common` starts no processes

`tests/tree/test_import_boundaries.py::test_common_never_launches_a_dbabrain_cli`

A shared library that shells out to a CLI has taken a dependency on everything that CLI imports —
invisible to an import checker and just as binding. Notification routing is the worked example: the
shared layer used to run the Telegram app's CLI to read its settings. Since 0.24.0 nothing is
started at all: the configuration parser is `lib`'s (`lib/config.py`), so `lib.telegram_route`
answers the route in-process, and the **pure rule** for combining it with an entry's `notify` block
is `lib`'s too. Where a process is needed, `transport` is the one place that starts it.

### `common` looks nothing up

Everything it needs arrives in the request. A lookup inside the operations layer would make its
behaviour depend on files the caller cannot see — and it is what would stop the same call working
against a machine that is in no inventory, which is exactly the machine you need it for at 3am.

### `lib` imports nothing from `dbabrain`, and runs no CLI

`tests/lib/test_lib_is_pure.py::test_a_lib_module_imports_nothing_from_dbabrain`
`tests/lib/test_lib_is_pure.py::test_a_lib_module_does_not_run_a_cli`

The failure mode is undramatic: someone needs one helper, adds one import, and the layer every
component imports in-process quietly starts pulling configuration, a store connection, or an app
behind it. Then "apps do not import `common`" has been routed around rather than kept.

There is no exception since 0.24.0. `notify` and `telegram_route` were the two, each reading the
notify-level vocabulary from `dbabrain.config`; the configuration parser moved into `lib`
(`lib/config.py`), so they read a sibling and the allowance list at the guard is empty. Any new
exception should be argued as hard as those two were.

---

## 4. Two things every layer may touch

### The runtime store

ORD 01 owns it, it is the toolkit's own bookkeeping, and its connection is declared in
`data/store_config.json` rather than resolved from an inventory — so there is nothing for the
operations layer to resolve and nothing an operator could point at the wrong host. An app imports
`dbabrain.db`, calls a store method or writes SQL against it, and does not go through a CLI to do so.

The rule that matters is about the *monitored* estate: a customer database, a host over SSH, a
messaging endpoint. Those an app never reaches itself.

**The store describes itself, too.** A caller used to be able to say only "config.json" and let the
other side go and read it — so the one thing every app writes through was the one thing that could
not be stated in a request. Now a store declaration is a value: backend, host, database, schema,
user and the already-resolved password, travelling in the payload like anything else. Two things
follow, and both were problems before: a test can build one and point a subprocess at a temporary
store, and the password is in the payload, which is why every consumer takes its request on
**stdin** and never as an argv word.

### The row shapes

`tests/tree/test_import_boundaries.py::test_a_shape_module_imports_nothing_at_all`

The four shapes the store persists live beside the store that writes them, and import nothing at
all — not even from `lib`. A shape with a dependency stops being a shape.

---

## 5. Who the architecture is shaped for

Two readers, and the same properties serve both — which is why there is one set of them rather
than a tool with an agent mode bolted on.

| | **SRE / DevOps** | **An AI agent** |
| --- | --- | --- |
| Reach | Nothing installed on a monitored machine; it connects the way an operator does | Same. There is no host to provision before an agent can act |
| Interface | A CLI command per capability | The *same* CLI command — one JSON object in, one envelope out |
| Configuration | JSON files in version control; a threshold change is a diff | JSON files an agent writes; the schema is the same schema a person edits |
| Evidence | A `job_runs` row and a log line per run | The same row and the same line, whoever started it |
| Blast radius | The set of commands that exist | The set of commands that exist — not "whatever SQL it composed" |

**The last row is the load-bearing one.** The alternative to a typed operation is an agent writing
SQL and shell from prose, where what it can do is bounded only by what it happened to generate.
Here a capability either exists as a reviewed command or it cannot be reached at all, and the
review already happened when the command was written.

**And it is the load-bearing one for cost, too.** The call graph is the argument:

```text
   agent  ->  raw SQL / shell, once per check   ->  database
              ...and every row comes back into the model's context,
              healthy or not, to be graded there, on every cycle

   agent  ->  DBA Brain  ->  database
              ...one request out, one graded envelope back; the evidence
              is fetched only for a check that came back bad
```

Grading is a fixed decision. It belongs in SQL that somebody reviewed and that runs the same way
every time — not in a judgement a model re-derives from raw rows on every pass, paying for the rows
that were fine. What the agent's context is then spent on is the part that is genuinely hard: what
to do about the check that failed.

That is also why the envelope carries `success` and `message` beside `data`. A caller that only
needs to know whether to care never reads `data` at all.

**One code path, not two.** There is no agent-facing API beside the human-facing one, and that is
deliberate: a second entry point is a second place for a capability to diverge, and the one that
diverges is always the one nobody reads. It also means an agent cannot reach anything a human
cannot audit — "what did the agent do last night" is the same query as "what did the daemon do
last night", against the same table.

**What this does not make it.** The operations do not reason: no model schedules, grades, backs up
or alerts, and none is needed for any of it. A model is a caller - the optional assistant
(`telegram` app, answering through dbabrain.dev once the node is registered - its certificate, 2.3 - or on its own
Anthropic key; read-only tools, `docs/07_telegram_app.md`), an MCP client
(`docs/16_mcp_app.md`), or an agent in a shell - and it reaches the estate through the same commands
a person runs. A layer that does not reason is a layer you can audit, and every judgement that
carries consequences — restore this, fail over that — stays with whoever is accountable for it. The
value is that the operation underneath is typed, logged and identical no matter who asked for it.

---

## 6. The shape of a request

Every `common` command takes **one JSON object** — inline, from a file, or on stdin — with the same
shape as the configuration files, and answers with a response envelope
(`success` / `operation` / `message` / `error` / `error_kind` / `data` / `metrics`).

Never ad-hoc flags for the payload. That is what lets a configuration file, a chat command and a
shell caller pass the same request through untranslated, and it is what makes a failing scheduled
run reproducible by hand: the request is a value you can copy.

```
app  → lib.telegram_route.telegram_route(level)      # the route, read from config in-process
app  → db.queue_message.queue_message(request)    # in-process: apps import db (0.25.0)
         {"store": {...}, "chat_id": ..., "text": ..., "level": ..., "phase": ...}
           → the store named by the request (or the caller's own) takes the insert
shell → db.cli queue-telegram-message -           # the same insert, for a person or a script
```

The corollary, and it is a house rule rather than a nicety: **if you had to write a throwaway
script to do something, it belongs in `common` with a CLI command instead**, in the same change. A
scratch script answers once and takes its edge cases with it; the next person rewrites it and gets
a different answer. Several commands in this tree exist precisely because the scratch versions got
the port, the protocol or the parameter binding wrong.

---

## 7. How a run actually flows

```text
scheduler (dbabrain/jobs) — reads data/app_commands.json; with two nodes only the one that holds the lease
  ├─ metrics.cli collect
  │     resolves targets from data/db_instances.json + users.json
  │     runs common.cli metric-batch per batch of a target's due metrics → writes metric_results
  ├─ sql_tasks.runner                                  → writes sql_runs, queues output
  ├─ reports.cli run-scheduled
  │     reads metric_results, applies reports_config   → writes runtime/reports, queues findings
  ├─ sla.cli validate
  │     reads metric_results, applies sla_policies     → writes sla_runs / sla_results
  ├─ backup_restore.cli workflow                       → writes the backup catalog and restore_runs
  └─ telegram.cli run-workflow
        delivers ONE queued message, processes ONE incoming command, per pass
```

Two boundaries in that picture are load-bearing:

- **Producing a finding and delivering it are separate steps.** Metrics collect facts and never
  send a message; reports create content and queue it; the Telegram app owns delivery. Turn
  delivery off and everything upstream still works — which is why the toolkit sending nothing
  anywhere is a setting and not a promise.
- **One row at a time.** The delivery queue and the command processor deliberately mark, act on,
  and update a single row per call — never fetch a batch, act, then update statuses in bulk. See
  [`docs/07_telegram_app.md`](./07_telegram_app.md) for why.

---

## 8. Where the configuration comes from

Not from where the code sits. `DBABRAIN_HOME`, then the working directory if it holds `data/` or
`config.json`, then the package location — guarded by `tests/lib/test_tool_root_resolution.py`, with
`tests/tree/test_no_self_derived_project_root.py` refusing the `Path(__file__).parents[n]` idiom
everywhere except the one module allowed to ask where its own code lives.

Full detail in [`docs/configuration.md`](./configuration.md).
