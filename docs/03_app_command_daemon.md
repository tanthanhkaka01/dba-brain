# App Command Daemon

The package is `jobs` (`dbabrain/jobs`); the command is `daemon` - `dbabrain daemon`, or
`python -m dbabrain.jobs.daemon`. Two names for one app: `dbabrain --help` lists it as
`daemon (the jobs app)`, the component lists as `jobs`.

## Purpose

The App Command Daemon scans active app commands, checks `time_window` repeat intervals and allowed date/time ranges, starts a command again beside its own run only when its `run_mode` allows it, and starts SQL tasks, metrics, reports, Telegram, restore, and SLA apps as independent subprocesses.

## Running on request

A command runs for one of **two** reasons: it is due on its schedule, or somebody asked for it.
The second is a row in `app_command_requests`, written by the web console's "Run now" button or by
`python -m dbabrain.db.cli run-app`; the daemon consults the queue on every scan and starts the
command exactly the way the schedule would have.

A request deliberately **overrides both scheduling gates** — the allowed-hours window and the
repeat interval — because "run it now" is asked at the moment somebody needs the answer, which is
usually outside the window and usually right after the last run. It does **not** override
"already running": starting a second copy of a command in flight is how two collectors write the
same metric run.

The request is claimed with a conditional `UPDATE ... WHERE status = 'pending'` before the spawn,
so two daemons on one store cannot both act on it, and it is released back to pending if the spawn
itself fails. The resulting `job_runs` row carries `run_request_id` and `requested_by` in its
metadata, so a run at an odd hour is explainable from the run history alone. The daemon closes the
request as it reaps the process, and sweeps any left `started` by a daemon that was killed first.

See [01_runtime_store.md](01_runtime_store.md) for the table and
[12_webhost_app.md](12_webhost_app.md) for the button.

## Two nodes, one scheduler: the lease

**Every daemon keeps the scheduler lease** (`jobs/scheduler_lease.py`), a row of the store: the
node that holds it schedules, any other node on the same store **stands by** and takes the lease
when the holder stops or goes silent. One node alone takes the lease on its first pass and
schedules exactly as it did before - nothing else about a single-node estate changes.

**Its numbers are the node's own, in `data/store_config.json`** - none lives in the code, and
a daemon whose node states no block, or leaves one of them out, refuses to start, naming it (`upgrade-config`, step
`scheduler-lease`, writes the block into a node from before 2.7; step `service-leave` writes the fourth
number into a block from before 2.9):

```json
"scheduler_lease": {"lease_seconds": 60, "renew_seconds": 10, "handover_wait_seconds": 1800, "service_leave_seconds": 120,
                    "held_runs_again_seconds": 900}
```

| Field | Decides |
| --- | --- |
| `lease_seconds` | how long a granted lease lasts **on the store's clock** - and so how long the estate has no scheduler after the holder dies. Also the one age a node's last report may have before the node counts as not reporting: for a standby to be handed the lease, for a silent node's command to stop being waited for, and for a daemon at its start to take over from an earlier daemon of its own node that died without a word |
| `renew_seconds` | how often every daemon reports: the holder renews, a standby asks. `lease_seconds` is at least three times it - one lost renewal changes nothing, and a holder that loses two in a row stops by its own clock before the store lets the lease go |
| `handover_wait_seconds` | how long a node that no longer holds the lease lets its runs in flight finish before it cuts them |
| `service_leave_seconds` | the same for its services: how long one that was asked to stop may go on answering what it holds. 120 is as long as dbabrain.dev waits for an answer, so no call is cut; `upgrade-config` writes 5 into a block that leaves it out, what the daemon gave until 2.9 |
| `held_runs_again_seconds` | how often the jobs held by a node that stopped reporting are named on Telegram again, while they are held (2.10.0). The one field a block may leave out: they are named once then. `upgrade-config` (`held-runs`) writes 900. A version before 2.10 refuses the field: the code first |

Both nodes of an estate state the same four: a node reads its own, and two nodes that disagree
judge each other by different numbers.

**How it holds, and where such a design usually fails:**

- **One statement decides.** Taking and renewing is one conditional `UPDATE` of the one row of
  `scheduler_lease`: it lands when the lease is this node's already, has ended, or was handed to
  this node. Two nodes asking at once are two UPDATEs of one row; the second finds its `WHERE` no
  longer true. A store with no row yet is given one that nobody holds.
- **The store's clock is the only clock that dates a lease**, and each node believes its own lease
  by a clock that does not step. The worker's wall clock is set back about a minute a day; no
  node's wall clock is compared with anything. A holder counts `lease_seconds - renew_seconds` on
  `time.monotonic()` from the moment *before* its renewal was sent, and then stops starting runs -
  a whole renewal before the store lets anyone take the lease.
- **The window between "I hold the lease" and "the run exists" is closed, not narrowed.** A holder
  frozen for two minutes after its check wakes up believing a lease the other node took long ago.
  So a run's row is written only while the lease names this node and number, **and the lease is
  read again after the row is committed**: a lease that still names them then was not taken before
  the row existed, and whoever takes it next reads that row in every pass it starts. A lease that
  moved in between closes the row as *Not started* - by UPDATE; no run row is ever deleted - and
  the child that was spawned for it is stopped. The lease's **number** rises each time the holder
  changes and travels to every child (`DBABRAIN_SCHEDULER_LEASE`), so a backup entry or a SQL task
  target claimed by a child of an old term is refused by the store the same way.
- **A lost lease is not proof that the node's runs ended.** A node cut off from the store loses
  the lease while its backup still writes. So **another node's open run is never closed from
  here** - no age, no timeout plus an hour, not the SQL tasks' rule of closing at the timeout - and
  the entry it holds is not started a second time. It is closed by the node that owns it (its daemon when it starts again, or while it
  stands by: `run_claim.ended_verdict`, its own pid proven gone), or by a person's word:
  `db.cli scheduler-node-gone` (docs/01). The lease holder says once, on Telegram, which runs of a
  silent node are open and that command.
- **Services leave with the lease, the store answering or not.** A command with `timeout: 0` that
  runs on the holder only - the link to dbabrain.dev - is asked to stop (SIGTERM, to the program alone) the moment
  this node's own view of the lease ends, also when the store does not answer: cut off from the
  store is exactly when the other node takes over. It takes nothing new, finishes what it holds and
  ends; past `service_leave_seconds` (which it is handed in `DBABRAIN_APP_LEAVE_SECONDS`) the daemon ends it with
  all it started. The daemon's passes go on meanwhile, and its row stays open until it has ended. On Windows a process
  cannot be asked: it is ended at once. A daemon that stops itself gives it the five seconds every process has, and ends
  what it started with it. Anything else in flight may finish, for
  `handover_wait_seconds`; then it is stopped and its row closed as `timeout`, the word after which
  the schedule starts it again - on the node that holds the lease.

**Where each command runs** is stated on the command: two required fields of every record of
`app_commands.json`, `true` or `false`, and a record that leaves one out is not scheduled (the
daemon says which field, once, in the log and on Telegram).

| Field | `true` means |
| --- | --- |
| `on_standby` | every node runs it, each by its own last run - not only the lease holder |
| `beside_another_node` | the holder may start it while a run of it is still open on another node that is reporting (a hand-over's drain) |

| Shipped command | `on_standby` | `beside_another_node` | Why |
| --- | :-: | :-: | --- |
| `APP-WEBHOST` | true | false | each node serves its own console and report pages; its first page says which node schedules |
| `APP-SQL_TASKS` | false | true | a pass claims each task's target in the store under the lease's number: the claim, not the pass, is what must not double |
| `APP-BACKUP-RESTORE` | false | true | the same, per backup / restore / offload entry |
| `APP-METRICS` | false | true | a batch is claimed in the store (2.10, [04](04_metrics_engine.md)), so a pass of the new node skips what the old one is still collecting and collects the rest at once. `false` until 2.10, and right wherever one of the two nodes is older: name `upgrade-config`'s step `metrics-beside` once both run 2.10 |
| `APP-REPORTS-CREATE` | false | false | the same for a report - and a report sent twice is two Telegram messages |
| `APP-TELEGRAM` | false | false | one poller of the bot: Telegram answers a second with 409 |
| `APP-TELEGRAM-AI` | false | false | one answer to a question |
| `APP-SLA-VALIDATE`, `APP-CONTROL` | false | false | one pass at a time is what `sync` promised on one node |
| the link to dbabrain.dev, a node's own record (`mcp connect --wait-for-link`) | false | **true** | the new link takes the calls over and the old one only answers what it holds ([11](11_control_app.md)). `false` works too: the new node then waits for the old link's end, and calls wait or are refused meanwhile |
| a command the node made itself | false | false | written by `upgrade-config`; the placement that cannot start anything twice - the node may change it |

The shipped placements are stated once, in the shipped `app_commands.json` (`jobs/catalogue`), and
`upgrade-config` reads them from there: no table of them is in the code.

**What a node that stands by runs - and does not.** A standby is not a second worker: it starts
**no metric batch, no scan of SQL tasks or backups, no report build and no poller** of its own: a
standby that collected would double the load on the hosts it is there to protect.

| The daemon's loop, each pass | Lease holder | Standby |
| --- | :-: | :-: |
| collect its own finished children, write their rows | yes | yes |
| report to the store and renew / ask for the lease, once per `renew_seconds` | yes | yes |
| read `app_commands.json` and the newest run of each command | yes | yes |
| start a command with `on_standby: true` (`APP-WEBHOST`) | yes | yes |
| start every other due command | yes | **no** |
| the "Run now" queue (`app_command_requests`): sweep, claim, start | yes | **no** - the request waits in the store for the holder |
| the certificate watch: contact with dbabrain.dev, the warnings before a key ends | yes | **no** - it reads the gate and asks nobody |
| move old `job_runs` rows to `job_runs_history`, and old `sql_runs`, `sla_results`, `target_health` rows to their `_history` | yes | **no** |
| close **its own** open runs whose process is proven gone | by the apps' reapers | yes |
| sweep its own `runtime/output`, the sealed tree's backstop and sealer | yes | yes |

So a standby costs its host the daemon's loop - each pass reads `app_commands.json`, the newest run
of each command and the gate, as the holder's does - two small UPDATEs and a handful of reads every
`renew_seconds` (its report, its ask for the lease; the lease, the nodes, the open runs), and the
console.

**A command's process may go on by itself.** The daemon tells each child which command it is a run of
(`DBABRAIN_APP_COMMAND_ID`) beside its timeout and its lease. A collect process uses it to begin another
pass where the daemon would have started another process - never where the daemon would not: the switch,
the role, the hours, `repeat_interval`, the lease and a waiting *Run now* are asked again before each one
([04](./04_metrics_engine.md#one-collect-process-goes-on-from-pass-to-pass-28)).

**Two daemons that must not both report** are refused at their start (`LeaseKeeper.start`):

- **One `runtime/` folder for two daemons** - two containers that mount the same folder, or a tool
  root copied whole - is one `runtime/node_identity`: each would read the other's runs as "left by
  an earlier host of this node" and close them. The second daemon finds its identity being
  reported, looks again a `renew_seconds` later, and refuses, naming the file both read. (A daemon
  that died without a word costs its successor a wait of `lease_seconds` at its start - the one age
  a node's sign of life may have anywhere; one that stopped cleanly costs nothing.) A daemon that finds its
  identity reported by another one later, while it runs, stops with the same words.
- **Two nodes under one host name** - two containers given the same `hostname:` - would look each
  other's pids up in the wrong process table. Refused, naming both. A claim's node is read before
  its host and pid, so even then no pid is judged across two nodes.

**A daemon from before 2.7 does not look at the lease.** A node that knows the lease does not take
it while such a daemon has started a run on the store within the last `lease_seconds` from another
host (seen by a daemon's run row without a lease number), and says once which host it waits for.
That guard is a backstop for a mistake, not a way to run two versions side by side: see
"The first upgrade to a version with the lease" in [11_control_app.md](11_control_app.md).

`dbabrain daemon --once` is a pass, not a node's daemon: it takes a free lease for the length of
the pass, never reports as a node and never ends a lease - beside a running holder it starts only
what every node runs.

**What is not covered**:
a store outage longer than `lease_seconds - renew_seconds` stops the holder's services even on one
node (they start again with the store); a daemon that is frozen cannot stop its services until it
thaws - the store still refuses every run it then tries to start; report pages are files:
nodes behind one proxy state one shared `reports_dir`, others serve what they last built until their next build; a metric batch and a report are claimed by a file on their node, which
is why those two commands wait for another node's run instead of starting beside it.


## Package / Files

- `dbabrain/jobs/` (`sealed_node.py`: a sealed worker's tree opened into memory, 2.0.0;
  `scheduler_lease.py`: the daemon's keeper of the scheduler lease - `LeaseKeeper`: `start` / `tick` /
  `plan` / `runs_to_stop` / `stop`)
- `data/app_commands.json`
- `config.json`
- `logs/jobs.log`
- `logs/jobs_runtime.log`

## Runtime Tables

- Reads `job_runs` to find the latest row for each `job_code`/`app_command_id`.
- Writes `job_runs` when each app command starts and when it finishes, errors, or times out.
- Reads and writes `scheduler_lease` (who schedules) and `scheduler_nodes` (which daemons report).

## Config Files

`data/app_commands.json` is the source of truth. Every field in the record is required — all 16 fields must be stated on each record: `node_role`, `sort_order`, `app_command_id`, `app_code`, `app_name`, `display_name`, `log_scope`, `working_dir`, `command_text`, `active`, `run_mode`, `max_parallel`, `on_standby`, `beside_another_node`, `time_window`, and `note`. The two before `time_window` say where the command runs on an estate of two nodes - "Two nodes, one scheduler" above.

`time_window.repeat_interval` and `time_window.timeout` are in seconds by default. `repeat_interval` is measured from the previous run's `started_at`, not from `finished_at` — and that is true of **every** app that carries a `time_window`, not only this one: the rule, the anchor column and the explanation all live in `dbabrain/lib/time_window.py` (`due_from_row`, `run_anchor`, `explain_due`), and [`configuration.md` §5](./configuration.md) is the field reference. For example, if an app has `repeat_interval: 10` and the previous run started at `00:00:00` then finished at `00:00:09`, the app becomes due again at `00:00:10` — at `00:00:09.5` in fact, because a run may start up to `min(interval × 5%, 30s)` early so a scan boundary does not cost a whole cycle. If that same `app_command_id` is still running when it becomes due, the daemon skips it until the running process exits or times out. Date/time bounds use `from_*` and `to_*` names, for example `from_day`, `to_day`, `from_hour`, and `to_hour`.

**Special `0` values (shared convention).** `repeat_interval`, `retry_interval`, and `timeout` accept `0`, which is interpreted consistently everywhere a `time_window` drives scheduling — app commands (`job_due`), SQL tasks, metrics, and reports (all via `dbabrain/lib/time_window.py`):

- `repeat_interval: 0` — **run once**: due only when it has never run yet; it is *not* repeated after a successful run (a failed run is still retried after `retry_interval`, and a stale `running` row is recovered). This is the careful fix for the old "repeat every 0 seconds" trap.
- `timeout: 0` — **no timeout-kill**: the daemon never terminates the process for running too long. Use this for long-running services.
- `retry_interval: 0` — **retry/restart immediately** once the previous run has exited.

A run's length and its timeout are measured by the monotonic clock (`RunningAppCommand.started_monotonic`), never
by the wall clock, and the store writes a length below 0 as 0: a wall clock can step back (a virtual machine's is
set to its host's), and a run straddling the step would end "before it started".

A long-running service (e.g. `APP-WEBHOST`, the report web host) combines all three: `repeat_interval: 0` (started once), `timeout: 0` (never killed while serving), `retry_interval: 0` (restarted at once if it dies). Leave the `from_*`/`to_*` date-time bounds `null` for such services — do **not** set them to `0` (e.g. `to_hour: 0` would only open the window at midnight).

The shipped commands and their `run_mode`:
- `APP-METRICS` (`run_mode: "async"`, `max_parallel: 4`): runs each server/category batch independently;
- `APP-SQL_TASKS` (`run_mode: "async"`, `max_parallel: 4`): long tasks do not block other due tasks;
- `APP-BACKUP-RESTORE` (`run_mode: "async"`, `max_parallel: 4`): restores do not block subsequent backups;
- `APP-CONTROL` (`run_mode: "sync"`, `max_parallel: 1`);
- `APP-REPORTS-CREATE` (`run_mode: "async"`, `max_parallel: 3`, 2.2): a pass claims each report, so a page build does not hold the alerts (docs/06);
- `APP-SLA-VALIDATE` (`run_mode: "sync"`, `max_parallel: 1`);
- `APP-TELEGRAM` (`run_mode: "sync"`, `max_parallel: 1`);
- `APP-TELEGRAM-AI` (`run_mode: "sync"`, `max_parallel: 1`): the assistant's answers;
- `APP-WEBHOST` (`run_mode: "sync"`, `max_parallel: 1`).

The inventory was an app command of its own (`APP-REPORTS-INVENTORY-WORKFLOW`) until 0.22.0; it is a report now - `rp_inventory_health` in `reports_config.json`, built by `APP-REPORTS-CREATE`'s pass - and `upgrade-config` moves an older node's app command there, keeping its schedule.

## Data Flow

`data/app_commands.json` -> active command filter -> local `time_window` check -> its runs in flight against its `run_mode` -> the gate -> latest `job_runs.started_at` interval check -> subprocess start with `DBABRAIN_LOG_SCOPE` and, for a command with a timeout, `DBABRAIN_APP_TIMEOUT_SECONDS` in its environment -> runtime log files -> final `job_runs` update.

The `time_window` check uses the **configured timezone** (`config.json` → `timezone`), so `from_hour: 1` means 01:00 in that zone on every node regardless of the host clock. `job_runs` timestamps are stored in **UTC (+00)** and are unaffected by it — see "Timezone convention" in [`docs/13_common.md`](./13_common.md).

## The scan interval is a floor under every schedule

The daemon wakes every `--delay-seconds` (**1** by default, and the minimum the code accepts),
reads `data/app_commands.json` and asks each command whether it is due. A command's own
`repeat_interval` is therefore only ever checked that often, and its tasks' intervals only when the
command runs — three clocks in a row, each a floor under the next:

| | Default | Decides |
| --- | :-: | --- |
| `--delay-seconds` | 1 s | how often any command is considered |
| `app_commands[].time_window.repeat_interval` | per command | how often that app is started |
| the app's own config (a SQL task's target, a backup job) | per entry | when the work actually runs |

Both of the outer two are one second for the four apps that are polled rather than scheduled —
`APP-TELEGRAM`, `APP-SQL_TASKS`, `APP-METRICS` and `APP-BACKUP-RESTORE` — so neither is ever the answer to "why did it run then". A
scan reads one JSON file and compares timestamps, and an app with nothing due exits immediately;
the cost of asking is far below the cost of an interval nobody can see in the config they are
reading.

## Started locked: the passphrase in a file (1.0.0)

A node that sets `DBABRAIN_UNLOCK_FILE` (a path on a tmpfs - the worker's compose file names
`/run/dbabrain/unlock`) is given its passphrase **after** it starts, never in its environment or on
its command line: Docker kept a container's environment in its configuration, in clear on the host's
disk. `dbabrain/jobs/unlock.py`:

- Before it opens the store the daemon waits - **locked**, running nothing - for the file. It reads
  it, **removes it whatever it held**, and keeps the passphrase only if it opens
  `data/encrypted_secret_text.json`; a wrong one is refused (`app.daemon.unlock_refused`) and it
  waits again. Then it holds it in its own memory - and with a broker socket named (below) nowhere
  else; without one its children inherit it as before.
- `<unlock file>.state` (JSON, no secret) says `locked` since when and why, `unlocked`, or
  `stopped`. It is how the master sees a locked node: a locked daemon cannot reach Telegram (the
  token is in the store).
- The master writes the file: `control unlock-worker` ([11](./11_control_app.md#the-worker-starts-locked-unlock-worker)).
  A restart or a reboot loses the passphrase by design, and the daemon waits again. It writes into
  a container only: a daemon run natively (Windows, no Docker) is started with `--key` /
  `DBABRAIN_SECRET_KEY` after each boot instead (2.2.0).
- Without `DBABRAIN_UNLOCK_FILE`, or with `DBABRAIN_SECRET_KEY` / `--key` already given, nothing
  changes: no wait.

## The secret broker: no child holds the passphrase (2.0.0)

A passphrase in the daemon's environment is in every child's too - the scheduled apps, the web console, the MCP
connector, every `common.cli` call they start - where `/proc/<pid>/environ` shows it to root and to anyone with
`docker exec`. A node whose environment names **`DBABRAIN_SECRET_SOCKET`** (the worker's compose file:
`/run/dbabrain/broker.sock`, written by `deploy-code`) runs a **secret broker** instead
(`dbabrain/jobs/secret_broker.py`):

- Once unlocked, the daemon keeps the passphrase in its memory only (`secret_text.hold_key`; a
  passphrase that came in the environment is taken out of it) and listens on the socket - `0600`,
  every peer checked by `SO_PEERCRED` to be the daemon's own user. A locked daemon has no socket:
  one a killed predecessor left is removed at start (only a socket - anything else at the path is
  reported, never removed); the socket goes when the daemon stops.
- A child's environment carries the socket's path and **no passphrase**, whatever the daemon was
  started with. In the child `secret_text.resolve_key()` answers a stand-in
  (`lib.secret_broker.BROKER_KEY`), and `encrypt_secret_text` / `decrypt_secret_text` hand an
  envelope to the daemon on seeing it - so the store, the certificate vault and the repository's age
  identity all open and seal as before. The key derivation refuses the stand-in: a store sealed with
  it would open nowhere.
- The broker answers `ping`, `decrypt` and `encrypt` - never the passphrase, and it opens no file. A
  child still sees what it opens; it can no longer see the one value that opens every copy.
- `docker exec` (`worker-run`, `worker-status`) finds the socket in the container's configuration;
  with the daemon unlocked the passphrase the master sends is dropped unused.
- An operator Python `input` script is not given the socket, as it is not given the passphrase.
- What it cannot close: root on the host reads the daemon's memory. A node without the
  variable - a master, which may run clear - works as before.

**In RAM while it runs, nowhere once it stops**. On Linux the daemon,
before it takes the passphrase, sets its core limit to 0 - its children inherit it - and marks
itself not dumpable (`jobs/memory_guard.py`, event `app.daemon.memory_guard`): a crash writes no
memory to a disk, and no process of its own user reads its memory or `/proc/<pid>/environ`. A swap
device in use is named at unlock (`app.daemon.swap_on`, a warning): paged-out memory outlives the
process, and turning swap off is the host's. **Off, never encrypted:** a host that frees memory
through an encrypted swap can lock up whole, so `unlock-worker` and the deploys refuse one
([11](./11_control_app.md#a-host-that-swaps-to-an-encrypted-device-is-refused-2100)). As the daemon stops it removes a
passphrase still waiting in the unlock file (`unlock.discard`), so none is left on the host's tmpfs.
A secret that has to be a file for a moment - an SMB login, a certificate pair on its way to a
target, an opened instance bundle - is written to a tmpfs (`lib/secret_temp.py`: a named
`DBABRAIN_SECRET_TMPDIR`, else `/dev/shm`), never to the container's layer on the host's disk.

## A sealed worker: its files in memory, sealed on disk (2.0.0)

A node whose environment names
`DBABRAIN_SEALED_TREE` keeps its tool root's files on disk only as the sealed tree
([13](./13_common.md#a-tool-roots-files-sealed-one-by-one-sealed-file-200)): `sealed/<path>.age`
for `config.json`, `data/`, `assets/`, `runtime/instance_bundles/` and `runtime/evidence/`, and the
secret store as it is - the passphrase already seals it. `data/`, `assets/`, those two `runtime/`
folders and `runtime/sealed_open/` (where `config.json` opens; its place is a link) are `tmpfs`
mounts (`jobs/sealed_node.py`). The rest of
`runtime/` stays on the host's disk: report pages, the certificate vault's own sealed files, SLA months, claims, `node_identity`.

1. **Before anything** the daemon refuses to start when any of them is not a `tmpfs` - a
   clear file would land on a disk - and puts the secret store where the unlock looks for it.
2. **It waits locked** for the passphrase (`control unlock-worker`), *then* takes the tree's
   identity from the store and opens every file to its place. `config.json` is read only after
   that: it is a link from the image's folder into `runtime/sealed_open/`, and a clear
   `config.json` on the container's layer is refused by name. Every reader is unchanged - a
   `data/*.json`, an `assets/tasks/*.py` run by path - the files only live in RAM.
3. **Every write goes through.** `lib.json_io.atomic_write_text` - the writer of the registrars,
   the bot, the secret store, the evidence files, the node identity - seals the file in its own
   call, so a registration is on disk sealed before its command answers - asked of the disk
   itself, the file and its name (2.10), so that a power cut in the next second does not take it;
   an instance export seals its folder as it ends. It needs only the manifest's public halves, so a child process
   seals without the passphrase or the broker. A link is written through to its target.
4. **A backstop each pass** (every 10 s at most) first opens what arrived in the tree - a file
   the master pushed, sealed for this node (`app.daemon.sealed_tree.arrived`, as a deploy without
   `--merge` does) - unless memory changed since the last pass: the write here then wins, is
   sealed and said (`kept`), so memory is never put back to what it held before. One that does not
   open for this node, or a secret store that is not yet whole JSON (an upload under way), is
   `refused` and memory keeps its copy. Content decides, not times: a tree file and a clear file
   are the same when their SHA-256 are, a file is unchanged only when its inode, mtime in ns and
   size are and it had been still for a second (mtime moves in ticks of milliseconds), and a file
   touched in the last 2 s waits for the next pass. Then it compares the clear files with what it
   last saw: one a writer changed around the shared writer is sealed then and said
   (`app.daemon.sealed_tree.sealed_late`, a warning - the writer is a bug to fix); one gone from
   memory is said (`gone_from_memory`) and stays sealed - a file leaves the tree only from the
   master. The daemon keeps the tree's identity in its memory for this, as it keeps the passphrase.
5. **A container that is not the daemon's** - `deploy-code`'s one-off `upgrade-config` - runs its
   command through `python -m dbabrain.jobs.sealed_node <command...>`: the tree opened into its own
   memory with the passphrase it was handed, the command run, what it wrote sealed, its exit code
   answered. The master's side is [11](./11_control_app.md#a-sealed-worker-from-the-master-seal-worker-200).

A restart or a reboot empties the memory: the container comes back locked, with nothing clear
anywhere. A worker with no tree says so at every start (`app.daemon.worker_unsealed`, a warning).
`tmpfs` pages can be swapped out like any memory: a host that swaps can carry clear files to its
disk, and that is the host's to turn off (as above).

**Report pages and archived logs, sealed in place**. They are too
big for memory, so they stay on the host's disk
sealed where they are ([13](./13_common.md#a-tool-roots-files-sealed-one-by-one-sealed-file-200)):
every pass (at most each 10 s) the daemon seals each file of `runtime/reports/` and each archived
day `logs/<name>_YYYYMMDD.log` that is clear and has been still for 2 s - streamed, at most 256 MB a
pass (`app.daemon.sealed_in_place.backlog` while a backlog is worked through, `.failed` for a file
that would not seal). A file seen sealed is skipped by its inode, mtime and size. The live
`<name>.log` stays clear: the web console tails it and a crash loses none of it. The web host opens
a sealed page in memory when it is asked for; every reader of a page or a log opens through
`lib.sealed_tree.read_opened`. The output of a restore started over MCP (`logs/mcp_restores/`) is sealed the
same way a day after its last line, and never while a process has it open (2.10). `runtime/output/` (a task's file, sent and done with) is a `tmpfs`,
added by `deploy-code` to a compose file sealed before it.

`runtime/sla/` (the closed months' availability, read by the SLA page) is sealed in place the same way;
`runtime/metric_claims/` (the collector's lock files, held by an open handle) is a `tmpfs`; and a sealed compose
file caps what Docker keeps of the container's output (`logging: json-file`, `max-size` 10m, `max-file` 1) -
uncapped, every day's daemon lines stay in clear under `/var/lib/docker` for the container's life. `deploy-code`
adds the tmpfs and the cap to a compose file sealed before; a `logging:` already there is left as it is.

## The gate: what starts without the node's certificate, and the warnings (2.3)

Reports, backup / restore, SRE, the MCP tools that change something and the assistant need the node's
**registration certificate** (2.3) -
whatever dbabrain key the node holds. The node's admin gets it with `dbabrain mcp register`
([16](./16_mcp_app.md#the-certificate-opens-the-premium-features)) once the node is linked, and
**again before each certificate's term ends - 14 days at most** (dbabrain.dev's policy; nothing renews it by itself).
The **dbabrain key** (free, `dbabrain key-request`, [13](./13_common.md#a-dbabrain-key-key-request-key-renew-key-status-100))
now decides only the link to dbabrain.dev - `dbabrain mcp connect` and the scheduled `mcp connect --wait-for-link` -
since a node is linked before it can register. Metrics, SLA, SQL tasks, the console, the MCP tools that only read
and everything else need neither - **the metric alerts are reports, and need the certificate** (2.3). The rules are `lib.node_registration`'s (the
certificate) and `lib.dbabrain_key`'s (the link); `db.node_certificate` reads what they decide from; the daemon asks
them once a scan:

- **What the certificate must be** (`lib.node_registration.certificate_standing`): signed by dbabrain.dev, for this
  node's node_id (the store's, shared by the master and the worker) and the node token it holds now (a relink makes
  it another token's), before its `valid_until`, its admin the account the node is linked for **and** an active
  admin user of the store (`level` at the tool table's `admin_level`, `active`) - **and confirmed by dbabrain.dev
  within N seconds**: the node keeps dbabrain.dev's signed `GET /node/status` answer (`dbbs1`), and it must be about
  **this** certificate (its `cert_id`), say `active`, and have been signed no more than N seconds ago. N is
  dbabrain.dev's, signed into the certificate (`contact_seconds`; a new N comes in a new certificate, `dbabrain mcp register`); a certificate without it, or with one that is not a whole number of seconds,
  1 or more, is invalid, naming `dbabrain mcp register`. Since 2.3 all of it - the node token, the linked account,
  dbabrain.dev's server record, the certificate and the signed status - is **one row of the runtime store** (`mcp_node_registration`, sealed with the store's passphrase, beside the
  node_id; `db.node_certificate`), never refs of the secret file - so the master and the worker read the same, and a
  deploy carries nothing ([01](./01_runtime_store.md), [16](./16_mcp_app.md#the-certificate-opens-the-premium-features)). Each failure is refused naming why - absent, expired at a moment, another node or token, the admin not
  active, revoked, superseded, a state this release does not know, no signed answer, an answer older than N, no N in
  the certificate - and `dbabrain mcp register`. There is no grace and no carve-out.
- **The gate** (`jobs/key_gate.py`): a due command whose module needs a feature
  (`lib.dbabrain_key.COMMAND_FEATURES`) is not started while the certificate (the key, for `mcp connect`) does not
  allow it - logged `app.daemon.command.skip_key` with `reason=node_certificate` (`reason=dbabrain_key` for the link), like a closed window, and said on Telegram **once per process**
  per reason - only what it refuses; the certificate's end, coming or come, is the watch's. A run a person requested
  is refused as a scheduled one is (a restore included) and closed with the reason, not put back. **A gate that
  cannot be built** (the store or the node's facts unreadable) is `KeyGate.unreadable(why)`: it refuses every
  gated command with that why - until 2.3 it was None, and None started everything. A run by hand asks the same door
  (`db.node_certificate.gate_here`): refused, it says why and exits 3, on a node that was never registered too (0 until 2.11).
- **The metric alerts wait with the other reports** (2.3): `rp_metric_hourly_warning` and
  `rp_metric_hourly_critical` are scheduled reports run by `reports run-scheduled`, and that command needs the
  certificate as every report does.
- **The watch** (`jobs/key_watch.py`): **every N/4 seconds** (N stated; nothing is asked while it is not) dbabrain.dev
  is asked (`db.node_certificate.keep_status_on` - `GET /node/status` with the node token, at the address of the
  node's server record, verified on every read; its signed answer kept in the node's row when the signature is
  dbabrain.dev's and it is about this node token - stored, read back, compared). No record, or one that does not
  hold, asks nothing and names `dbabrain mcp connect --relink` - never a default address (2.3). A check
  that fails keeps nothing - a 503 with no `signed` field included - and **is never "the last answer"**: the kept
  signed status ages out N seconds after dbabrain.dev made it, and the features stop, said. Four tries fit in each
  window, so one lost try does not stop them. The admin is warned on Telegram **once a day inside
  `certificate_warn_days`** of `data/mcp_tools.json` before `valid_until` (WARNING, CRITICAL on the last day; nothing
  before the window), and CRITICAL every day once it no longer holds (new reports, backups and restores have stopped,
  a restore you ask for included). A `certificate_warn_days` that cannot be read is said CRITICAL once a day, naming
  the file - never the shipped file's days in its place. No certificate at all is not repeated: a metrics-only install
  is a correct one. What was said and when dbabrain.dev was last tried are kept in
  `runtime/node_certificate_said.json`, so a restart does not say a day twice; a record that cannot be read is moved
  aside whole (`.unreadable-<moment>`) and that is said CRITICAL - never read as "nothing said" (2.3) - and one that
  cannot even be moved aside stops the gate, naming it. The dbabrain key's own term is said by
  `dbabrain key-status`.

## How to Run

Run forever with a 1-second scan interval:

```powershell
# python -m dbabrain.jobs.cli [daemon|status] is an equivalent alias (uniform <app>.cli convention)
python -m dbabrain.jobs.daemon --config config.json --delay-seconds 1
```

Run one scan and wait for started commands to finish:

```powershell
python -m dbabrain.jobs.daemon --config config.json --once
```

**`--once` waits for the jobs it started, and does not start a service.** A command with
`timeout: 0` is a long-running service (`AppCommand.timeout_disabled`) — `APP-WEBHOST` serves and
never completes by design — so a single pass skips it and logs
`app.daemon.command.skip_service reason=long_running_service_not_run_by_once`. Every shipped command is
active, and on a fresh
`dbabrain init` root one `--once` pass finishes every job `status=done` in a few seconds —
`tests/jobs/test_every_app_command_runs_on_an_unconfigured_install.py` holds it to that. A service is
proved by starting the daemon normally, not by `--once`.

**Keep it up: `--print-service`.** It prints what the host's service manager needs - a systemd unit on Linux, a scheduled task on
Windows, or the one named (`systemd`, `task`) - with this node's folder, interpreter and account in it, and on stderr how to put it in
place. It starts and writes nothing, and the passphrase is in neither: the steps ask for it.

```bash
dbabrain daemon --print-service > dbabrain.service
```

- The unit: `Restart=always`, and a stop ends the web host and the runs it started too (`KillMode=control-group`). The passphrase is in
  `/etc/dbabrain/secret.env`, which root alone reads.
- The task: no time limit (Windows ends a task after 72 hours unless it says so), one at a time, started at boot and looked at every five
  minutes - Task Scheduler's own *restart on failure* looks at no exit code. The passphrase is in the account's environment.

Both were run on 2026-12-28 with a made-up daemon that was killed or ended with an error: started again within twelve seconds and
within the minute the trial had set.

Use a different data directory:

```powershell
python -m dbabrain.jobs.daemon --config config.json --data-dir data --once
```

## Useful Manual Queries

```sql
SELECT log_id, job_code, status, started_at, finished_at, duration_ms, error_text
FROM job_runs
WHERE job_code LIKE 'APP-%'
ORDER BY created_at DESC, log_id DESC
LIMIT 50;

SELECT job_code, max(created_at) AS latest_seen
FROM job_runs
GROUP BY job_code
ORDER BY latest_seen DESC;
```

## One at a time, or several: `run_mode`

An app command declares how the daemon calls it:

```json
{"app_command_id": "APP-SQL_TASKS", "run_mode": "async", "max_parallel": 4}
```

| `run_mode` | The daemon | The app |
| --- | --- | --- |
| `sync` | starts it only when no run of it is in flight | may assume it is alone |
| `async` | **starts it whenever it is due, in flight or not**, up to `max_parallel` | **must refuse its own duplicate work** |

**Why the field exists.** `APP-SQL_TASKS` is one app command that works through its due list in
order, so with one run at a time one slow task holds every other. `APP-BACKUP-RESTORE` and
`APP-METRICS` have the same shape. All three ship `async`.

**Why it is safe, and what makes it unsafe.** Running an app twice at once is only acceptable
because each *unit of work* takes an exclusive claim: a `running` row that a unique index will not
issue twice (`ux_sql_runs_claim` per task-and-target, `ux_job_runs_claim` per backup job, restore,
or `sync` app command). The second process is told the work is taken and moves to the next item. An
`async` app that does **not** claim its work runs the same thing twice: a SELECT taken before the
decision guards nothing.

**A claim covers the work in flight, not the work done.** The unique index holds only while a
row is `running`. A run lists what is due, then works through the list; an overlapping run 30 s
later takes what the first has not reached yet, and once it has **finished** such a job the claim has
nothing left to refuse. So a scheduled run asks again just before each claim, with one indexed probe per key,
whether another run has started this job since the list was read:
`store.job_run_started_since` for backups and restores (`backup_restore.schedule.taken_since`),
`store.sql_run_started_since` for SQL tasks. It skips the job if so. An explicit `--force` still
runs what it was asked to.

**`max_parallel` is a brake, not a tuning knob.** `APP-SQL_TASKS` is due every second; uncapped,
`async` would start a process per second for as long as the first one runs.

It is still the number of tasks that can run at once, because each run works through its list one
task at a time. Nine SQL tasks of 10, 5 and 1 minutes, all due again 10 s after they start:

| `max_parallel` | At once | A 1-minute task waited between runs | Longest single run of the app |
| --- | --- | --- | --- |
| 4 (shipped) | 4 | up to 848 s | 966 s: it chained a 10- and a 5-minute task |
| 10 | 9, one per task | 0-5 s | one task |

Raise it to the number of long tasks that must not wait behind each other, and no higher: each run
is a process with a database session. Keep the app's `timeout` above the longest chain a run can
take, because the daemon's kill at the timeout leaves the statement running on the server
([05](05_sql_task_runner.md), *Stale running rows*). `app-command-set` changes it on a running node;
the daemon reads it at its next pass.

A `sync` command still claims its own id, so a second daemon on the host — or a child that outlived
its daemon — cannot start a duplicate either. An `async` command claims nothing, because being
called again while one is running is the whole point of it.

## A timeout and a stop end the whole tree (0.26.0)

An app command runs through a shell (`shell=True`), so stopping only the shell would leave the app under it, with
its `common.cli` children, working after its run is closed and its claim released. Each app
command starts as the head of a process tree of its own (`lib.process_liveness.own_group_kwargs`:
a session on POSIX, a process group on Windows), and a timeout, a refused claim and a daemon stop all
end the tree (`stop_process_tree`) - a tree the daemon can prove is its own: the head's start time
is read right after launch, only for a process whose parent is the daemon, and a PID that no longer
carries it is never walked. A stopping daemon stops its children **before** it closes their
rows as interrupted, so the next daemon does not start a duplicate beside a survivor. At start-up a `running` row of an app
command that was removed from `app_commands.json` is closed (`app_command_removed`) - rows other apps write into
`job_runs` are left to them.

## Result files are swept by age (0.26.0)

Query results, xlsx exports and config exports land under `<runtime_dir>/output`, business data no one reads twice.
The daemon deletes files there older than `output_retention_days` (`config.json`, default 7; `0`
keeps them), once an hour, after scheduling, by age only. Nothing outside that folder is touched, and
a failed sweep is swallowed like the `job_runs` one.

## Stale RUNNING Job Recovery

When the daemon process is killed or crashes while a child subprocess is active, the corresponding `job_runs` row can be left in `status = 'running'` indefinitely. The daemon handles this in two ways:

**Startup recovery** — `recover_stale_running_jobs` runs once at daemon startup, over **every** `job_runs` row still `running`, not only the newest of each command. A daemon that has just started owns no children, so a row this host left is closed at once - as `timeout`, with a `finished_at`, so the command is due again on the next scan - whatever its age, unless its recorded pid is still alive (a child that outlived its daemon). Another host's row waits for its timeout plus the grace, and another node's is never closed from here (the table below).

**It closes only this node's rows** (0.27.0). A row of a command whose `node_role` this daemon does not run is skipped; a row's owner is read with its `host_name` column as well as its claim, so a row an older build wrote is another host's when that column says so, not "pid gone"; a service (timeout 0) is closed only when the verdict allows it - left by this host with no live pid - and another host's service is never reaped on age: a daemon started on a master against its worker's store must not close the worker's live web host.

**Per-scan detection** — a newest row still `running` blocks a `sync` command only within its timeout; past it the command is due again (`app_command_is_due`). A row of this host still holds its claim, so the store refuses the new run until that row is closed; another host's does not, and stays in the table as it is.

**A row whose process is still alive is not reaped on age**: closing it would start a second copy on top of the
first. Every `running` row records the pid and host that own it, and the reaper asks whether that process is
still there (`dbabrain/lib/run_claim.py`):

| The row | Answer |
| --- | --- |
| this host, pid alive | **held**, however old it is |
| this host, pid gone | **freed at once** — a dead process will not come back |
| **this node under a host name it no longer has** | **freed at once** — a container recreated without a pinned `hostname` (0.26.0) |
| **another node** (its claim names a node identity that is not this one) | **never freed from here** - that node closes it, or `db.cli scheduler-node-gone` does on a person's word; read before the host and the pid, so two containers on one host never judge each other's pids |
| another host, and the claim names no node (a run started by hand, or by an older build) | **freed only after its timeout plus an hour**, because this host cannot check that one's processes |
| no pid recorded (written by an older build) | age alone, exactly as before |

Closing the row is what releases its claim, so "is it stale?" and "may another run start?" are the
same question and are now answered in one place.

**For a SQL task the first row of that table ends at the timeout (0.26.0).** An app command is
stopped at its timeout by the daemon, so its row never outlives it by much. A SQL task has no such
bound, so its reaper asks `reap_verdict(at_timeout=True)`: a row past its timeout is closed as an *error by timeout*
whoever owns it, and the owner is stopped first, so no second copy starts on top of the first -
`docs/05_sql_task_runner.md`, *A run past its timeout is over*. Every claim records when its
process started (`claim_started`) for that: the process stopped is the one that claimed, never
whoever holds the pid now. Restores and app commands are judged by the table as it stands.

**A node is not its host name (0.26.0).** A container whose compose file pins no `hostname` comes up
under a new one on every recreate, and its predecessor's open rows would read as "another host's".
So the tool root has an identity of its own, `runtime/node_identity` - a
random id written once, kept on the host across a recreate, never in a config bundle
(`dbabrain/lib/node_identity.py`). The daemon reads it at start and hands it to every child in
`DBABRAIN_NODE_IDENTITY`; each claim records it as `claim_node`. A row carrying this node's identity
under a different host name is freed at once, **without asking about its pid** - the new
container's pids start from 1 again, and the old number may be alive there as something else. A
process started by hand has no identity, and its rows and reaps are judged exactly as before.

**And the other direction — a run that is genuinely still going blocks the next one of a `sync` command,
across a restart.** The `running` row is tested *before* the repeat interval, because almost every command
repeats far more often than its worst case takes.

## Common Issues

- A command is not starting: check `active` and `time_window.repeat_interval` plus `from_*`/`to_*` bounds.
- A command is skipped as already running: a `sync` command has one run at a time, an `async` one up to `max_parallel` (`reason=at_max_parallel`).
- A command that cannot be started at all (a `working_dir` that is not there) is a run row `error`, *start failed: ...*; it is tried again after its `retry_interval`, and the commands after it are not held.
- A command starts again soon after finishing: `repeat_interval` is counted from the last `started_at`. A run that lasts most of its interval may be due shortly after it exits.
- A command is not starting and nothing says why: the `app.daemon.command.not_due` log line carries `reason=` and `next_retry_at=`, both taken from the verdict that made the decision. The same answer without the daemon is `python -m dbabrain.common.cli due-check '<json>'`.
- A command exits with `error`: inspect `metadata_json`, `error_text`, and the matching `{log_scope}_runtime.log`.
- A command times out: increase `time_window.timeout` only after checking whether the child app is stuck.
- **The store goes away for a moment**: a failure the store classifies as transient — the PostgreSQL SQLSTATEs `08xxx` (connection), `57P01`–`57P03` (shutting down / starting up), `53300` (too many connections), `53000`/`53100`/`53200` (the store out of disk or memory), plus a socket that never reached the server (pg8000's *Can't create a connection to host …* among them: the one sentence it raises for every refused or timed-out connect) — is waited out rather than raised, 2 s then 4, 8, 16 and 30, for at most **6 hours per outage**: long enough for a person to free a full disk. Every wait is logged as `app.daemon.store_outage` with the code and the budget left, so the gap in `job_runs` carries its own explanation. Past the budget, or for any other error - a wrong password, a database that is not there - the daemon exits at once. The rule is `dbabrain/lib/store_outage.py`; SQLite's `database is locked` keeps its own backoff beside it.
- A command appears stuck in `running` after a daemon restart: `recover_stale_running_jobs` should resolve this at next startup. If the row is still `running` after restart, check that the daemon started without error.
- **The daemon starts and runs nothing at all**, logging `app.daemon.nothing_scheduled`: every command is declared for a `node_role` this process does not have. A process that was not told otherwise is `master`, and an estate exported from a worker declares `worker` on all of them. Set `DBABRAIN_NODE_ROLE=worker` on the process, or `node_role: "all"` in `data/app_commands.json`. This is the first thing to check on a machine that has just imported an estate — see [`docs/configuration.md` §9](./configuration.md#9-moving-a-whole-estate-to-another-machine).

## Config Priority

The daemon resolves its config file using this chain:

1. `--config <path>` CLI argument.
2. `DBABRAIN_JOBS_CONFIG` environment variable.
3. `config.jobs.json` next to `config.json`, or in the current working directory.
4. `config.json` shared fallback.

The selected source is printed to stderr on startup.

App-specific config file: `config.jobs.json`

## Standalone Mode vs Full-Suite Mode

**Full-suite mode** (default): the daemon reads `config.json` and `data/app_commands.json` alongside all other apps. Subprocesses inherit the same working directory and resolve their own configs independently.

**Standalone mode**: copy `config.jobs.json` and `data/app_commands.json` into the folder the daemon is started from (`config.jobs.json` is looked up next to `config.json`, then in the working directory - `dbabrain/lib/config.py`). Set `log_dir` and `runtime_dir` to local absolute paths and point the store at a local file (`sqlite_path` is still the natural setting for a standalone layout, which has no shared server). The daemon spawns child processes by `command_text`; each child must also be able to resolve its own config independently.

Required config keys: `log_dir`, `runtime_dir`, plus a resolvable runtime store (`store_config_file`, an inline `store` block, or `sqlite_path`).

## `working_dir` and the `tools/dbabrain` alias

Every entry in `app_commands.json` carries `"working_dir": "tools/dbabrain"`. That is **not** a
folder in this repository — `dbabrain` is a standalone repository with `dbabrain/`, `data/`, and
`assets/` at its root. The daemon treats the exact string `tools/dbabrain` as a **logical alias
for the tool root** and resolves it to `TOOL_ROOT`, wherever the project physically lives
(`resolve_working_dir` in `dbabrain/jobs/daemon.py`):

| Where it runs | `tools/dbabrain` resolves to |
| --- | --- |
| Local checkout on the master | the repository root (e.g. `D:\Projects\dbabrain`) |
| the container on the worker | `/app/tools/dbabrain` (the image's fixed layout) |

This is why the same `app_commands.json` is deployed to both sides unchanged. Any other
relative `working_dir` is tried against `REPO_ROOT`, `TOOL_ROOT`, then `data_dir`, and must
exist; absolute paths are used as-is.

A `command_text` that begins with a bare `python` or `python3` runs under **the interpreter the daemon runs
under**, not whatever `PATH` holds; one that names an interpreter by its path is left as written.

## Optional Integrations

The daemon spawns all other apps as subprocesses. If a child app binary or config is missing, the scheduled command records an `error` in `job_runs` and the daemon continues running. No other sub-app crashes as a result.

## Running Outside the Repository

- `--data-dir` controls where `app_commands.json` is loaded from. Pass it explicitly when running outside the repo.
- `working_dir` entries in `app_commands.json` are resolved relative to `REPO_ROOT`, `TOOL_ROOT`, or `data_dir`. Use absolute paths in `working_dir` when the tool root is not where the commands' files are.


## Stale run recovery, and what is worth waking someone for

*Stale RUNNING Job Recovery* above says which rows a start closes. Two rules on what it does with them:

1. **A long-running service (`timeout == 0`, `timeout_disabled`) is closed too — quietly.** Its row
   being open at startup is expected, not a crash. It is closed as `timeout` specifically, because
   `job_due` only restarts a run-once entry from an error status; any other status reads as
   "finished, never repeat" and `APP-WEBHOST` would never come back up.
2. **Alert on recent crashes only, and once.** Rows older than
   `STALE_RECOVERY_ALERT_MAX_AGE_SECONDS` (24h) are reconciled silently and counted; the rest
   produce **one** message listing up to 10 of them. A daemon told to stop (SIGTERM, Ctrl-C) closes its own rows
   first, so an open row at startup is a crash.

A failed run also records **why**: `error_text` carries the exit code plus the tail of the child's
stderr (falling back to stdout), bounded by `FAILED_RUN_ERROR_TEXT_CHARS`.
