# 11. Control App & Docker Deployment

The **control** app (`dbabrain/control/`) holds the master-side operations that drive a
master-worker deployment: build and deploy the worker image, bump the version, and orchestrate the
worker. It follows the same layout as every other app — a self-contained package with a CLI
(`python -m dbabrain.control.cli`).

> **You do not need this app to run the toolkit.** A single-machine install runs the scheduler
> locally and never builds an image. Control exists for the deployment where configuration is
> edited on one machine — the **master** — and the scheduled apps run on another, close to the
> databases — the **worker**. Which role a process plays is declared per node by
> `DBABRAIN_NODE_ROLE`, so a configuration file copied between machines can never mislabel one.

> ### ⚠ Scope decision — control is a *control plane*, not a report producer
>
> **Target architecture:** `dbabrain.control` is **only** the cluster control/CI plane —
> things that *operate* the master and worker nodes:
>
> - **deploy** (build image → copy bundle → start/restart the worker daemon),
> - **build / CI-CD** (`build-image`, version bump, image tagging),
> - **test / smoke-check** of a node, and other master⇄worker orchestration.
>
> **Report generation does NOT belong here.** Producing the inventory health overlay, the
> inventory summary, or the styled HTML/Markdown inventory report is the **reports app's**
> job (`dbabrain.reports.cli`), which already builds them locally on the worker from the
> metrics already collected into the runtime store — see [06_reports_app.md](06_reports_app.md). The worker-side,
> Store-local `inventory-workflow` (with `--beauty 1` for the HTML + Markdown report) is the
> supported path.
>
> **Current state:** `inventory-summary` and `inventory-workflow` left the control app in 0.24.0 -
> each did a job another command does (rules R43, the operator's choice): the summary is
> `common.cli inventory-summary`, the workflow the worker's `reports.cli inventory-workflow`, run
> from here with `worker-run`. `inventory-health` (the master→worker SSH fetch and merge into the
> master's canonical JSON) is still here and still legacy. **Do not add new report/rendering
> features to the control app**; add them to the reports app.

Previously the deploy/version scripts were standalone, under a scripts tree that no longer exists; they
were rewritten into this app so the master operations live in the same package as the rest of
dbabrain. Like the other apps it is decoupled: it invokes the reports app's
`build-inventory-health` command over SSH rather than importing it.

The control app is the **high-level interface**; the Docker deployment runbook in
[Part B](#part-b--docker-deployment-manual-mechanism) below documents the underlying
mechanism that `build-image` / `copy` / `start-daemon` / `deploy` automate. Use the control
app for day-to-day deploys; reach for the manual runbook when debugging or running a step by
hand.

---

## Part A — Control App (master-side operations)

### Cluster awareness

The worker host is read from `config.json`'s `worker` array, so most commands need only
`--user` (and a password prompt). Override with `--host`. The daemon runs only the
`app_commands.json` entries whose `node_role` matches its node — see
[03_app_command_daemon.md](03_app_command_daemon.md).

**`node_role` values in `app_commands.json`:** `master`, `worker`, or `all`.

- A **master** node runs entries with `node_role` = `master` or `all`.
- A **worker** node runs entries with `node_role` = `worker` or `all`.
- `all` (legacy aliases `both`/`any`/empty) runs on every node.

**How a node knows its own role — `DBABRAIN_NODE_ROLE` only.** Each node *declares* its role at
run time via the `DBABRAIN_NODE_ROLE` env, the same mechanism on both sides:

```bash
# worker (what deploy / start-daemon run: no passphrase - the daemon starts locked, unlock-worker hands it over)
docker compose run -e DBABRAIN_NODE_ROLE=worker -d --service-ports --name dbabrain dbabrain daemon
# master, run the identical way with the role flipped
docker compose run -e DBABRAIN_NODE_ROLE=master -d --service-ports --name dbabrain dbabrain daemon
```

There is **no host autodetection** and **no role baked into `config.json`** — a config copied
between nodes can never mislabel one. **Unset means `master`**: a single PC needs nothing, and a worker declares `worker` in its
compose file - the worker's does (`DBABRAIN_NODE_ROLE: worker`). A word that is neither is refused,
so a typo cannot turn a worker into the master. The Telegram processor reads the same rule; it
used to assume `worker` when unset. The `master`/`worker` arrays in
`config.json` are cluster-definition metadata (e.g. where the worker host lives for the
control app) — they do **not** decide this node's role. Each daemon tick logs the resolved
`node_role` and the count of active commands it will run.

**Which worker node a command acts on - `--node <node_id>`.** An estate may have two
worker nodes that are two containers on one host. `--node` names the `worker[]` entry: its host,
its SSH login, its container and its tool root. Without it the host decides, and a host that holds
two nodes decides nothing - the command is refused, naming them. See
[Two nodes: two containers on one host](#two-nodes-two-containers-on-one-host).

### Commands

| Command | What it does |
| --- | --- |
| `bump-version [--part patch\|minor\|major] [--set X.Y.Z] [--dry-run]` | Bump `dbabrain/lib/version.py` `__version__` (re-exported by `dbabrain/__init__.py`). MINOR and PATCH never pass 99: one more carries into the part before it (2.87.99 -> 2.88.00, 2.99.99 -> 3.00.00). |
| `request-types [--write]` | Say whether `lib/cli_types.py` and `transport/common_cli.pyi` are the reference rendered (exit 1 when stale); `--write` renders them again. Master-side tooling, run where the source is; it reads the packaged copy of the reference. |
| `build-image [--platform] [--no-cache] [--skip-build]` | Build `dbabrain:<version>` + `dbabrain:latest` and assemble the deploy bundle locally. |
| `copy [--host --user --password --remote-dir]` | Upload the bundle to the worker (small files as one tar, the image tar on its own, each hash-checked) (overwrites config/data/assets/image; keeps `logs/` and `runtime/dbabrain.sqlite`). The bundle also carries the canonical `data/database-inventory.json` (the master's copy, where static blocks like `sqlserver_resources`/`deployment` are edited) into the worker's `runtime/reports/database-inventory.json` — the worker-side canonical the reports app merges health into. Health blocks are rebuilt from the runtime store on the next `inventory-workflow` run, so the overwrite loses nothing durable. After the upload it also **moves aside any top-level directory under `data/` or `assets/` that the bundle no longer carries** — see [Directories the bundle owns](#directories-the-bundle-owns). |
| `start-daemon [... --key-base64/--key --container --node-role]` | `docker load`, replace the container, start the daemon with `DBABRAIN_NODE_ROLE` (default `worker`), set `restart=unless-stopped`, hand the new daemon its passphrase (`unlock-worker`), verify the version, then **`worker-prune`** (see below). |
| `deploy [... all of the above ...] [--merge]` | `build-image` → `copy` → `start-daemon` in one shot. **Master → worker**: the master's `data/` and `assets/` overwrite the worker's, so anything registered through the bot since the last deploy is deleted. `--merge` prepends **merge worker secrets** → **merge worker config** → pull `*.sql`, which pulls what the bot created on the worker (SQL tasks/targets, Telegram groups/users, new secret refs) into the master first; a secret ref that differs on both sides then aborts the deploy before anything is built. See [Syncing worker-side config](#syncing-worker-side-config-back-to-the-master). |
| `deploy-code [--apply] [--rolling \| --node] [--apply-store-steps] [--skip-build] [--image-tar TAR --image-id ID] [--remote-dir --container --platform]` | **Ship the code only** (0.29.0): build `dbabrain:<version>` here (or take one built elsewhere: `--image-tar`, its load held to `--image-id`), send it as a tar, `docker load` it and compare its id, keep the worker's compose file and a tar of `data/`, `assets/` and `config.json` under `runtime/pre_deploy_<version>_<stamp>/`, point the compose file's tool image at it - with the environment names and container paths the 0.29.0 rename moved (`lib.package_rename`) and nothing else - plan `upgrade-config` in the new image **beside the running container** (1.517: a plan that fails puts the compose file back and stops nothing - on 2026-12-09 it ran after the container was removed and left the worker down 2.5 min), read the store's own steps there too (`db store-steps`, 2.5: any left puts the compose file back, stops nothing and ends the command with exit 1; `--apply-store-steps` takes them), stop and remove the running container, apply `upgrade-config` and run `sync-config` in the new image, start, read it back, then remove every other image and that way back (`worker-prune`). The worker's own `data/`, `assets/` and `config.json` are never replaced. **Without `--apply` it reads the worker's compose file and prints the plan; nothing is built.** See [Shipping the code only](#shipping-the-code-only). |
| `deploy --type <what> [--file-name NAME ...] [--node ID] [--dry-run] [--push-when-not-asked]` | **Push only what changed** - with two nodes once for each, one after the other. Uploads the named files into the worker's `data/`/`assets/` bind mounts and stops there - no image build, no bundle, no container restart. `--type config` is the catalogued `data/*.json`, `--type config.json` the tool root's own file, `--type assets` (or `assets/tasks`, `assets\tasks`, `data/ssh_keys`) is a directory; `--file-name` narrows it by filename, path or glob and may be repeated. The config-drift gate still runs, scoped to the files being pushed, and the node's own reader is asked first whether its version reads each `data/*.json`: refused, nothing is written. See [Pushing one file instead of deploying](#pushing-one-file-instead-of-deploying). |
| `worker-status [--host --user --key... --container --json --no-metrics]` | Read-only health check: is the daemon container up?, which dbabrain version it runs, and — via the in-container `python -m dbabrain.db.cli node-status` (the shared `db` layer's report since 1.0.0 - it was `jobs.status`, another app's CLI, R42) — every app command on that node (active?, last run time/status, due now?, last error) plus metric freshness per target. If the deployed image predates the status module the command **says so and exits** — it does not fall back to an inline query. The old fallback hard-coded a SQLite path, so against a PostgreSQL node it reported "no data" for a healthy worker; see the note in `dbabrain/control/worker_status.py`. It closes with **container network reservations** — see below. It opens with the daemon's **lock** state (`locked` says how to unlock); the passphrase it gives the in-container status reaches it on stdin - it used to be `--key_base64 <value>` on the host's argv, which `ps` shows every login. |
| `worker-run [--host --user --key... --container --on-host --sudo] -- <command...>` | Run an **arbitrary command inside the worker container** from the master. The command after `--` is passed through verbatim (each token shell-quoted), so any `python -m dbabrain.<app>.cli ...` can be triggered on the worker without hard-coding. Exit code + stdout/stderr are returned. The passphrase is `--key-base64`, else this shell's `DBABRAIN_SECRET_KEY`. **`--on-host`** runs it on the worker **host** instead (compose file, `docker pull`, the bind mounts) with the same login; one quoted argument is a shell line. **`--sudo`** runs that under sudo, fed the SSH password. An image upgrade is `worker-run --on-host -- 'cd /opt/dbabrain && docker compose pull && docker compose up -d'`. The line it echoes (`[remote] $ ...`) and the one a failure names are shown with every passphrase hidden - the value after `--key` / `--key-base64` / `--key_base64` and an assigned `DBABRAIN_SECRET_KEY=` / `DBABRAIN_KEY_BASE64=`, quoted values whole (`lib.secret_text.redact_key_arguments`); the line run on the host is unchanged. In the container a command gets the passphrase given to `worker-run` on stdin, in its own environment (1.409: the container's configuration no longer holds it). |
| `worker-create-db-docker [--host --user --key...] --name --engine --version --mode --replicas --host-port --password-ref [--password-text --overwrite-secret --worker-host --containers-dir --network-subnet --install-docker --no-register --force --dry-run]` | Builds a lab database **on the worker's host**: `common.cli create-db-docker` with the worker's SSH login as `remote`, the login and the database password on stdin (see `docs/10_sre_app.md` for what gets built). The password (`--password-text`, stored only after the build succeeds) and the connection record are written **here, on this node**, with `created_by: dbabrain.control.worker-create-db-docker`; the worker has them after the next deploy. Since 0.24.0 - it used to run `sre.cli create-db-docker` inside the worker container (one app driving another's CLI, rules R42, with the passphrase on that command line), so `--container` and `--pull-config` are accepted and do nothing. The SSH user runs `docker` itself; `--install-docker` prepares a host where it cannot (sudo, with the SSH password). |
| `pull-node-config --from <node>/data [--merge-secrets --key... --dry-run]` | **Carry back what a LOCAL node created.** The sibling of `worker-pull-data-config` for a node that is an ordinary directory on a PC rather than the worker container - which is what the estate is since it moved off the container. Same merge rules, because it is the same function underneath: union by key with the master winning a shared key, named leaves only for field-merged files, and a secret ref that differs on both sides refuses and writes nothing. `store_config.json` and `telegram_config.json` are never carried back - a node's own store declaration and its `getUpdates` cursor are per-node state, and copying either back breaks the node it came from or the one it lands on. |
| `worker-pull-data-config [--host --user --key... --from-worker-path --to-master-path --files --all-json --include-secrets --merge-secrets --plaintext-secret-path --overwrite --writeback-config --include-sql --root-config [TO_PATH] --dry-run]` | Copy updated `data/` config files from the worker back to the master over SFTP (the worker's `data/` is bind-mounted on the host at `<remote-dir>/data`). Defaults to just `docker_db_connections.json`; `--all-json` widens to every `*.json` (still excluding the encrypted secret store unless `--include-secrets`). Existing master files are skipped unless `--overwrite`; `--dry-run` prints the plan. `--root-config` (2.1) pulls only the worker's tool-root `config.json` - the pull side of `deploy --type config.json`, opened here on a sealed worker with the passphrase - to `runtime/worker_config.json` or the path given, and refuses the master's own `config.json` as the destination: the two name different stores and paths. A file here is replaced once all of the worker's has arrived. |
| `rotate-passphrase --new-key-base64 <new> [--apply]` | **Change the secret store's passphrase** on the master and every worker node, in one run (it takes no `--node`): the runtime store's age keys, backup certificates, the node's registration and its data identity re-sealed as new rows (the old ones retired, kept), every secret store sealed again, the nodes stopped, started and unlocked with the new one. A plan unless `--apply`. See [Changing the passphrase](#changing-the-passphrase-rotate-passphrase). |
| `seal-worker --recovery-recipient age1... [--apply] [--remote-dir --container]` | **Seal a clear worker's files at rest, once** (2.0.0): every file sealed and proven in a one-off container, the clear tree moved to `archive/` for the operator to delete, the compose file switched, the container started and unlocked. A plan unless `--apply`. See [A sealed worker, from the master](#a-sealed-worker-from-the-master-seal-worker-200). |
| `unlock-worker [--force --wait-seconds N --container]` | **Hand the worker's daemon its passphrase** (1.0.0). The worker's daemon starts **locked** after every start, restart and reboot and runs nothing until then; this writes the passphrase into its tmpfs unlock file through `docker exec -i` (a script on stdin, never an argv), waits for the daemon to take it and say `unlocked`, and removes a file it did not take. A daemon already unlocked is left alone unless `--force`. See [The worker starts locked](#the-worker-starts-locked-unlock-worker). |
| `capture-reports --username NAME [--url http://host:port --output DIR --key-base64]` | **The worker's report pages, copied down signed in** (2.1): signs in to the web host as a console account - its password the secret store's `WEB_CONSOLE_<USERNAME>`, decrypted here, never printed - and copies every page and data file reachable under the report root into `runtime/reports_capture/` (the `source` of `data/showcase.json`, which `common.cli build-showcase` reads). A link outside the root (the console, another host) is named, never fetched; an earlier capture is moved to `runtime/archive/`. `control.capture_reports` |
| `node-compose --node <node_id> [--template FILE] [--output FILE]` | **A node's compose file, written from what the node states**: the runtime compose file (`docker-compose.runtime.yml` of this tree unless `--template`) with exactly the node's own lines set from its `worker[]` entry - `container_name:`, the host side of the console's port, the host folder of the unlock mount, the network's name, and its `ipam` block (the node's subnet, or `external: true`). Printed, or written to `--output`; nothing is sent to a host or started. Refused, naming it, when the node leaves a field out or two nodes of a host state the same value. |
| `proxy-compose --host <host> [--output-dir DIR]` | **The reverse proxy in front of two nodes' consoles**: `haproxy.cfg` and its `docker-compose.yml`, from the host's `worker_proxy[]` entry, its nodes' `web_address` and `web.proxy_address`. Printed, or written into `--output-dir`; nothing is sent or started. See [One address for people](#one-address-for-people-the-reverse-proxy). |
| `scheduler-handover (--away [--wait] \| --take \| --to-node <identity> \| --cancel) [--node --host --container --key...]` | **Move the scheduler lease between two nodes without a stop**: runs `db.cli scheduler-handover` in the container of the node reached. `--away`: that node gives the lease to the one other node that reports; `--wait` follows it until the lease has moved and the node left has no run in flight (up to its `handover_wait_seconds`). `--take`: the node reached takes it. `deploy-code` does this by itself before it stops a node that schedules. |
| `worker-prune [--apply] [--remote-dir --container]` | **The worker holds one dbabrain**: list, or with `--apply` remove, every `dbabrain` image other than the one the running container uses, and what deploys left behind (`runtime/pre_deploy_*`, `pre_soak_*`, `config_upgrade/`, `images/`, `dbabrain_image.tar`). Refuses when the container is not running. `deploy` and `deploy-code` end with it. See [The worker holds one dbabrain](#the-worker-holds-one-dbabrain-worker-prune). |
| `lockdown status \| on --reason TEXT --confirm yes \| off --note TEXT --confirm yes` | Stop every prune, delete and overwrite on every node, or end that. See [Lockdown](#lockdown---when-an-attack-shows-stop-deleting). |
| `encrypt-secret-text` | Seal the master's plaintext source (`secrets/secret_text.json`) into `data/encrypted_secret_text.json`. |
| `worker-config-compare [--node ID]` | Say, file by file, how the worker's `data/` differs from the master's. Reads only. |
| `inventory-health [--host --user --password --days --date --container ...]` | Runs the reports app's `build-inventory-health` in the worker container, copies the dated overlay into `runtime/reports/` and merges its health blocks into `data/database-inventory.json` (servers without metrics are left untouched). |
| `export-public TARGET [--plan-only --force --allow-binary PATH --allow-inside-git --skip-scan]` | Write the filtered public tree into an empty `TARGET` (`--force` empties it first): what the public distribution receives (`lib.distribution`), then `check-identifiers` over the result unless `--skip-scan`. A target inside a repository that has a remote is refused without `--allow-inside-git`; `--plan-only` reports what would be written and changes nothing. |

**The secret store is not an ordinary file.** `--include-secrets` copies it like any other, which is last-writer-wins: a ref the master added *after* the last deploy exists only on the master, and the worker's file would silently delete it. Use **`--merge-secrets`** whenever the worker created a secret (the Telegram `spbot_create_db_docker` command does): it decrypts and unions the worker encrypted store, the master encrypted store, and the master plaintext source (`secrets/secret_text.json`). Both master stores are synchronized to that union. If one ref holds different values in any participating store, it reports a conflict and writes nothing rather than guessing which password is current. It needs `--key`/`--key-base64`, implies `--include-secrets`, and accepts `--plaintext-secret-path` when the plaintext source is not at its repository default. The plaintext file remains local and gitignored; it is never copied to the worker. Both master stores are written through `secret_text.write_secret_file` (0.26.0): replaced whole, and created `0600` - the merge wrote them truncate-then-write, and a new plaintext source came out world-readable.

```powershell
# after the bot created a lab database on the worker
python -m dbabrain.control.cli worker-pull-data-config `
    --key-base64 "<base64-passphrase>" --all-json --merge-secrets --overwrite
```

### The worker holds one dbabrain (`worker-prune`)

Every deploy loads one more image, and leaves a tar and a copy of `data/` - one more copy of the encrypted secret store -
on the host. So a deploy ends by removing them:

`control.worker_prune.prune_worker` is the last step of `start-daemon` (so of `deploy`) and of
`deploy-code --apply`, and `worker-prune [--apply]` runs it by hand (a list unless `--apply`):

- **What stays is the image the running container uses**, read from the container, with every tag
  it carries. Every other `dbabrain` image is removed, then `docker image prune -f`.
- `runtime/pre_deploy_*`, `runtime/pre_soak_*`, `runtime/config_upgrade/`, `runtime/images/` and
  `dbabrain_image.tar` are removed.
- **A container that is not running refuses the whole prune** (exit 3): then a leftover may be the
  way back, and which image is "the one" is not known.
- Under `sudo` (the container writes as root), never `check`: a deploy that worked is not reported
  as failed over its tidying.
- **It closes what it keeps**: `data/`, `runtime/`, `logs/` 750, `data/ssh_keys/` 700, every private key and
  `encrypted_secret_text.json` 600. Directories, not their trees. A plan lists the modes and every key wider than 600.
  A full `deploy` makes the three folders, closed, before it uploads a file: on a new host nothing lies readable meanwhile.
- **Rolling back is a rebuild** of the previous tag (`git archive` on the build host,
  `deploy-code --image-tar --image-id`), not a pile on the production host.

### The worker starts locked (`unlock-worker`)

A passphrase in the container's environment is a passphrase on the host's disk: Docker keeps that environment in the
container's configuration, in clear, through reboots and in every backup of the machine. So it is not there:

- **The compose file names an unlock file, not the passphrase**: `DBABRAIN_UNLOCK_FILE:
  /run/dbabrain/unlock`, with the host's `/run/dbabrain` mounted at the same path. The host's
  `/run` is a tmpfs - a reboot empties it; `deploy-code` refuses a host where it is not.
  `deploy-code` rewrites the worker's file once (the `DBABRAIN_SECRET_KEY` entry and the comment
  above it become the unlock entry, the mount is added); `docker-compose.runtime.yml` (`deploy`) has
  it.
- **The daemon starts locked** (`dbabrain.jobs.unlock`): before it opens the store it waits for the
  file, reads it, **removes it whatever it held**, and keeps the passphrase only if it opens the
  secret store - a wrong one is refused and said. It holds it in its own memory; its children still
  inherit it in their environment (root inside the container; the pipe the plan describes is
  later). `<unlock file>.state` says `locked` (since when, why), `unlocked` or `stopped` - never a
  secret.
- **`unlock-worker` hands it over** from the master: a script on stdin pipes the passphrase into
  `docker exec -i ... sh -c 'cat > "$DBABRAIN_UNLOCK_FILE.new" && mv ...'` (0600), waits for the
  state to say `unlocked`, and removes a file the daemon did not take within `--wait-seconds`
  (90): a passphrase at rest is what this replaces. `deploy-code --apply` and `start-daemon` end
  with it (`force`: a container just recreated still shows its predecessor's state).
- **A locked daemon runs nothing and cannot say so on Telegram** - the token is in the store it
  cannot open. `worker-status` shows the lock first. After a reboot or a restart of the container,
  run `unlock-worker --key-base64 <key>`.
- **A container only.** `unlock-worker` writes through `docker exec`; a worker that runs the daemon
  natively - on Windows, with no Docker - has no unlock from the master (2.2.0). Such a node is started with `--key` /
  `DBABRAIN_SECRET_KEY`, by hand after each boot - or from a file whose ACL only its owner reads,
  which is a passphrase at rest and the operator's choice. Windows has no tmpfs, so
  `DBABRAIN_UNLOCK_FILE` there would be a file on disk until the daemon takes it.
- **One-off containers and `docker exec`** get the passphrase on stdin too: `deploy-code`'s
  `upgrade-config` / `sync-config` runs (`-e DBABRAIN_SECRET_KEY` would put it in that container's
  configuration while it runs), `worker-run` and `worker-status` in the container.
- **The passphrase is in no script** (2.0.0). Over SSH a script is a file in the
  login's home on the worker host while it runs; until 2.0.0 these scripts carried the passphrase,
  base64, inside it. Now each script's first lines read it off the run's stdin
  (`worker_unlock.key_stdin`) into an unexported shell variable, and `printf`, a builtin, hands it
  to `docker exec -i`: on no argv, in no file on the host, in the host shell's environment never.
  A script run with nothing on its stdin stops (exit 4) rather than hand an empty key on.
- **With the daemon's broker listening (2.0.0)** the command in the container asks it
  (`DBABRAIN_SECRET_SOCKET`, which `deploy-code` writes into the compose file beside the unlock file)
  and the passphrase `worker-run` / `worker-status` send is dropped unused - in no environment in the
  container. A locked daemon has no socket, and the command gets the passphrase as before.
- A node that does not set `DBABRAIN_UNLOCK_FILE` is unchanged: `--key` / `--key-base64` or
  `DBABRAIN_SECRET_KEY` as before.

### A host that swaps to an encrypted device is refused (2.10.0)

A worker's host has no swap, or none that is encrypted. `unlock-worker` reads `/proc/swaps` on the host and
hands over no passphrase when a swap in use is a `dm-crypt` device (`cryptsetup`, `/etc/crypttab`) - with
`--force` too, there is no switch for it. `deploy-code`, its `--rolling` and `deploy` ask the same **before** they stop
anything. A host whose swap could not be read is refused as well.

Why: encrypting the swap was once the advice here, to keep what the daemon holds in memory off the disk. A host that
frees memory through it can lock up whole, with memory to spare: the process that needs memory waits for the
encryption, the encryption for the file the swap lies in, that write for the file system's journal, and the
journal for processes that wait for memory. It hung a worker two minutes after a reboot; a test machine hung in ten
seconds under load, on two kernels, and never without swap.

What to do on the host, as root: `swapoff <the device it names>`, switch off what turns it on at boot (a systemd unit, a
line of `/etc/crypttab` or `/etc/fstab`), then `unlock-worker` again. **Without swap, memory is the limit**: a
host that runs out ends a process instead of slowing down, so give it the memory its containers need.

A swap in clear is not refused - it hangs nothing - but it can carry the daemon's memory to a disk, so `worker-status`
(`swap of the host`) calls only a host without swap closed, and the daemon names it at its unlock.

### Changing the passphrase (`rotate-passphrase`)

One command moves everything the passphrase opens, on every node `config.json` names, or nothing: the nodes read one
runtime store, and one left out would go on with the old passphrase and open nothing the store holds. With more than one
node, `--node`, `--host`, `--port`, `--container` and `--remote-dir` are refused; each node is reached with its own
`worker[]` entry.

```bash
python -m dbabrain.control.cli rotate-passphrase --key-base64 "<old>" --new-key-base64 "<new>"           # plan
python -m dbabrain.control.cli rotate-passphrase --key-base64 "<old>" --new-key-base64 "<new>" --apply
```

1. **Plan** (all a run without `--apply` does): the master's secret store, each node's, and every active envelope of the
   runtime store - `repository_keys` (age keys), `backup_certificates`, `mcp_node_registration` and
   `mcp_node_data_identity` - are opened, with the old passphrase or, where an earlier run already moved them, the new one.
   Anything that opens with neither stops the run before a change.
2. Every node's container is stopped (`docker compose stop -t 120`), the node that schedules last, so that no other takes
   its place. **From here to step 6 nothing is scheduled and the console does not answer.**
3. **The runtime store, one transaction**: each active row copied into a new row sealed with the new
   passphrase; the old row keeps its envelope byte for byte and gets `retired_at`, `replaced_by`,
   `retired_reason` (`db.passphrase_rotation`, `db.envelope_generations`).
4. Each node's store fetched (its container is stopped), sealed here, written there whole, fetched again
   and opened with the new passphrase. Each keeps its own secrets, a sealed node's tree identity among them.
5. The master's secret store sealed with the new passphrase and read back (`lib.secret_text.rekey_secret_text_file`). No old
   copy is kept of any store.
6. Each container started - locked - and unlocked with the new passphrase (`unlock-worker`), which the
   daemon takes only if it opens that node's store. The node that scheduled is the first.
7. The runtime store planned again with the new passphrase: every active envelope opens.

A failed step says which, and which passphrase opens each part now; nothing is retried. **Run the same command again**: it
reads each part and goes on from there, and what the new passphrase opens already is left as it is. The plaintext source
(`secrets/secret_text.json`) holds no passphrase. Afterwards give the new one to every place that holds it (your notes, your
start scripts). The old one opens only the retired rows and copies already outside (version control, VM snapshots): rotate
the secrets themselves too if those are a concern.

### The master logs into the worker with a sealed key

A worker node in `config.json` with **`key_file`** (a name in `data/ssh_keys/`) is reached with that
key: `control._support.ssh_connect` finds the node by host, resolves the key and - sealed, as every
key is - its passphrase through `passphrases.json`, opened with the store passphrase the
command was given. The node's `password_ref` stays: it is what `sudo -S` is fed. With a key the
login, the worker's sshd can refuse passwords.

### `worker-status` ends with the worker's secret hygiene

Read on the host by name, mode and count - never a value - and one line each (a sealed worker has a list of its own): `DBABRAIN_SECRET_KEY` in the container's configuration
(`docker inspect`, so `config.v2.json` on disk), a `*.key` wider than 600, a key that opens with no
passphrase (`ssh-keygen -y -P ''`, its output dropped), `data/` readable by any login, `pre_deploy_*`
/ `pre_soak_*` copies of `data/`, more than one `dbabrain` image, a swap in use on the host, sshd password logins. Each line is
`OK` or `BAD` with what to run; a check that could not read what it checks says so and is not
counted as closed. A `Match` block that turns passwords back on keeps the check
open (`off, except: Match ...`).

### A sealed worker, from the master (`seal-worker`, 2.0.0)

A sealed worker keeps `config.json`, `data/`, `assets/` and some of `runtime/` on its disk only as
`sealed/<path>.age`, clear only in its container's memory ([03](./03_app_command_daemon.md#a-sealed-worker-its-files-in-memory-sealed-on-disk-200)).
Every command here that reads or writes those files goes through `control.sealed_worker`, which reads
the worker's `sealed/sealed_tree.json` first - the manifest is there or it is not; a `sealed/` folder
without one is refused:

- **What the master sends is sealed here.** `deploy --type config|assets`, a full `deploy`: each file
  the tree keeps is sealed with the worker's public key (and the recovery keys) and lands in `sealed/`;
  no clear byte crosses the wire or reaches its disk. The secret store goes as it is - the passphrase
  seals it - **with the worker's tree identity in it**: that identity lives only in the worker's own
  store, and the master's store sent as it is would leave the worker unable to open its tree at the
  next start. The wrapper opens the store going out, adds the identity the worker holds, and refuses
  one that holds a different identity under that name (nothing is sent). A running daemon opens a pushed file into memory on its next pass (about 10 s); a full
  deploy ships the **sealed** compose file (`lib.sealed_tree.sealed_compose`), never the template's
  clear binds. The superseded-folder prune works inside the tree.
- **What it reads is opened here.** `deploy --merge`, `worker-pull-data-config`, the secret merge and
  `rotate-passphrase` fetch the sealed file and open it on the master, with the tree's identity from
  the worker's own store - the same passphrase opens it - so the merge rules are unchanged. A listing
  shows the clear names. A read with no passphrase given is refused by name.
- **`deploy-code`** holds the worker's tree and its compose file to each other (one without the other
  is refused), keeps a tar of `sealed/` as its way back, and runs `upgrade-config` and `sync-config`
  through `python -m dbabrain.jobs.sealed_node`, which opens the tree into the one-off container's
  memory, runs the command and seals what it wrote.
- **`inventory-health`** reads the overlay inside the container when the host has none.
- **`worker-status`** says `worker files at rest` (sealed, or clear and what to run), any clear copy of
  `config.json`, `data/`, `assets/`, `secrets/`, bundles or evidence left on the host's disk, and a clear
  tree `seal-worker` kept in `archive/` that is still to be deleted - `archive/` is root's and 0700, so
  a login that cannot list it is told to look as root, never told it is empty.
  Since plan S7 it also counts the clear files older than a minute in `runtime/reports/` and in the
  archived logs, and the restores' logs over MCP older than 25 hours (the daemon's pass seals them in place; a backlog is `sealed-file seal-in-place`), and
  says whether `runtime/output/` is a tmpfs (`deploy-code` adds it to a compose file sealed before).
  Plan S9 adds `runtime/sla/` to the clear-file count, `runtime/metric_claims/` to the tmpfs check, and
  `container output kept by Docker` - capped (`max-size`) or BAD (`deploy-code` caps it).

**`seal-worker`** turns a clear worker into a sealed one, once - a plan unless `--apply`:

```powershell
python -m dbabrain.control.cli seal-worker --key-base64 "<b64>" --recovery-recipient age1...            # the plan
python -m dbabrain.control.cli seal-worker --key-base64 "<b64>" --recovery-recipient age1... --apply    # do it
```

It stops and removes the container, and refuses to go on (starting it again) while any other container
still has the tool root's `data/` mounted. In a one-off container of the same image, the passphrase on
stdin, it runs `sealed-file init` (the identity into the worker's store, read back - one a stopped run
left there is used again) and `seal-tree` (every clear file sealed and opened again against its
SHA-256) into **`sealed.new/`**, and holds the number of sealed files there to that answer. Up to here
nothing clear has moved and nothing looks like a sealed worker: a failure starts the container again
as it was and moves `sealed.new/` to `archive/failed_seal_<stamp>/`. Only then is `sealed.new/`
renamed to `sealed/`. Files the container seals later keep the owner of the tree (the SSH login), so
the master's reads and `deploy-code`'s tar of it work. Then it moves `config.json`, `data/`, `assets/`, `secrets/` (the master's plaintext source, of no use
on a worker), `runtime/instance_bundles/`,
`runtime/evidence/` and the old compose file to `archive/clear_<stamp>/` (0700) - the rest of `runtime/`
stays - writes the sealed compose file, starts the container
(locked), unlocks it and reads back from inside that `config.json` is the link into memory and
`data/` a tmpfs. **It deletes nothing**: it ends by printing `sudo rm -rf <archive>` - until that is
run the clear copy is still on the disk. `--recovery-recipient` is an age key whose private half is
kept off every machine; with it a lost passphrase loses nothing (`age -d -i recovery.key`, then drop
the first line).

### `worker-status` checks the host's container network reservations

`worker-status` ends by reading the worker's own `docker network` subnets and checking them against
[`data/network_reservations.json`](../data/network_reservations.example.json), via
[`dbabrain.lib.network_policy`](./14_lib.md). It answers a question no other check on this worker can:
**can this host still reach the databases it monitors?**

Docker's default address pool is `172.17.0.0/16`–`172.31.0.0/16`, and a company network may route real
databases inside it. A bridge that claims one of those ranges changes the *host route table*, and
the database disappears from that host alone — healthy, reachable from everywhere else, and
reported by the collector as an ordinary connect timeout. It has happened three times to the same
SQL Server and was diagnosed by hand every time.

```
===== container network reservations =====
HIJACK: container network bridge (172.18.0.0/16) contains 172.18.99.10 (DB-172-18-99-10) — this
host routes it into a local bridge, so the target is unreachable from here while healthy everywhere else
Pin the host's allocation: dbabrain/sre/host_config/README.md
```

`HIJACK` is the outage in progress. `OVERLAP` is a routed range with nothing monitored in it yet.
**`UNCONFINED`** is the one worth running this for — a network Docker chose rather than the operator,
on a host where nothing is broken yet. That is the state a freshly built worker is in, and the only
moment the fix costs nothing. Pinning it is still an operator step:
[`dbabrain/sre/host_config/README.md`](../dbabrain/sre/host_config/README.md).

### Authentication — only `--key-base64`, no `--password`

`--port` defaults to the `port` of the worker the command reaches (`config.json` `worker[].port`,
2.2.0; 22 when it states none) - a worker in WSL on a Windows host listens beside Windows' own
OpenSSH, which holds 22. A given `--port` wins; a `port` that is not a number 1-65535 is refused by
the node's name.

`--user` defaults to `config.json` `worker[0].user`, and the SSH **password is resolved from
the secret store**: `worker[0].password_ref` (e.g. `REMOTE_192_0_2_249_TUSER`) is decrypted
from `data/encrypted_secret_text.json` with the `--key-base64`/`--key` you already pass. So an
SSH command needs neither `--user` nor `--password` — just the key. Resolution order:
explicit `--password` > secret store (`password_ref` + key) > interactive prompt. A worker node
with a `key_file` logs in with that key instead, and the password is then what `sudo -S` is fed
(see [the sealed key](#the-master-logs-into-the-worker-with-a-sealed-key) above).

### Typical flows

```powershell
# Deploy a new build to the worker (host/user/password all from config + secret store)
python -m dbabrain.control.cli bump-version --part patch
python -m dbabrain.control.cli deploy --key-base64 "<base64-passphrase>"

# check worker status
python -m dbabrain.control.cli worker-status --key-base64 "<base64-passphrase>"

# run any command inside the worker container from the master (command after `--`, verbatim)
python -m dbabrain.control.cli worker-run `
    --key-base64 "<base64-passphrase>" `
    -- `
    python -m dbabrain.backup_restore.cli restore-workflow `
    --config config.json `
    --restore-id ACME_TO_MSSQL2025_DOCKER `
    --point-in-time "2026-06-08 12:00:00 +07:00" `
    --key-base64 "<base64-passphrase>"

# build a lab DB container on the worker's host, register it here; deploy to give it to the worker
python -m dbabrain.control.cli worker-create-db-docker `
    --key-base64 "<base64-passphrase>" `
    --name pg_lab_01 --engine postgres --version 16 --mode single `
    --host-port 5433 --password-ref POSTGRES_PASSWORD
```

> The build runs on the worker **host** over SSH, as the SSH user, into `--containers-dir`, else the folder this node's `sre_config.json` states (`sre.docker_db`, `lib.lab_folders`; a request stating none is refused) - the same daemon and folder the in-container build used through `/var/run/docker.sock`. A folder a root-run build left behind is not the user's to write: `--install-docker` hands it over (and installs Docker where it is missing). Preview safely first with `--dry-run`.

### Notes

- Secrets travel **encrypted** in the bundle (`data/encrypted_secret_text.json`); the
  passphrase reaches the worker's daemon through its tmpfs unlock file after it starts
  (`unlock-worker`) - never bundled, never an argument (as `--key_base64` it sat in the
  container's command for its whole life, readable with `docker inspect` and `ps` - review 0.25.0,
  B2.4/F6.1), and since 1.0.0 never in the container's environment (`-e DBABRAIN_SECRET_KEY` put it
  in `docker inspect` and in `config.v2.json` on the host's disk). The `--key-base64` you pass to the control
  commands here stays on this machine; it also decrypts the worker SSH password for them.
- `inventory-health` never copies the live store — it runs the extraction query
  inside the container and transfers only the small dated overlay.
- The host key is auto-accepted (`AutoAddPolicy`); intended for trusted hosts.

---

## Lockdown - when an attack shows, stop deleting

```bash
python -m dbabrain.control.cli lockdown status
python -m dbabrain.control.cli lockdown on  --reason "canary changed on db-01" --confirm yes
python -m dbabrain.control.cli lockdown off --note "files checked against the repository" --confirm yes
```

While a lockdown is on: `prune-backups --apply` is
refused, the offload copies but deletes nothing at the source, a SQL Server
restore loses `overwrite_existing` (so it refuses a database that is ONLINE), and `run-sql-adhoc`
refuses SQL that writes. Backups, the scrub, metrics and alerts keep running - the evidence keeps
accumulating.

- **On** by hand only (2.11). A backup run whose scrub finds stored files changed or gone, or ransomware's marks in its backup
  folder, sends a CRITICAL alert that names them and says how to turn it on. Until 2.11 it turned it on itself: twice, and
  nothing had been attacked either time, while files kept piling up at their sources.
- **Off** by hand only, with a note saying why it is safe - nothing that was attacked decides the
  attack is over. Both ask one typed yes at a terminal, or take `--confirm yes`.
- The state is the `lockdowns` table of the runtime store, so every node sees it. A store that
  cannot be read counts as **on**: an unknown state never allows a delete.
- **From Telegram**: `/spbot_lockdown` (private, clearance 50) runs the same three actions; `on`
  and `off` ask why and one `yes`, and record the person as `telegram:<user id>`.

**Said until it is off.** While one is on:

- **The control summary leads with it**, CRITICAL: `dbabrain control: CRITICAL - LOCKDOWN ON since ...`, why,
  what is held, how it ends - every time the summary goes (this estate: every 5 minutes).
- **Its own alert**, CRITICAL, to the control chat every `lockdown_alert_interval_seconds` (1800 by
  default, in `ops_status_request.json`) at any hour - whatever the summary's hours.
- **Every published page leads with it** - the reports and the SLA pages, a red line above the banner
  (`lockdown_store.page_notice`, read once per report run). Once it is off, the next build of each page
  shows nothing again.

**A scheduler that never ran is a state.** On a new root, `ops-status` answered a raw
`no such table: job_runs`, and once a collect by hand had made the table, "8 overdue" for apps nothing had been asked
to run. With no run of any app command in the store (`_scheduler_has_run`; a hand collect or an MCP call is not one),
the answer is `scheduler_not_started` and names `dbabrain daemon`; nothing is overdue. Once any app has run, one that
never did is overdue as before - that is still the one worth naming.

**A metrics stop is said the same way**: passes that are held, not failing, are no failed run. `ops-status` reads the newest `metric_results.collected_at` (one indexed read) and, when it is older than
`metrics_silent_after_seconds` (600), leads the summary with `dbabrain control: CRITICAL - no metric
collected for ...` and sends its own CRITICAL alert every `metrics_silent_alert_interval_seconds` (1800) at
any hour (note `control-metrics-silent`). A node that schedules no metrics app, and a store with no metric
row yet, say nothing.

## Shipping the code only

A worker that holds configuration the bot created runs a new
version without taking the master's `data/` or `assets/`: `deploy` would replace them, and
`build-image` opens the store for the config-drift gate.

```bash
python -m dbabrain.control.cli deploy-code --key-base64 "<key>"            # the plan, nothing changed
python -m dbabrain.control.cli deploy-code --key-base64 "<key>" --apply    # build, ship, switch
```

- **The compose file stays the worker's.** Only the tool's `image:` line is replaced (exactly one
  must be there), and the environment-variable names and `/app/tools/...` paths are moved by the
  same rules `upgrade-config` applies to `data/`. A host folder, a docker network and another
  service's image are left alone.
- **The way back is written first, and lives for the switch only**:
  `runtime/pre_deploy_<version>_<stamp>/docker-compose.yml.before` and `data.tgz` (`data/`,
  `assets/`, `config.json`). Once the new container runs, `worker_prune` removes it with the loaded
  tar, `upgrade-config`'s copies and every other image; a failed switch keeps them,
  and the answer names the backup only then.
- **The passphrase** is never in the host shell's environment or a container's configuration
 : each one-off `docker compose run --rm` reads it base64 on stdin inside the container, and
  the new daemon starts locked and is handed it by `unlock-worker` once `up -d` has started it - the
  run fails, naming `unlock-worker`, if it stays locked. Never on an argv, never on the line the
  remote gate echoes. **The first `deploy-code` of 1.0.0 rewrites the compose file's
  `DBABRAIN_SECRET_KEY` entry** into `DBABRAIN_UNLOCK_FILE` and mounts `/run/dbabrain` (shown in the
  plan); a host whose `/run` is not a tmpfs is refused.
- **An estate of one node is without a scheduler** from the stop until `up -d`: the `upgrade-config`
  apply and a `sync-config` run in between (76 s on 0.28.0's hand run). **On two nodes the schedule
  does not stop**: the node that stands by is switched while the other schedules, and a
  node that schedules first has the other take the lease -
  [Two nodes: two containers on one host](#two-nodes-two-containers-on-one-host).

- **The store's steps come before the stop** (2.5). A version whose start would refuse a table
  (`StoreTableNotAsBuilt`) is asked in the new image while the old container still runs. With steps left the
  deploy stops there: the compose file is put back, each step is printed with its command, and the worker goes on
  as it was. `--apply-store-steps` takes them at that point, under the running version: today's PostgreSQL steps loosen a
  rule (a CHECK's list, a NOT NULL, a UNIQUE) or rewrite status words an older version wrote. The switch goes on only
  when none is left.

## Two nodes: two containers on one host

Two nodes on one store keep one **scheduler lease** between them ([03_app_command_daemon.md](03_app_command_daemon.md), *Two
nodes, one scheduler*): one schedules, the other stands by and takes over within `lease_seconds`
when the first stops or goes silent - and an upgrade goes node by node, with no stop of the
schedule. Two nodes that are **two containers on one host** cover a container or a daemon that dies and every
upgrade, not
the host, its Docker or the store going down. An estate of one node needs none of what follows and
runs as it did: its one node takes the lease.

**What each node has of its own.** Nothing below may be shared, and the control app refuses two
nodes of one host that state the same value (`node_compose.collisions`) before a command acts on
either:

| `worker[]` field | What it is | Shared, it would |
| --- | --- | --- |
| `node_id` | how `--node` names the entry | - |
| `container` | the container's name | be one container to Docker |
| `remote_dir` | the node's tool root on the host: its `config.json`, `data/`, `assets/`, `logs/`, `runtime/` and compose file | be one `runtime/node_identity` - two daemons that close each other's runs; refused at the second daemon's start, naming the file |
| `web_publish` | the host side of the console's port: `8080`, or `127.0.0.1:8081` | fail at `up` - a host port is published once |
| `unlock_dir` | the host folder mounted at `/run/dbabrain` (on a tmpfs): the unlock file and the secret broker's socket | hand one daemon's passphrase file and broker socket to the other |
| `network`, `network_external`, `network_subnet` | the Docker network: `network_external: false` creates it with `network_subnet`; `true` joins one that exists (the first node's) | fail at `up` when both files create one subnet |
| `web_address` | the console as the host's proxy reaches it, on that network: `172.30.240.11:8080`. The container is pinned to it. Needed behind a proxy and by `deploy-code --rolling` | be one address for two containers |

**The one thing two nodes may share is the built pages** - `reports_dir` and `sla_dir`, the host
folders mounted as each node's `runtime/reports` and `runtime/sla`. The node that schedules builds
them and either may serve them, so behind one address both nodes state the same two folders (two
sets of pages behind one address are refused). A pages folder that is, holds or lies inside a node's
tool root is refused, except that root's own `runtime/reports` and `runtime/sla`.

A sealed node's pages open on the other node only when the two trees have **one identity**, or the
pages are sealed for both: with an identity each, the new lease holder cannot open what the old one
sealed (`tests/lib/test_two_nodes_open_each_others_sealed_pages_only_with_one_identity.py`).

**None of these has a value in the code**: a node that leaves one out gets no compose file, and a
host with two nodes where one states no `container`, `remote_dir`, `web_publish` or `unlock_dir` is
refused by that field's name (behind a proxy `web_publish` may be left out: the node then publishes no
host port, and `web_address`, `reports_dir` and `sla_dir` are asked for instead). `host`, `user`, `password_ref` and `port` are the entry's as before;
two entries on one host state the same login. A host with one node is asked for none of them, and
`config.example.json` ships without them.

```json
"worker": [
  {"node_id": "worker-a", "host": "192.0.2.115", "user": "dba_user", "password_ref": "REMOTE_192_0_2_115_DEV",
   "container": "dbabrain", "remote_dir": "/opt/dbabrain", "web_publish": "8080",
   "unlock_dir": "/run/dbabrain", "network": "db_ops_default", "network_external": false,
   "network_subnet": "172.30.240.0/24"},
  {"node_id": "worker-b", "host": "192.0.2.115", "user": "dba_user", "password_ref": "REMOTE_192_0_2_115_DEV",
   "container": "dbabrain_b", "remote_dir": "/opt/dbabrain_b", "web_publish": "8081",
   "unlock_dir": "/run/dbabrain_b", "network": "db_ops_default", "network_external": true}
]
```

`control node-compose --node worker-b --output <file>` writes that node's compose file from the
runtime compose file, changing those lines and no other. **Beside a sealed node, give it that node's own
file** (`--template`, a copy of `<remote_dir>/docker-compose.yml`): the second node is then sealed the same
way, with the same tmpfs folders; a file whose network is already `external: true` is taken for a node that
joins one. Neither container states a `hostname:` -
Docker gives each its own, and two nodes that report one host name are refused at the second
daemon's start (a run's pid would be looked up in the wrong container).

**Commands built for a second node** take `--node`: `deploy-code`, `unlock-worker`, `worker-status`,
`worker-run`, `worker-prune`, `scheduler-handover`, and the push (`deploy --type ...`). **Every
other command that reaches the worker is refused for a node whose container or tool root is not the
first node's**, saying so - it reads `/opt/dbabrain` or the container `dbabrain` somewhere by
itself, and acting on the first node under the second's name is the mistake this prevents. **The full
`deploy` (and its `--merge`) and `start-daemon` are refused on either node of a host with two**: they stop the
container they replace, and `deploy-code --rolling` stops nothing. Not built for a second node today: `copy`,
`seal-worker`, `worker-pull-data-config`, `worker-config-compare`,
`worker-create-db-docker`, `inventory-health`. (`capture-reports` reaches a console by its
`--url`, so it reads whichever node that address is.) **`rotate-passphrase` acts on every
node at once and takes no `--node`**: it re-keys the store they all read.

**`deploy-code` on two nodes** (`control/scheduler_handover.py`; a node's compose file is
`control/node_compose.py`). It asks the running container who schedules (`db.cli scheduler-status`)
and prints the answer in the plan:

| The node being deployed | What `--apply` does first |
| --- | --- |
| stands by (or is locked, or not running) | nothing: it is switched at once, nothing scheduled is stopped. **Refused while a run it started under the lease is still in flight** |
| schedules, and nobody stands by - every estate of one node | nothing: stopped for the switch as before |
| schedules, and one other node reports **on this version** | **checks, then the hand-over** (below) |
| schedules, and the other node runs another version | refused: the lease does not go to a node on another version - deploy that node first, or both with `--rolling` |
| schedules, and two or more other nodes report | refused: say which takes the lease (`scheduler-handover --to-node`), then deploy |
| runs and is unlocked, but its lease cannot be read | refused before anything is built |
| runs a version from before the lease | stopped for the switch as before - the one upgrade that still stops |

With another node running on the store, three things happen **before the lease moves**, and each
refusal puts the compose file back with the running container never stopped:

1. `upgrade-config`'s plan in the new image;
2. `db store-steps` in the new image - **read, never taken**: a version that takes store
   steps is not rolled, because the other node would have the store changed under it. It is
   deployed with a stop - stop the other node's container, run `deploy-code --apply-store-steps`,
   then deploy that node - and its release note says so;
3. the hand-over: the other node is asked to take the lease, `deploy-code` waits until it has (one
   lease at most; an ask nobody takes is withdrawn and nothing is stopped), then waits for this
   node's runs in flight, up to the node's own `handover_wait_seconds`. **A run still open then is not
   cut**: the deploy stops there and names it, the compose file is put back, and the same command run
   again goes on when it has ended. The node's own daemon ends a run that
   outlives that field - it is the longest a run may take to finish after the lease has left.

Every wait in it is the node's own stated number (`lease_seconds`, `renew_seconds`,
`handover_wait_seconds`, as `scheduler-status` answers them); none is the control app's.

Also on a host with two nodes: the unlock folder held to a tmpfs is the one **this node's compose
file mounts**; two tool roots that are one Compose project (folders with the same base name and no
`name:`) are refused before anything is built, because `docker compose stop` in one would stop
both; and the prune at the end keeps the image the other container runs.

**A rolling upgrade is one command** - `deploy-code --rolling` (`control/rolling_deploy.py`), both
nodes of a host in the one order that stops nothing:

```bash
python -m dbabrain.control.cli deploy-code --rolling --key-base64 "<key>"            # who schedules, and the next step
python -m dbabrain.control.cli deploy-code --rolling --key-base64 "<key>" --apply
```

1. The node that stands by is switched; the holder goes on working. **Between its stop and its start it
   takes the holder's configuration** - `config.json`, `data/`, `assets/`, the secret store with them - and
   the new image upgrades that (`control/node_config.py`). What is registered over MCP, on the console or by
   the bot is written by the node that schedules, in its copy alone; without this the lease would move to
   an older configuration and nobody would be told. The node's own files go to the way back. Two sealed trees
   that are not one identity are refused before anything stops.
2. The new container is **held to a list** before anything moves: it runs the image being deployed, says
   that version, is unlocked, reports to the store under it, its console answers `/health` as a standby,
   and `common.cli self-status` - what an MCP `read-node` runs - answers in it. It has one lease to meet
   it; a line not met stops the deploy, and the holder was not asked for anything.
3. A configuration file the holder changed since step 1 is found, and the configuration taken once more; one
   that is still being changed then stops the deploy with the lease where it is. Then the lease moves, and
   the new holder is held to its list: `/health` says `holder`, and every service
   of the lease holder (`timeout: 0`, `on_standby: false`; `services` of `scheduler-status`) runs on it.
4. The old holder's runs in flight end by themselves, up to its `handover_wait_seconds`; one still open
   stops the deploy.
5. Only then the second container, held to the standby's list; then the prune.

**Every stop is a stop**: no retry, no hand-back, no step skipped. It says what was not met and what
state the two nodes are in, and **run again it goes on from what it reads** - a node already on the
image is not switched twice, a lease already moved is not moved again. It takes no `--node`, and not
`--apply-store-steps`: a version that takes store steps is deployed with a stop (above).

**What a lease move does to the link to dbabrain.dev**: nothing a caller sees but a wait of seconds. The service
that holds the link runs on the lease holder only, so it moves:

- **The new holder opens its link at once**, beside the old one, where the link's record in `app_commands.json` states
  `"beside_another_node": true`. Its calls go to it from the moment its accounts are recorded; until then the old link serves.
- **The old link leaves**: it takes nothing new, answers the calls it holds and closes - within `service_leave_seconds`
  ([03](03_app_command_daemon.md)). `deploy-code --rolling` waits for it as for any run in flight, before that container is replaced.
- **A call that finds neither waits at dbabrain.dev** for the next link, up to the seconds dbabrain.dev states (30), and is then
  sent. Only a call no node was sent waits: nothing runs twice.

Still cut, and told that it may have run: a call that takes longer than `service_leave_seconds`; one in flight on a node that
dies, or on Windows, where a process cannot be asked to stop. Refused after the wait: a call while no node has a link - a
holder that dies is replaced only when `lease_seconds` have passed. With `beside_another_node` `false` the new link
starts after the old one has ended, so a slow call on the old one keeps the others waiting.

The same by hand, the standby first:

```bash
python -m dbabrain.control.cli deploy-code --node worker-b --key-base64 "<key>" --apply   # the node that stands by
python -m dbabrain.control.cli worker-status --node worker-b --key-base64 "<key>"         # read it: version, "stands by"
python -m dbabrain.control.cli deploy-code --node worker-a --key-base64 "<key>" --apply   # the node that schedules
```

The second hands the lease to the upgraded node before it stops anything; afterwards `worker-a`
stands by on the new version. **By hand no configuration is taken from the other node**: only `--rolling` does
that. Which node schedules is in the `scheduler:` lines of `worker-status`, in
`db.cli scheduler-status` and on each console's first page.

### When the node that schedules stops

- **Stopped cleanly**, it gives the lease up and the other node takes it at once. **Silent** - killed, cut off, frozen - it
  loses the lease when `lease_seconds` have passed on the store's clock (60 as shipped), and the other node schedules.
- **Its open runs stay open.** Nothing proves that their processes ended, so the same backups, offloads and SQL tasks are not
  started elsewhere; app commands are, and hold nothing. The node that schedules names each job that stands still on Telegram, at the
  level `error`, as soon as the other has not reported for `lease_seconds` - and again every `held_runs_again_seconds`
  (900 as shipped) while it stands (2.10.0). They close when that node's daemon starts again: after a restart it waits
  **locked**, so `dbabrain control unlock-worker --node <node_id>`. Where it will not come back, say so:
  `dbabrain db scheduler-node-gone '{"node": "<node>", "reason": "...", "confirm": "yes"}'`.
- **A container that starts again comes back locked** and runs nothing until it has its passphrase. After a reboot of the
  host both do: `unlock-worker --node <node_id>`, once for each.
- **A command that is not built for a second node acts on the first alone** (`seal-worker`, `copy`, `worker-pull-data-config`):
  it says so when the second is named.
- **Push a configuration file to each node, one after the other**: `deploy --type config --file-name <file> --node <node_id>`.

### One address for people: the reverse proxy

Each node serves its own console. People keep **one address**: a small HAProxy container holds the
host's port and sends every request to the node whose `/health` answers `200` - the one that holds the
scheduler lease ([12_webhost_app.md](12_webhost_app.md), *The health path*). Never to a node that stands
by: there is no backup server, and while nobody holds the lease it answers `503` with one sentence.

It is written from one `worker_proxy[]` entry of `config.json`, each node's `web_address`, and
`web.proxy_address` of `webhost_config.json` - the address the proxy is pinned to and the only one whose
word for a client's address the consoles believe:

```json
"worker_proxy": [
  {"host": "192.0.2.115", "container": "dbabrain_proxy", "remote_dir": "/opt/dbabrain_proxy",
   "image": "haproxy:3.2.29-alpine", "image_digest": "sha256:<64 hex>", "publish": "8080",
   "check_seconds": 2, "check_fall": 2, "check_rise": 1,
   "connect_timeout_seconds": 3, "idle_timeout_seconds": 120}
]
```

```bash
python -m dbabrain.control.cli proxy-compose --host 192.0.2.115 --output-dir <folder>   # haproxy.cfg + docker-compose.yml
```

**Every field is stated**: one left out, an image without a full version or its digest, a proxy address
outside the nodes' network or equal to a node's own is refused by name, and no file is written. The
command sends nothing to a host and starts nothing: the two files go to the proxy's `remote_dir`, and
`docker compose up -d` there. Put the nodes up first - they make the network - and take `8080` off the
first node before the proxy asks for it.

A person stays signed in when the proxy moves to the other node: sessions are in the store. For about
`check_seconds` x `check_fall` after a lease moves both nodes are still in the proxy's list, and a
request may reach either; both serve the same pages. The proxy is one more thing on the host that
everything goes through.

**Standing the second node up, the first time** (nothing here is done by a command yet but the
steps named):

1. The first node runs a version with the lease, deployed by an ordinary `deploy-code` (it stops
   once, see below), and `worker-status` says it schedules.
2. On the host: the second tool root (`remote_dir`) with its own `config.json`, `data/`, `assets/`,
   `logs/` and an **empty** `runtime/` - never a copy of the first node's `runtime/` - and its own
   unlock folder on the tmpfs. **Beside a sealed node: a copy of its `sealed/` folder as it is**, nothing
   opened - the same manifest is what lets each node open the pages and the configuration of the other. Its `data/store_config.json` names the same store and states the
   same `scheduler_lease` block; its secret store and certificate vault are the first node's,
   kept in step afterwards by the push (`deploy --type ... --node`).
3. Here: both `worker[]` entries as above, then `node-compose --node <second> --output <file>`, and
   the file put at `<remote_dir>/docker-compose.yml` with the image the first node runs.
4. `docker compose up -d` in that folder, then `control unlock-worker --node <second>`.
5. `worker-status --node <second>`: "stands by", and the first node still schedules. A hand-over
   and back (`scheduler-handover --node <first> --away --wait`) proves the pair before the first
   upgrade depends on it. **`--wait`, and read that nothing is left open, before the first node's container is
   made again** (to take its port off for the proxy): a container made again cuts what it still runs.

**Between two deploys the two copies are kept in step by whoever changes them.** A push goes to each node
(`deploy --type ... --node <each>`); an edit on the console, over MCP or by the bot is on the holder only until
the next `--rolling`. So a holder that dies, and a hand-over by hand, put the other node's copy in force: push
or deploy first when it matters.

**The first upgrade to a version with the lease - code first, configuration after.** A version from
before 2.7 refuses a configuration that states what it does not know (`scheduler_lease` in
`store_config.json`, `on_standby` / `beside_another_node` in `app_commands.json`: *Extra inputs are
not permitted*), and a version with the lease refuses to schedule without them. So:

1. `deploy-code --apply` to the node. Its switch runs `upgrade-config` **in the new image, after
   the old container is stopped**: the block and the two fields are written into the node's own
   `data/` there, and the old version never reads them. This one deploy stops the schedule - the
   old version knows no lease to hand over.
2. Only then anything that carries this tree's `data/` to the node (`deploy --type config`, a full
   `deploy`): never while the node still runs a version from before the lease.
3. A second node is started only on a version with the lease. A daemon from before it does not look
   at the lease; a node that knows the lease does not take it beside one (docs/03), which is a
   guard for a mistake, not a way to run the two versions together.

Going back to a version from before the lease is the reverse: the node's `data/` from before the
deploy (`runtime/pre_deploy_*/data.tgz`, kept while a switch fails) goes back with the image.

**The same order for 2.9**: `service_leave_seconds` in `store_config.json`, `store_admin_only` and `notice_tools` in `mcp_tools.json` are
refused by 2.8, and `"beside_another_node": true` on the link is for two nodes that both know how to leave.

## Pushing one file instead of deploying

A full `deploy` builds a ~700 MB image, ships the whole bundle and replaces the container. That is
the right shape for a **code** change and pure cost for the change that happens ten times a day: a
threshold in a `data/*.json`, one new `.sql` under `assets/tasks`.

Neither of those needs any of it. On the worker `data/` and `assets/` are **bind mounts**
(your compose file), the scheduler re-reads `app_commands.json` on every scan, and every
app command runs as a fresh process - so a file written into those directories is what the next run
reads. `--type` uploads exactly what is named and stops:

```powershell
# one config file
python -m dbabrain.control.cli deploy --key-base64 <K> --type config --file-name sql_targets.json

# every SQL task (or one subtree, or one script)
python -m dbabrain.control.cli deploy --key-base64 <K> --type assets\tasks
python -m dbabrain.control.cli deploy --key-base64 <K> --type assets\tasks --file-name "oracle/*.sql"

# all catalogued config, and a plan run that uploads nothing
python -m dbabrain.control.cli deploy --key-base64 <K> --type config
python -m dbabrain.control.cli deploy --key-base64 <K> --type assets --dry-run
```

`--file_name` is accepted as a spelling of `--file-name`.

**What it keeps.** The [config-drift gate](#the-config-drift-gate) below, scoped to the files being
pushed: a push of `sql_targets.json` can revert a console edit exactly as a deploy can, so it still
asks - about that file, not about the whole catalogue. It also reclaims ownership of the worker's
`data/`/`assets/` first, because the container writes there as root, and it refreshes the encrypted
secret store from the plaintext source when that file is in the push.

**The node is asked first whether it can read the files.** A push brings a file and no code, and a reader refuses a whole
file for one field its version does not know: a file of this version on a node of the one before stops whatever reads it.
The master cannot see that - by its own models the file is right. So the node's own code is asked, in its container:

- **what is asked** is the reader every app goes through (`lib.config_check.refused`), of every `data/*.json` of the push,
  about the exact bytes that would land - with `--on-config-drift adopt` those are the store's;
- **when**: after the drift question is answered and before anything is written. Refused, there is no file on the node, the
  store is not synced and this master's `data/` is as it was - for every file of the push, not the refused one alone;
- **what stops it**: a file the node cannot read, or an *active* record it would leave out. An inactive one is said;
- **how**: the bytes go on stdin and are judged in memory. Nothing is written in the container or on its host, and no value
  is on a command line. It needs no passphrase inside: a **locked** node answers too;
- **what to do** when it is refused: the code first (`deploy-code`), then the push again.

```
ERROR: node <node_id> (dbabrain 2.8.0): webhost_config.json cannot be read: web (webhost_settings) - min_level_read_config: Extra inputs are not permitted
ERROR: nothing was written: no file of this push, not the store, not this master's data/. This master's own code (dbabrain 2.9.0) reads them: give the node that code first (deploy-code), then push again.
```

A node that **cannot be asked** - its container stopped or gone, the host silent, a version from before 2.2 - is given
nothing either, and the reason is said. `--push-when-not-asked` gives it the files all the same, and the output says that
the node was not asked; it does not open a node that answered no. `--dry-run` asks too when it has a passphrase
(`--key-base64`) and says the answer; without one it reaches no host and says so.

**A file that a service reads once, when it starts, is written and changes nothing until then.** The manifest names them
(`read_at_start_by`: `webhost_config.json` the web console, `store_config.json` the daemon, the console and the MCP link,
`mcp_tools.json` one field of the MCP link), and the push says it of each.

**What it deliberately does not do**, because each would be a larger operation wearing a small
command's clothes:

| Not done | Why, and what to run instead |
| --- | --- |
| build or load an image | a change under `dbabrain/` is code; run the full `deploy`. |
| restart the container | almost nothing needs it - the next scheduled run reads the file; what a service reads at its start is said (above). A change to `config.json` or to the compose file does: `config.json` is pushed alone with `--type config.json` (2.1.0; sealed on the way on a sealed worker) and is read from the worker's next unlock - a `deploy-code` restarts and unlocks; the compose file is not pushable. |
| merge the worker's own config back | that is `deploy --merge`, in the other direction. `--merge` with `--type` is refused rather than half-honoured. |
| retire a directory the bundle stopped carrying | [`superseded_dirs`](#directories-the-bundle-owns) can only conclude that from a whole bundle. A push says nothing about files it does not name. |

**Selection is the manifest's, not the operator's.** `--type config` means the catalogued
`data/*.json` from [`data/data_files.json`](#datadata_filesjson--the-list-every-transfer-reads-first),
so a `transfer: local` file is refused by name as master-only rather than shipped, and a file
nobody catalogued does not become shippable by being typed on a command line. A `--file-name` that
matches nothing **stops the run** - uploading the empty set and printing success is how a typo
becomes a deploy that never happened. `database-inventory.json` lands at both `data/` and
`runtime/reports/`, exactly as the bundle writes it.

---

## The config-drift gate

A deploy copies the master's `data/` over the worker's. That was safe while files were the only
way to change config. It stopped being safe when the **web console** could edit a record: the
console writes to the runtime **store**, which master and worker share, and to the *worker's*
files. The master's copy is untouched — so the next deploy from that master ships the old values
straight back over the change, with a success message.

A value edited in the console that the master's file does not have would be reverted by such a deploy.

So `deploy` and `build-image` check first, before anything is staged, and stop if the store and
`data/` disagree about what an app would read:

```
------------------------------------------------------------------------------
  CONFIG DRIFT - the runtime store and this master's data/ disagree
------------------------------------------------------------------------------
    app_commands.json
        content differs: app_commands[APP-REPORTS-INVENTORY-WORKFLOW] changed

  adopt : rebuild this master's data/ from the store, then deploy that
  keep  : deploy this master's data/ as it is, and re-sync the store from it
  abort : change nothing and stop
```

| Answer | What it does | When it is right |
| --- | --- | --- |
| `adopt` | Rebuilds `data/` from the store (`export-config`), then deploys that. | Someone changed config in the console and it should stick. |
| `keep` | Deploys `data/` as it is, **and re-syncs the store from it**. | The master's file is the intended one; the console's value was a mistake. |
| `abort` | Nothing changes. | You want to look first. |

`keep` deliberately writes the store too. Leaving it holding the other value would bring the same
prompt back on the next deploy, and the third time nobody reads it. Nothing is lost either way —
the replaced value stays in `config_item_revisions`.

**Formatting-only drift never stops a deploy.** A hand-formatted file that has since been
normalised differs byte for byte and not in meaning; halting for that trains people to answer the
prompt without reading it.

Unattended runs declare the answer instead of being asked:

```powershell
python -m dbabrain.control.cli deploy --key-base64 <K> --on-config-drift adopt
python -m dbabrain.control.cli deploy --key-base64 <K> --on-config-drift keep
```

With **no terminal and no `--on-config-drift`** the deploy aborts with exit code 3. Guessing which
side is right is the one thing this gate must not do — both alternatives destroy somebody's change.

**Whose edit it is.** Each drifted file is also compared with the file as committed
(`git show HEAD:data/<file>`), in meaning, and the report says which case it is:

| Line under the file | Means | `keep` |
| --- | --- | --- |
| `whose edit: this master's` | the store equals the committed file, or the file as one of its last 20 commits held it (2.10; the commit is named): the difference is this master's own edit since that commit | drops nothing |
| `whose edit: ELSEWHERE` | the store differs from the committed file and from its last commits too: the console, the bot or another master changed it | would drop that change - adopt, or read it first |
| `whose edit: not checked` | git has no committed copy (a new file, no repository) | unknown |

`--on-config-drift keep-own` keeps when every drifted file is this master's own edit and stops
otherwise, changing nothing - the unattended answer for shipping a master-side config edit.

**Is the worker's config the master's?** `control worker-config-compare --key-base64 <K>` reads every
`data/*.json` the manifest lets travel from both sides - on a sealed worker its opened copy - and prints each as `same`,
`same-content` (formatting only), `DIFFERS` with the records that differ, or `MASTER-ONLY` / `WORKER-ONLY`; it changes
nothing and exits 1 when anything differs. The secret store is left out (encrypted per write, its bytes never match).
`worker-status` also prints `running:` - the jobs in the container (backups, offloads, restores, the tools they start)
with how long each has run, the daemon, console and MCP services left out.

**How the master reaches the worker (0.24.0).** Every command and every file goes through
`common.cli` - `run-cmd`, `push-file`, `pull-file` - held as a `lib.remote_host.RemoteHost`; `control`
does not import `common` (rules R03). Each call is its own SSH session, about half a second, so
anything with many files travels as one tar: a push packs the small files together, a pull of
the task SQL fetches the tree in one archive. A command's output arrives when it ends - a long
`docker load` is silent until it is done. `--sudo` is `run-cmd`'s own: the line runs under
`sudo -S` with the SSH password on stdin, never on the remote argv.

The question itself is asked by `common.cli ask` (since 0.24.0 - `control` runs `common`, it does
not import it; rules R03), on the controlling terminal, with its two-minute deadline: an answer
that never comes is an abort, not a hang.

### This is not what `--merge` does

`--merge` unions worker-added *records* into the master and **the master wins on a shared key**
(see below). A console edit is a change to a record the master already has, so `--merge` keeps the
master's old value and the deploy then overwrites the worker's file with it. `--merge` rescues
things the worker **added**; the drift gate is what rescues things it **changed**.

**Since 0.21.0 it says so.** Every shared record whose worker copy differs prints one line, before
the per-file summary and regardless of whether anything else happened:

```
  OVERRIDE sql_targets.json: master keeps 29|1 (active, time_window) STOPS A JOB THAT IS ACTIVE ON THE WORKER
```

A record that differs **only** in per-node state is not reported: `node_role` is *"THIS node's role,
resolved per-node"*, so it differs between any two nodes that have ever existed, and the first live
run of this printed nine `OVERRIDE` lines for nine app commands with `node_role` as the only
difference in all nine. A report that is nine-tenths inevitable is one its reader learns to skip.
`node_role` is dropped from the *line*, never the line from the report — a record differing in
`node_role` **and** `active` is still named, without `node_role` in it. The merge itself is unchanged.

A file with overrides but nothing to carry back reads `KEPT … nothing to carry back; the master's
copy stands`, not `SAME`: `SAME` is true — nothing is applied — and after nine differences it says
the opposite of them.

The rule has not changed; the silence has. A file whose only news was "the master is about to
overwrite three of the worker's records" previously printed `SAME`, because nothing was added and
nothing was written — and the upload that followed applied the master's copy anyway. `active` is
called out in words because it is the only field whose override does not ship a changed
configuration but a **stopped job**, and that does not read as urgent from inside a list of field
names. An override is reported but **not counted** in "applied N change(s) to the master config" and
does not rewrite the master's file: the master keeps what it already had, so there is nothing to
write, and rewriting it would only move the mtime.


## Part B — Docker Deployment (manual mechanism)

> **The recommended worker runs the published image, not a locally built one.** It runs the
> published one — `ghcr.io/<owner>/dbabrain:<version>`, built by `release.yml` from this project's
> own `Dockerfile` at the release tag — from `/opt/dbabrain` under `docker compose`, container
> `dbabrain`. **Upgrading is one line: change the tag, `docker compose up -d`.**
>
> `DEFAULT_REMOTE_DIR` and `DEFAULT_CONTAINER` in `control/_support.py` moved with it, so
> `worker-status`, `worker-run`, `worker-pull-data-config` and `deploy --type` reach the live node
> with no flags; another pair is given with `--remote-dir` / `--container`.
>
> Every name from these flags reaches the worker's shell quoted (0.26.0): a
> `--remote-dir` with a space in it broke the deploy half way, after the worker had been half
> prepared.
>
> **What is still true here:** the image layout, the mounts, `node_role`, the passphrase at run
> time, and every command in B4 onwards — the published image is built from this same Dockerfile.
> **What is superseded:** building and shipping a tar (B1–B3). Use it for an estate that has no
> access to the registry, or to test a change before it is released.

End-to-end runbook: encrypt secrets, build the Docker image on your Windows
machine, ship it to an Ubuntu server, start the daemon with your key, and check
logs/errors. This is what the control app's `deploy` automates; follow it top to
bottom when running steps by hand.

### B0. Mental model — what "build" produces, and where things live

**The image contains only the engine:**

```
dbabrain:<version>  (Docker image; also tagged dbabrain:latest)
├── Ubuntu 24.04 base
├── msodbcsql17 + msodbcsql18 + unixODBC  (SQL Server drivers, Microsoft's EULA; 17 for legacy SQL 2008 R2)
├── sqlcmd: go-sqlcmd v1.10.0 (MIT; not mssql-tools18 since 1.5.0 - its license is Windows-only)
├── PowerShell 7 (pwsh), openssh-client, rsync, smbclient
├── Python venv + requirements.txt           (incl. cryptography)
└── dbabrain/ package source and its bytecode   ← your application code
```

The version comes from `dbabrain/lib/version.py` (`__version__`); the build tags the
image `dbabrain:<version>` and `dbabrain:latest`. Bump `__version__` on every change.

The bytecode is compiled by the build (`python -m compileall`), because a container writes none
(`PYTHONDONTWRITEBYTECODE=1`): without it every process compiles every module it imports, which was half of what a
short command cost. Python takes it only for the source file it was made from, so a file changed in a container is what runs.

**The image does NOT contain your config or secrets.** Those are *bind-mounted*
at run time:

```
config.json, data/*.json, assets/   ← stay on the host, mounted into the container
```

Secrets (DB passwords, Telegram bot token) live **encrypted** inside
`data/encrypted_secret_text.json`, which rides along in the mounted `data/`
folder. The decryption **passphrase is never stored** in the image, the compose
file, or any env file — it reaches the daemon after each start, through its unlock
file (`unlock-worker`).

So a deployment is three things:

| Artifact | What it is | Rebuild to change? |
| --- | --- | --- |
| `dbabrain_image.tar` | the engine (code + drivers + runtime) | yes — rebuild on code/dependency change |
| deploy bundle (`config.json`, `data/`, `assets/`) | your environment, incl. the **encrypted** secret file | no — edit and restart |
| the passphrase | decrypts the secret file at runtime | never stored; handed over after each start (`unlock-worker`) |

> Does `build` bundle the JSON files into the image? **No.** `build` bundles
> **code + dependencies** into the image tar. `config.json`, `data/`, and `assets/`
> are copied alongside as plain files and mounted. (`.dockerignore` excludes
> `config.json`, `config.*.json`, `data/`, and `assets/` from the image.)

### Directories the bundle owns

The upload writes files over files. It has no opinion about a directory that *used to be* shipped
and is not any more, so one simply stays — and the deploy prints success either way.

On 2026-08-22 that cost a deploy. The built-in SQL had just moved into the package, so the bundle
stopped carrying `assets/metrics`; the worker's copy from the previous layout survived; and the
asset lookup prefers the operator's tree over the package's. The image was correct and the worker
went on running the **old** queries. The fix at the time was a person renaming four directories
over SSH.

So the bundle now declares what it decides the shape of. `copy` compares, after the upload:

| | |
| --- | --- |
| **The bundle owns** | the top level of `data/` and `assets/` |
| **The worker owns** | everything else under the remote directory — `logs/`, `runtime/`, `containers/`, and the quarantine below |

A top-level directory under `data/` or `assets/` that the bundle does not carry is **moved aside**
into `<remote-dir>/.superseded/<timestamp>/`, and the run names each one. Two limits are
deliberate:

- **Top level only.** A whole directory disappearing is a structural change made on the master.
  What happens *inside* `assets/tasks/` is the bot writing SQL on the worker, which the deploy is
  meant to mirror back (`--merge`, `--include-sql`) rather than remove.
- **Moved, not deleted.** This runs against a live worker, driven by a diff with a bundle built
  locally moments earlier. Moving is enough to fix the defect — the lookup stops finding the
  directory — and one bad build does not become data loss. A bundle carrying no such directory at
  all supersedes nothing, for the same reason: that is a failed build, not a retirement.

`.superseded/` is not one of the compose mounts and nothing reads it. Delete old entries whenever.

### B1. Prerequisites

**On Windows (build machine):**

- Docker Desktop for Windows, running (WSL2 backend). Verify:
  ```powershell
  docker version
  docker info
  ```

**On Ubuntu (target server):**

- Docker Engine + compose plugin:
  ```bash
  sudo apt-get update && sudo apt-get install -y docker.io docker-compose-v2
  sudo systemctl enable --now docker
  sudo usermod -aG docker $USER   # then log out/in so 'docker' works without sudo
  docker version
  ```

Both machines should be **amd64** (the image is built `--platform linux/amd64`).

### B2. Encrypt secrets first (on Windows)

The daemon decrypts `data/encrypted_secret_text.json`; that file must exist
before you build/package. Generate it from the plaintext source with your chosen
passphrase:

```powershell
# from the repository root
.venv\Scripts\python.exe -m dbabrain.control.cli encrypt-secret-text --key-base64 "<base64-passphrase>"
```

- Reads plaintext `secrets\secret_text.json` (ignored, never committed/shipped).
- Writes encrypted `data\encrypted_secret_text.json` (safe to ship — ciphertext only).
- Re-run this whenever a secret value changes.

Remember the passphrase — you pass the same value to the daemon at runtime. It is
not stored anywhere; if you lose it, re-encrypt with a new one.

> **Shell-special characters.** A passphrase with `#`, `$`, `%`, `!`, spaces, etc.
> is mangled by bash/PowerShell quoting. Use the `--key_base64` form everywhere
> instead: base64-encode the passphrase once and pass that. Both the encrypt
> script and every CLI/daemon accept `--key_base64`.
>
> ```powershell
> # base64 of the passphrase (PowerShell) — use your own, do not commit it:
> [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes('<your-passphrase>'))
> # -> <base64-string>
> python -m dbabrain.control.cli encrypt-secret-text --key-base64 "<base64-string>"
> ```
>
> The examples below use `--key_base64 "<base64-passphrase>"`. Plain `--key
> "<passphrase>"` works too when the passphrase has no special characters.

### B3. Build + package on Windows

> `build-image` and `node-compose` read a compose file for the worker, `docker-compose.runtime.yml` at the repository root. It is
> **yours to write** - the public tree carries `docker-compose.yml` only: name another with `node-compose --template FILE`.

```powershell
python -m dbabrain.control.cli build-image
```

It will:

1. `docker build --platform linux/amd64 -t dbabrain:<version> -t dbabrain:latest .` (version read from `dbabrain/lib/version.py`, also stamped as the `org.opencontainers.image.version` label)
2. `docker save` both tags to a tar,
3. assemble a self-contained bundle at `deploy\dbabrain_deploy\` (repo root, gitignored):

```
deploy\dbabrain_deploy\
├── dbabrain_image.tar          (~190 MB; ~750 MB once loaded/uncompressed)
├── docker-compose.yml        (runtime version, no build step)
├── config.json
├── data\                     (your *.json configs + encrypted_secret_text.json)
├── assets\                   (metric SQL + OS/docker scripts, SQL tasks, telegram SQL)
├── logs\                     (empty)
└── runtime\                  (empty; dbabrain.sqlite is created here on first run)
```

It stops before anything is built if `data\encrypted_secret_text.json` (step B2) or
`docker-compose.runtime.yml` is missing. Note: the **encrypted** secret file is included; the **passphrase** is not.

#### Manual equivalent (no script)

```powershell
# from the repository root
docker build --platform linux/amd64 -t dbabrain:latest .
docker save dbabrain:latest -o dbabrain_image.tar
# then copy dbabrain_image.tar + docker-compose.runtime.yml (as docker-compose.yml)
#   + config.json + data\ + assets\ to a folder
```

### B4. Copy the bundle to Ubuntu

First create the target directory **owned by your user**, so the copy needs no
sudo (`/opt` is root-owned by default). Replace `user`/`ubuntu-host` accordingly:

```bash
# on the Ubuntu host (or: ssh user@ubuntu-host '<cmd>')
sudo mkdir -p /opt/dbabrain && sudo chown "$USER:$USER" /opt/dbabrain
```

Then copy the bundle contents from Windows. (The control app's `copy` automates this.)

- **SSH key auth** — OpenSSH `scp` works:
  ```powershell
  scp -r .\deploy\dbabrain_deploy\*  user@ubuntu-host:/opt/dbabrain/
  ```

- **Password auth on Windows** — OpenSSH `scp` cannot take a password
  non-interactively. Use PuTTY's `pscp` with `-pw` (install PuTTY, or use
  `winget install PuTTY.PuTTY`):
  ```powershell
  & "C:\Program Files\PuTTY\pscp.exe" -pw "<password>" -r `
      .\deploy\dbabrain_deploy\*  user@ubuntu-host:/opt/dbabrain/
  ```
  On the first connection accept the host key (pscp prompts once; PuTTY caches it).

Result on Ubuntu: `/opt/dbabrain/` holds the compose file, image tar, configs, and
assets. The encrypted secret file is already inside `data/`. **No separate secrets
copy is needed** — and the passphrase is never sent in a file.

### B5. Load the image and start the daemon (with your key)

```bash
cd /opt/dbabrain

# 1. import the image built on Windows
docker load -i dbabrain_image.tar
docker image ls | grep dbabrain          # should show dbabrain:latest

# 2. sanity-check config + key before going live (dry-run, no daemon).
#    This decrypts secrets, so a wrong key fails here immediately.
docker compose run --rm dbabrain \
  python -m dbabrain.metrics.cli --config config.json collect --dry-run --key_base64 "<base64-passphrase>"

# 3. start the daemon - LOCKED: the compose file names an unlock file (DBABRAIN_UNLOCK_FILE), not the key
docker compose run -d --service-ports --name dbabrain -e DBABRAIN_NODE_ROLE=worker dbabrain daemon

# 3b. hand it the passphrase (from the master; read once and removed by the daemon)
#     python -m dbabrain.control.cli unlock-worker --key-base64 "<base64-passphrase>"

# 4. confirm it is running
docker ps | grep dbabrain
```

The container is given no passphrase. On a command line it is readable by every user of the host for the
container's whole life (`ps`, `docker inspect`); in the container's environment Docker keeps it in clear in
`config.v2.json` on disk. So the daemon starts locked and `unlock-worker` hands it over (steps 3 and 3b;
`control deploy` does both). Its children ask the daemon's broker socket (`DBABRAIN_SECRET_SOCKET`) to open what
they need, or inherit the passphrase in `DBABRAIN_SECRET_KEY` where no socket is named - never on their command
line. `daemon --key` / `--key_base64` still work for a one-off by hand. See
[The worker starts locked](#the-worker-starts-locked-unlock-worker).

`DBABRAIN_NODE_ROLE=worker` makes the daemon run only `app_commands.json` entries with
`node_role` of `worker` or `all`. The control app's `start-daemon` sets this for you
(default `worker`, override with `--node-role`).

> **Restart behavior.** The key is never persisted, so a container that restarts (its
> `unless-stopped` policy, a reboot) comes back **locked**: it runs nothing until
> `unlock-worker` hands the passphrase over again. `worker-status` shows the lock.

### B6. Check status, logs, and errors

**Container-level:**

```bash
docker ps                                       # Up / Exited?
docker logs -f dbabrain                     # live stdout/stderr of the daemon
docker logs --tail=100 dbabrain             # last 100 lines
docker inspect --format '{{.State.Status}} {{.State.ExitCode}}' dbabrain
```

**Application logs** (written to the mounted `logs/` folder — readable directly
on the host, no need to enter the container):

```bash
ls -la /opt/dbabrain/logs/
tail -f /opt/dbabrain/logs/errors.log
tail -f /opt/dbabrain/logs/metrics.log
tail -f /opt/dbabrain/logs/restore_workflow.log
tail -f /opt/dbabrain/logs/telegram.log
```

Confirm the node role the daemon resolved — each tick logs `node_role` and the
count of active commands it will run (`app.daemon.tick`). On the worker this should
read `worker`.

**Runtime history** (the runtime store; the paths below apply when the backend is `sqlite`):

```bash
ls -la /opt/dbabrain/runtime/dbabrain.sqlite
```

**Get a shell inside the container** to debug interactively:

```bash
docker compose run --rm dbabrain shell
# then, inside (one-off commands that read secrets need the key):
python -m dbabrain.backup_restore.cli restore-workflow --config config.json --restore-id <id> --dry-run --key_base64 "<base64-passphrase>"
pwsh -v          # confirm PowerShell 7 is present
odbcinst -q -d   # confirm ODBC drivers
```

### B7. One-off commands

Any documented `python -m dbabrain.<app>` command runs through the same image.
Commands that read secrets (most do) need the key:

```bash
docker compose run --rm dbabrain \
  python -m dbabrain.metrics.cli --config config.json collect --dry-run --key_base64 "<base64-passphrase>"

docker compose run --rm dbabrain \
  python -m dbabrain.reports.cli --config config.json run-scheduled --summary-limit 150
```

### B8. Updating later

**Changed config only** (threshold, target, routing): edit the file under
`/opt/dbabrain/{config.json,data/...}`, then stop and re-run the daemon:

```bash
docker rm -f dbabrain
docker compose run -d --service-ports --name dbabrain -e DBABRAIN_NODE_ROLE=worker dbabrain daemon
# then, from the master: control.cli unlock-worker --key-base64 "<base64-passphrase>"
```

**Changed a secret value**: re-run the encrypt step on Windows, re-copy
`data/encrypted_secret_text.json` to `/opt/dbabrain/data/`, then restart the daemon
(same commands).

**Changed code/dependencies**: rebuild on Windows, re-copy the tar, then on Ubuntu:

```bash
docker load -i dbabrain_image.tar
docker rm -f dbabrain
docker compose run -d --service-ports --name dbabrain -e DBABRAIN_NODE_ROLE=worker dbabrain daemon
# then, from the master: control.cli unlock-worker --key-base64 "<base64-passphrase>"
```

> From the master PC, all three updates are a single `python -m dbabrain.control.cli deploy --user <user>`.

### B9. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| Jobs error `Failed to decrypt secret text: wrong key or corrupted file` | wrong `--key` | restart with the exact passphrase used to encrypt |
| Jobs error `No decryption key provided` | daemon started without a key, on a node with no unlock file | name an unlock file (`DBABRAIN_UNLOCK_FILE`, step 3) and run `unlock-worker` (step 3b); a node without one takes `DBABRAIN_SECRET_KEY` in its environment |
| `password ref not found ...` for every target | `data/encrypted_secret_text.json` missing/empty | re-run the encrypt step and re-copy the file |
| Worker runs no commands (tick shows `active_commands=0`) | all entries tagged `node_role: master`, or node resolved as `master` | tag worker entries `worker`/`all`; confirm `DBABRAIN_NODE_ROLE=worker` is set on the container |
| `docker build` fails: apt `403 Forbidden` or `Hash Sum mismatch` | a transparent HTTP proxy on the build network corrupts apt traffic | the Dockerfile defaults to an HTTPS mirror to bypass it; for a different network override `docker build --build-arg UBUNTU_MIRROR=http://archive.ubuntu.com/ubuntu ...` |
| `exec format error` on `docker load`/run | image arch ≠ host arch | rebuild with `--platform linux/amd64` |
| `Config file not found: config.json` | config not mounted / wrong cwd | confirm `./config.json` exists next to the compose file |
| `Can't open lib 'ODBC Driver 18 for SQL Server'` | ran host Python, not the image | use the container: `docker compose run --rm dbabrain odbcinst -q -d` |
| `working_dir not found: tools/dbabrain` | layout mismatch | use the provided compose; the image expects `/app/tools/dbabrain` |
| Legacy SQL Server (e.g. 2008 R2) fails with `SSL routines::unsupported protocol` | the server only offers TLS 1.0, which OpenSSL 3 blocks by default | the image enables legacy TLS (openssl.cnf `MinProtocol=TLSv1.0`, `CipherString=DEFAULT@SECLEVEL=0`); set that target's `sqlserver_driver` to `ODBC Driver 17 for SQL Server` in `db_instances.json`. Note `pymssql`/FreeTDS does **not** honor this OpenSSL setting, so for TLS-1.0-only hosts use an ODBC driver, not pymssql |
| Permission denied writing `logs/`/`runtime/` | host dir owned by root | `sudo chown -R $USER:$USER /opt/dbabrain/logs /opt/dbabrain/runtime` |

### B10. Reference

#### Image contents

| Component | Why |
| --- | --- |
| `msodbcsql17` + `msodbcsql18` + `unixodbc` | SQL Server access via `pyodbc`; driver 17 is retained for legacy SQL Server 2008 R2 hosts that driver 18's TLS/cert defaults reject. Microsoft's EULA, its text kept in `/usr/share/doc/msodbcsql*/`. |
| go-sqlcmd v1.10.0 (`/usr/local/bin/sqlcmd`) | `sqlcmd` run on this node (`run-sqlcmd` with `via: local`). MIT, pinned by SHA-256; replaced `mssql-tools18` in 1.5.0 because that license allows distribution for Windows only. Checked against SQL Server 2025: exit codes under `-b`, the *percent processed* lines, the certificate import. |
| `powershell` (`pwsh`) | Windows-target remote operations (WinRM/`Invoke-Command`) from Linux. |
| `openssh-client`, `rsync`, `smbclient` | Linux-target copy/exec and SMB copy paths. |
| Python venv at `/opt/venv` + `requirements.txt` | App runtime (incl. `cryptography` for secret decryption). |
| `dbabrain/` under `/app/tools/dbabrain` | App source. `tools/dbabrain` is kept inside the image as a fixed layout, not as a repo path. |

#### Layout mirroring

The container places the package at `/app/tools/dbabrain/dbabrain`. `tools/dbabrain` is a
**logical alias for the tool root**, not a folder in this repository (which is standalone,
with `dbabrain/` at its root). Keeping the alias fixed is what lets the same
`app_commands.json` work on the Windows master and in the container:

- the daemon's `REPO_ROOT=/app` and `TOOL_ROOT=/app/tools/dbabrain`;
- `app_commands.json` `working_dir: "tools/dbabrain"` → `/app/tools/dbabrain` in the image, and the
  repository root on a local checkout (resolved in `dbabrain/jobs/daemon.py`);
- secrets read from `/app/tools/dbabrain/data/encrypted_secret_text.json` (mounted).

#### Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `DBABRAIN_CONFIG` | `config.json` | Config path handed to the daemon. |
| `DBABRAIN_DAEMON_DELAY` | `2` | Daemon scan delay (seconds). |
| `DBABRAIN_NODE_ROLE` | `master` | This node's role (`master`/`worker`) — the *only* thing that decides it. Set `worker` on the deployed container (`start-daemon`/`deploy` do this by default); the operator's machine needs nothing. **Unset → `master`**, in the Telegram processor too; **another word → the process stops and names it**, so a typo cannot make a worker the master. No host autodetection; the shared `config.json` never sets the role. |
| `DBABRAIN_SECRET_KEY` | _(unset)_ | Decryption passphrase. On the worker the daemon takes it from its unlock file and exports it for child app commands; set it directly only for a node without an unlock file or a non-daemon one-off. |
| `DBABRAIN_UNLOCK_FILE` | _(unset)_ | The file, in a tmpfs, the daemon waits for and takes its passphrase from (read once, removed); the compose file sets `/run/dbabrain/unlock`. Unset, the daemon starts unlocked as before. |
| `DBABRAIN_POWERSHELL` | _(auto)_ | Force a PowerShell executable; otherwise `pwsh` is auto-detected. |

#### Cross-platform PowerShell

Windows-target operations resolve the PowerShell binary at runtime via
`dbabrain/lib/shell.py`: `DBABRAIN_POWERSHELL` → `pwsh` (installed) →
`powershell.exe` on a native Windows host. This lets the previously Windows-only
code paths run from the Ubuntu container.

#### Linux source reads, and the remaining Windows-target limit

When dbabrain itself runs on Linux (this container) and restores to a **Linux** SQL
Server target, the full path works end-to-end and needs no Windows machine: it
reads the Windows SMB backup **source** via `smbclient` (auth file, recursive
`mget`, with the backup mtime recovered from the file name so the log chain
filters correctly), stages the files locally, and sftp's them to the target. A
fresh target's **Database Master Key is created automatically** before the
backup-encryption certificate is imported. This path is validated against a
containerized SQL Server 2025 target.

Still limited: restoring **to a Windows target from a Linux host**. SQL execution
and certificate import work via `pwsh` + WinRM, but the backup **copy onto** a
Windows SMB share (`vm_import_unc`) still uses the Windows-native `robocopy` /
`cmdkey` / UNC write path in
`dbabrain/backup_restore/{copy_backup,delete_backup,preflight}.py`. From Linux,
prefer Linux restore targets; validate any Windows-target copy/restore against a
real share before relying on it.

### B11. Alternative: build directly on Ubuntu (no image transfer)

If you would rather skip the `save`/`load` step, copy the **source** and build on
the server:

```bash
# copy the repository (code + Dockerfile + config + data + assets) to /opt/dbabrain-src
cd /opt/dbabrain-src
docker compose build                                   # uses docker-compose.yml (with build:)
# a worker states its role first: DBABRAIN_NODE_ROLE: worker, under environment in docker-compose.yml
docker compose up -d                                   # starts locked
# the passphrase, typed where nothing echoes it, once for every start of the container
read -rs KEY && printf '%s\n' "$KEY" | docker exec -i dbabrain_daemon sh -c \
    'umask 077; f="$DBABRAIN_UNLOCK_FILE"; cat > "$f.new" && mv "$f.new" "$f"'; unset KEY
docker compose logs -f
```

`data/encrypted_secret_text.json` must already exist (run the encrypt step first).
This is simpler operationally (one machine builds and runs) but downloads the
base image and packages on the server.

## `data/data_files.json` — the list every transfer reads first

Nothing in `data/` moves between the master and the worker unless the manifest says it does. It
names every live file, who owns it, and how it travels; `deploy`, `worker-pull-data-config` and the
merges below all consult it before they consult anything else.

**It exists because of a defect.** `metric_groups.json` and `notify_levels.json` were deleted on
2026-08-21 — config nothing read, and an editable setting the estate ignores is worse than one you
cannot edit. On 2026-08-25 both were back. `worker-pull-data-config --all-json` enumerated the
*worker's* directory and copied whatever the master did not have, and without `--overwrite` that is
the only effect that sweep can have: it creates files the master lacks, which is precisely the set
somebody has just removed. Nothing reported it; the guard test found it four days later.

`transfer` is written from the master's point of view:

| Value | What it means | Example |
| --- | --- | --- |
| `push` | the master owns it outright; the worker receives it and never sends it back | `metric_definitions.json` |
| `merge` | the worker appends records; `deploy` unions them first | `sql_targets.json` |
| `field_merge` | the worker edits named leaves in place; the master's record is the base | `db_instances.json` |
| `secret_merge` | the encrypted store — merged, never taken wholesale | `encrypted_secret_text.json` |
| `pull` | the worker produces it and the master takes it back | `database-inventory.json` |
| `local` | it never leaves this machine | `sre_test_config.json` |

`in_bundle` marks a file the built bundle is checked for; a bundle missing one is refused rather
than shipped. `control.deploy` reads that rather than carrying its own list, because one list of
data files per module is how the four that existed came to disagree.

`read_at_start_by` names the service that reads the file once, when it starts, and what of it. The push says it, from the
packaged manifest: which service keeps what it read is a fact of the code, and a node's older copy does not hold it.

The merge *rules* — which key identifies a record, which leaves the worker owns — stay in
`control.worker_data`, beside the code that applies them. The manifest holds only the decision that
a file merges at all, and `tests/control/test_data_files_manifest.py` fails if the two describe different
sets. Adding a `data/*.json` without listing it fails the same test, in both directions: an entry
must not outlive its file either, or the deletion undoes itself again.

Reader: `dbabrain.lib.data_files`. Owner: `control`. It is catalogued like any other config file, so
the console shows it and a config bundle carries it.

## Syncing worker-side config back to the master

The worker may edit config at runtime (e.g. the Telegram `/spbot_add_sql` command appends to
`sql_commands.json` / `sql_targets.json` and writes a new `assets/tasks/...` script). Because deploys
push the master's `data/` and `assets/` to the worker, those runtime edits must reach the master or a
later deploy would overwrite them.

### `deploy` merges them for you

**`deploy --merge` runs the merge itself, before it builds the bundle** (without `--merge` none of
this runs - [below](#the-merge-is-opt-in----merge)). It folds the worker's runtime
changes into the master's copy and mirrors the worker's `*.sql` scripts back, so the bundle it
then ships carries both sides. The worker changes config in **two different ways**, and each
needs its own rule.

#### Files the worker *appends records to* — union by key

| File | A record is identified by | What adds one |
| --- | --- | --- |
| `sql_commands.json` | `sql_id` | `/spbot_add_sql` |
| `sql_targets.json` | `sql_id` + `target_no` | `/spbot_add_sql` |
| `telegram_groups.json` | `group_id` | the update poller, on every new chat |
| `telegram_users.json` | `user_id` | the update poller, on every new user |
| `docker_db_connections.json` | `id` | `sre create-db-docker` |
| `app_commands.json` | `app_command_id` | nothing today — unioned so a future writer cannot silently lose entries |

**The master wins a shared key; worker-only records are added.** A record on both sides has
usually been *edited* on the master (a schedule retuned, a group's `allow_command` raised from
the `0` the bot writes for every chat it discovers) — taking the worker's copy would revert that
silently. A record only the worker has can only be an addition, so it is kept. Fields are not
merged *within* a shared record here: two people editing the same target between deploys is a
conflict, and interleaving their fields would produce a row neither of them wrote.

#### The secret store — merged, and a conflict aborts the deploy

`/spbot_create_db_docker` registers a new database password **on the worker**. A deploy then
re-encrypts the master's plaintext source over the top and ships it, so the ref disappears — the
same loss as an un-merged SQL task, one layer down and harder to spot, because what breaks later
is a connection that used to work.

`deploy` therefore merges `encrypted_secret_text.json` first. Two things make the order matter:

- It runs **after** `_refresh_encrypted_secret_store` (which the CLI does before calling `deploy`).
  That refresh **replaces** the master's encrypted store with exactly the plaintext content, so a
  merge done before it would be thrown away.
- It writes **both** master stores — the encrypted one *and* the plaintext source — or the next
  deploy's refresh would drop the merged refs again.

**No ref is the node's own** (2.3). The node's registration with
dbabrain.dev - its node token, linked account, server record, certificate and signed status - is one
row of the runtime store the master and the worker share (`mcp_node_registration`, [01](./01_runtime_store.md)), so
neither the refresh nor the merge carries anything of it. Earlier 2.3 candidates kept them as refs of the secret file
(`NODE_WRITTEN_REFS`) that the refresh carried over and the merge took from the worker by name; both are gone, and those names are now ordinary refs - a node linked before relinks (`dbabrain mcp connect --relink`)
and registers again. The refresh **never drops a ref**: when `data/encrypted_secret_text.json` holds a ref that
`secrets/secret_text.json` does not, it **refuses before anything is written or shipped** (exit 2), naming each such
ref and the two ways on - add it with its value to the plaintext source to keep it, or remove it on purpose with
`common.cli secret-remove` - then run again. `deploy --type config --dry-run` of the secret store prints the same names
without stopping. (Until 2.3 the refresh dropped them in silence; early 2.3 candidates dropped them and said so after.)

A ref present on both sides with **different values is a conflict**: `SecretMergeConflict` is
raised, nothing is written, and the deploy stops before anything is built or shipped. Guessing
which side is current is how a production credential gets replaced by a lab password. Align the
two values, then re-run.

With no `--key`/`--key-base64` the step is **skipped with a notice** rather than failing: both
stores are encrypted, so there is nothing to compare — but the notice says a worker-only ref will
be lost by that deploy.

#### `db_instances.json` — the worker *edits* records, so the merge is per field

`/spbot_metric_toggle` changes an existing target rather than adding one. A union by `server_id`
would keep the master's record whole and throw the toggle away: the file would look merged while
the metric an operator switched off overnight quietly came back on. So the master's record is the
base and the worker's value is overlaid at **exactly the paths the toggle writes**:

```text
metrics.enabled
metrics.disabled_collector_types
metrics.metric_overrides
metrics.off_notes
report_policy.disabled_metric_codes
```

Everything else in the record — `ip`, `port`, `default_credential_name`, `cmd_access`,
`service_name`, … — stays the master's. A worker running a stale copy must not be able to push an
old address back over an inventory correction.

The paths are **leaves on purpose**. `metrics` also holds `collector_env` and `severity_map`,
which the toggle never touches; overlaying the whole `metrics` object would revert a master edit
to those. A path the worker does not have at all is left alone, so a re-deploy does not resurrect
a removed toggle as `null`. A `server_id` only the worker has (a lab database
`create-db-docker` registered) is added whole.

#### The worker's files have to be readable first — `reclaim worker files`

`data/` and `assets/` are bind mounts shared between the container and its host, the container runs
as **root**, and the master reads the worker as `dba_user`, the SSH login. So anything the container writes
there lands owned by root, and from that moment the master cannot open it. The merge caught the
permission error with the same `except IOError` as a missing file, printed
`MISSING db_instances.json (not on worker)`, and the copy step overwrote the operator's change with
the master's copy — written, real, and gone at the next deploy with nothing in the output saying so.

The deploy's **first** step is now `reclaim_worker_files`: `chown -R <ssh_user>` over `data/` and
`assets/`, the whole tree. Not a list of files — enumerating the writers that can cause this means
remembering every future one, in every app. `copy_bundle` already ran this exact `chown`; it ran it
*after* the merge, which is precisely too late.

```text
=== reclaim worker files ===
  OK       data/ and assets/ are readable by dba_user again
```

Two rules that command must keep:

- **`chown` only, never `chmod`.** Ownership is the only thing the merge needs — the owner can read
  its own `0600` file — so there is no reason to touch modes, and every reason not to: `data/` holds
  `encrypted_secret_text.json` and `ssh_keys/*.key`, and a step that rewrites permissions across
  that tree is one bad default away from publishing a private key. (Their modes on the worker are
  **not** currently tight, which was measured rather than assumed. That is a
  separate problem, and widening them further is not the fix.)
- **Never `containers/`.** The lab DB containers bind-mount their data out of there and it belongs
  to the database users inside them (postgres is uid 999). See the note in `copy_bundle`.

Two backstops behind it: `config_admin._atomic_write` preserves the original mode and owner so the
drift does not start, and a file that exists but cannot be read **aborts** the deploy
(`WorkerConfigUnreadable`) instead of being treated as absent. Absent means there is nothing to
merge; unreadable means there may be everything to merge and the next step destroys it.

**Deleting an override on the master does not delete it on the worker**, and that follows from the
same rule: the worker owns `metrics.metric_overrides`, so the merge reads its copy back and the
edit is undone on both sides. On 2026-08-05 two `DATABASE_CHECKDB` overrides were removed from
the master, deployed, and were back in `data/db_instances.json` before the image finished
building. Clear an override where it was written — `metric-toggle --state on` on the worker, or
`/spbot_metric_toggle` — and then on the master, so the next merge finds nothing to restore.
`--state on` removes the entry rather than setting `enabled: true`, precisely so there is nothing
left for the merge to carry.

Each file keeps the indent it already uses — 1 space for `db_instances.json`, 2 for the Telegram
files, 4 for the SQL ones — so a two-line merge does not land as a whole-file reformat.

### The merge is opt-in — `--merge`

**Since 2026-08-11 a deploy is master → worker by default**, and everything in this section runs
only when `--merge` is passed. `--no-merge-worker` is kept as a no-op so existing runbook lines do
not break.

Both directions destroy work, which is why the choice is now explicit and `deploy` prints which
one it is about to run:

| Without `--merge` (default) | With `--merge` |
| --- | --- |
| Anything registered or toggled through the bot since the last deploy is **deleted** | The master **loses** at `db_instances.json` `metrics.enabled`, `disabled_collector_types`, `metric_overrides`, `off_notes`, and `report_policy.disabled_metric_codes` |

> The old default exists because of a real loss. On 2026-07-31 an operator added a SQL task through
> `/spbot_add_sql`; a deploy minutes later shipped the master's `sql_targets.json`, which did not
> have it, and the task was gone. It was rebuilt only because `sql_runs.run_key` happened to
> record the resolved server/service/instance/credential.
>
> The new default exists because of the other half of that trade. The worker owning
> `metric_overrides` made the master **un-editable** there: a severity map written on the master
> and deployed was replaced by the worker's copy — over the master's own file, before the build —
> so the edit vanished from both sides with nothing said. Downgrading six standing alerts on
> 2026-08-11 hit it, and the workaround (write it on the worker, then merge it back) is not
> something anyone should have to know.

So: **pass `--merge` when the bot has registered something since the last deploy**, and leave it
off when you are shipping a deliberate master-side change.

### Pulling explicitly

`worker-pull-data-config` still does it on demand (master-initiated; no reverse credentials
on the worker) — useful to sync without deploying, or to take the worker's copy of a file
wholesale rather than merging it:

```bash
# Pull the worker-owned config files (overwrite) AND mirror new *.sql scripts back:
python -m dbabrain.control.cli worker-pull-data-config --key-base64 <KEY> \
  --writeback-config --include-sql
```

- `--writeback-config` — preset that pulls `sql_commands.json`, `sql_targets.json`, and
  `app_commands.json` with `--overwrite` (the files the worker mutates at runtime).
- `--include-sql` — mirrors the worker's `assets/` tree (`*.sql`) into the master's `assets/`, creating
  subfolders as needed (only `*.sql` files are fetched; existing files are skipped unless
  overwriting).
- `--all-json` / `--files` / `--dry-run` / `--overwrite` continue to work as before; the default
  (no flags) still pulls only the docker-db connection registry, so existing behaviour is
  unchanged.

Since `deploy --merge` merges the files above, running this by hand is only needed to
sync without deploying, or to overwrite a master file with the worker's copy outright. The
`assets/` mount is read-write on the worker (`docker-compose.runtime.yml`) specifically so
runtime-added task scripts persist and can be synced.
