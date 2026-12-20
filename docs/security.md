# Security

**The toolkit sends nothing you did not switch on.** There is no telemetry, no usage reporting, no
update check, no crash upload. It connects to the databases and hosts *you* list in
`data/db_instances.json`; with a dbabrain key (1.0.0), once a day to `mcp.dbabrain.dev` to check that
key - the key alone, nothing about the estate - and when it is asked for or renewed; only if you
enable it and give it a bot token, to the Telegram API; and only if the assistant is used, to the AI
through dbabrain.dev (or a model's API on your own key). Nothing else.

**What makes that true is the absence of a bot token, not a setting.** With no token in the
encrypted secret store there is nothing to authenticate with and no message can leave; the sender
stops with an error naming the reference it could not find. A chat has to exist too — a level with
no chat in `data/telegram_groups.json` queues nothing.

`"enabled": false` in `data/telegram_config.json` is a **routing** switch: it is what producers and
the command side ask before they decide to notify. Measured on 2026-08-22, it does not gate the
sender — `send-queue` delivers whatever is already queued if a token and a chat id are present. So
if you have configured delivery and want it to stop, remove the token reference or clear the chat
map rather than relying on that flag alone.


---

## 1. What it needs on a monitored instance

Far less than an administrator, and that is worth insisting on: a monitoring pass that runs
unattended every five minutes should not be able to change the instance it is measuring.

### PostgreSQL

`pg_monitor` and nothing else. It is the role PostgreSQL ships for exactly this: the elevated
*read* of `pg_stat_*`, `pg_ls_*` and the size functions, with no write anywhere.

```sql
CREATE ROLE monitor_user LOGIN PASSWORD '<set outside source control>';
GRANT CONNECT ON DATABASE postgres TO monitor_user;
GRANT pg_monitor TO monitor_user;
```

Catalogue-only metrics work with less. No superuser, no extension.

### SQL Server

A login with `VIEW SERVER STATE` and `VIEW ANY DEFINITION` at the server level, plus `CONNECT` and
`db_datareader` on the databases you want reported on. `VIEW SERVER STATE` is what the dynamic
management views need; `VIEW ANY DEFINITION` is what the configuration and principal metrics need.

Two signals need a little more, and **a missing right drops only that signal** — the metric still
returns what it could read rather than failing the target: SQL Agent job status wants membership of
`SQLAgentReaderRole` in `msdb`, and the error-log signals want `EXECUTE` on `xp_readerrorlog`.

Server-metadata *export* is a different job with a different account. Reading every login's
password hash needs `CONTROL SERVER`, which is `sysadmin` in all but name — do not grant it to the
monitoring login. Run that export deliberately, as a DBA, and see
[`docs/13_common.md`](./13_common.md).

**The collector always connects to `master`.** The metric SQL issues its own `USE`. A target's
`service_name` is a *label* (`APPDB-PROD`), not a database — using it as the connection database
fails every SQL Server target at once, which is why the connection database is enforced in code
rather than left to configuration.

### Oracle

```sql
CREATE USER monitor_user IDENTIFIED BY "<set outside source control>";
GRANT CREATE SESSION TO monitor_user;
GRANT SELECT_CATALOG_ROLE TO monitor_user;
GRANT SELECT ON sys.v_$diag_alert_ext TO monitor_user;   -- alert-log signal only
```

`SELECT_CATALOG_ROLE` covers the data-dictionary and dynamic performance views the metrics read —
measured on 23ai: 27 of the 28 shipped Oracle collectors run with the first three statements alone.
Individual `SELECT` grants on the specific views work too and are tighter.

**The twenty-eighth is the alert log, and it needs the fourth line.** `LOG_RECENT_CRITICAL` reads
`V$DIAG_ALERT_EXT`, which is granted to `DBA` and **not** to `SELECT_CATALOG_ROLE` — so it fails
with `ORA-00942` on an account that reads every other view without complaint. As on SQL Server, a
missing right there drops that one signal rather than the target.

**Oracle 8i is not covered by that measurement.** `SELECT ANY DICTIONARY` did not exist before 9i
and `SELECT_CATALOG_ROLE` did not reach the `V$` views then, so a pre-9i instance needs the `V_$`
views granted individually — and in practice those targets are reached through the legacy bridge
with a DBA account already (see [`13_common.md`](./13_common.md) → `oracle_bridge`).

### MySQL

```sql
CREATE USER 'monitor_user'@'%' IDENTIFIED BY '<set outside source control>';
GRANT PROCESS ON *.* TO 'monitor_user'@'%';
GRANT SELECT ON performance_schema.* TO 'monitor_user'@'%';
GRANT SELECT ON mysql.innodb_table_stats TO 'monitor_user'@'%';
GRANT SELECT ON appdb.* TO 'monitor_user'@'%';   -- once per monitored database
```

Measured on MySQL 8.0.46: with exactly those grants, **eleven of the twelve shipped MySQL metrics
collect**. Three things about that list are not guessable, and two of them fail *silently*, which
is the failure mode worth spending a paragraph on — an under-granted account monitors nothing and
reports healthy.

- **`information_schema` cannot be granted and does not need to be.** `GRANT SELECT ON
  information_schema.*` is refused outright (`ERROR 1044`), even for `root`. Every account may read
  it; what it returns is filtered by what that account is *otherwise* allowed to see. So the last
  line above is the one that matters: without `SELECT` on a monitored database, that database is
  simply absent from `information_schema.tables` and `schemata`, and `DATABASE_STATUS`,
  `STORAGE_DATA_FILE_SPACE` and `DATABASE_DATA_SIZE` return **no rows and no error**.
- **`PROCESS` is what makes other accounts' work visible.** Without it `information_schema.
  processlist` returns your own session and nothing else — measured: 1 row where the instance had
  4 — so `QUERY_LONG_RUNNING` reports nothing while a query runs for an hour. `innodb_trx` is the
  loud one: it raises `ERROR 1227` instead of filtering.
- **`mysql.innodb_table_stats` is in neither obvious schema.** `MAINTENANCE_STATISTICS_AGE` reads
  it, and it lives in the `mysql` catalogue rather than in `information_schema` or
  `performance_schema`.

`SELECT` on `performance_schema` is read by one metric, `PERFORMANCE_WAIT_STATS`, and that one
does fail loudly without it. Nothing shipped reads replication status, so no replication privilege
is needed.

The twelfth metric is `LOCK_BLOCKING_SESSIONS`, and no grant fixes it: it reads
`information_schema.INNODB_LOCK_WAITS`, which MySQL **removed in 8.0** (verified working on 5.7.44,
`ERROR 1109` on 8.0.46). Read a failure of that metric on 8.0 as a version problem, not a
permission one.

**MariaDB is not covered by that measurement.** It keeps `INNODB_LOCK_WAITS` far longer than MySQL
did and its privilege names diverge; treat the list above as a starting point there and check the
metric results rather than assuming.

### The machine, not the database

OS-level metrics (CPU, memory, disk, uptime, listening ports) need a shell on the machine, declared
per target in `cmd_access` as `ssh` or `winrm` with its own credential. An account that can read
those facts is enough; the maintenance operations that need more are separate, confirmed, and
opt-in.

Two refusals are built in rather than documented as advice:

- **`cmd_access.method: "local"` with a remote `host` is refused.** It would run the command
  wherever the process happens to be and report that machine's CPU under the remote machine's
  name — a wrong answer that looks exactly like a right one.
- **One broken target does not abort a scan.** A malformed `cmd_access` is recorded against that
  target. A single mis-configured entry costs one target, not the whole estate's monitoring.

---

## 2. Secrets

### The store

Passwords, tokens and passphrases live encrypted in `data/encrypted_secret_text.json`. That file
is safe to commit: it holds ciphertext, a random per-file salt, and the key-derivation parameters,
and nothing else.

| | |
| --- | --- |
| Key derivation | PBKDF2-HMAC-SHA256, 200,000 iterations, random per-file salt |
| Encryption | Fernet — AES-128-CBC with an HMAC-SHA256 authentication tag |
| Passphrase | Supplied at run time. **Never written to disk, a log, or the store.** |

The plaintext source you edit is `secrets/secret_text.json`, a flat map of reference → value. It is
git-ignored and stays that way. Re-encrypt after every change:

```bash
python -m dbabrain.control.cli encrypt-secret-text --key-base64 "<base64-passphrase>"
```

The command verifies a decrypt round-trip before writing, so a bad file never reaches disk. It
**refuses to run with no passphrase** rather than guessing one: encrypting under the wrong
passphrase produces a store that decrypts nowhere, and the round-trip check cannot catch it — it
verifies against the same wrong key.

`--key-base64` is not extra security. Base64 is not encryption; it exists so that `$` and `#` in a
passphrase survive a shell. The encrypted file is exactly as safe as the passphrase behind it.

### How a secret is named, and how it is resolved

Configuration never carries a secret value. It carries a **reference** — `password_ref`,
`secret_ref`, `authentication_info_ref`, or `password_env`, the old spelling of `password_ref` —
and the reference is resolved at use time:

1. for a database login the apps read from `users.json`: an environment variable of that name, if
   set, then the encrypted store - the operator's own configuration names these refs;
2. for anything a **request** names - an SSH or WinRM login, an SRE config's password, a
   `run-sql` connection: the secrets the caller hands over only, **never the environment**
   (0.26.0, owner decision G3.5). A request could name any variable, the node's passphrase
   included, and have it sent to a host of its choosing. No reference may name one of the node's
   own keys (`DBABRAIN_SECRET_KEY`, `DBABRAIN_KEY_BASE64`, a bot token) anywhere.

That order is the escape hatch: an organisation that keeps secrets in an external manager injects
them as environment variables and never uses the built-in store at all.

A reference that configuration names and neither source carries **raises**. A store the tool
cannot authenticate to must fail loudly, not connect as nobody.

Name a reference after the thing it opens, not after the person who holds it. An account handed
over keeps its reference; one named after somebody has to be renamed across every file the day
they leave.

### Where secrets are *not* written

- **Not in argv.** Any request carrying a password is passed on **stdin**, never as a command-line
  word — argv is world-readable in the process table on every machine this runs on.
- **Not in logs.** Connection strings are built in two forms: a password-free one that is what
  gets logged and reported, and a resolved one that exists only at the moment of connecting.
  Store declarations travel with a `redact()` form for error messages.
- **Not in the runtime store - except sealed.** The store holds run history, measurements and
  findings, and two kinds of key material **encrypted with the passphrase**: the repository's age
  keys (`repository_keys`, the private half of each) and the SQL Server backup certificates
  (`backup_certificates`, `.cer` + `.pvk`). No password, no token. Changing the passphrase therefore
  has to re-seal those rows too - see *Changing the passphrase* below.
- **Not in metric output.** The collectors deliberately do not emit SQL text, `archive_command`,
  passwords or connection strings.
- **Not in the image.** The container carries the code. Configuration, `data/` and the passphrase
  arrive at run time, which is what lets one image serve several estates and means an image is not
  a copy of your credentials.

### Losing the passphrase

The encrypted store cannot be recovered without it - nor the repository's age keys and backup
certificates sealed with it in the runtime store, so neither the encrypted backups (without the
offline recovery key, docs/08) nor the certificate-protected SQL Server backups restore. Treat it as
the root password it effectively is: hold it where you hold root passwords.

### Changing the passphrase (1.0.0)

**Everything the passphrase opens moves together, or nothing does**: the secret store(s) and every
active row of `repository_keys` and `backup_certificates` - and, since 2.3, the node's registration
(`mcp_node_registration`) and, since 2.4.0.1, its data identity (`mcp_node_data_identity`). `control rotate-passphrase` does it for a
master and its worker (plan first, then `--apply` - docs/11): each active row is copied into a new row
sealed with the new passphrase, and the old row is **kept, retired** (`retired_at`, `replaced_by`) - never
rewritten, so the trace stays; a file encrypted under a retired key id is opened through the active row.
Afterwards the old passphrase opens only the retired rows and copies taken before (git history, VM
snapshots) - rotate the secrets themselves too if those copies are a concern.

**Do not re-encrypt the secret store alone** (`encrypt-secret` with a new passphrase): the age keys and
certificates in the runtime store stay sealed with the old one, and the next offload, restore or proof
cannot open them. **On a single node there is no command for this yet** - keep its passphrase, or move
the node under a master (`control rotate-passphrase`).

### The worker's passphrase (1.0.0)

A login on the worker's machine must not yield the passphrase:

- **Not in Docker's configuration.** The container's environment is kept in clear on the host's disk
  (`docker inspect`); the worker's compose names only `DBABRAIN_UNLOCK_FILE` (a tmpfs path). The daemon
  starts **locked** after every start, restart and reboot and runs nothing until the master writes the
  passphrase there (`control unlock-worker`); it reads the file, deletes it, and keeps the passphrase
  only if it opens the store (docs/03). A restart therefore needs the master: run `unlock-worker`.
- **Not on a command line.** `worker-status` and `worker-run` hand it to the one command that needs it
  on stdin, never on the host's argv.
- **SSH keys sealed.** Every private key in `data/ssh_keys/` is encrypted in OpenSSH's format with a
  random passphrase of its own, held in the secret store (`seal-ssh-key`, docs/13); a copied key file
  opens nothing. The master logs into the worker with such a key, and the worker's sshd refuses
  passwords.
- `control worker-status` ends with the **secret hygiene** checks (docs/11) - names and modes, never
  a value.
- **dbabrain.dev collects none of your data** (1.0.0). A dbabrain key has two jobs only: to
  authenticate the node, and to relay its assistant's AI turns. dbabrain.dev keeps what those need -
  the email, the key's SHA-256, its term and state, and per AI turn the model, tokens and cost - and
  **never a question, an answer, or anything from the databases**; a question and what the assistant
  read to answer it pass through to Anthropic and are not stored. The databases, their logins and
  their data never leave the node except inside such a question, when the assistant is used.
- **dbabrain.dev's secrets are never on a node** (1.0.0): the AI relay's Anthropic key and the key
  that signs dbabrain keys live only on dbabrain.dev. A node holds its own dbabrain key, in its
  encrypted store.

---

## 3. Authorisation for dangerous operations

Some operations take a machine or a service down. Two independent files gate them, and they answer
different questions on purpose:

| File | Question |
| --- | --- |
| `telegram_support_commands.json` + `telegram_users.json` | **Who may ask.** Both the person's clearance and the chat's clearance must allow the command. |
| `emergency_operations.json` | **How hard it is to confirm**, once asked. |

The second knows nothing about chats, which is what makes it apply equally to a chat message, a
scheduled run and someone typing at a shell.

| Level | Confirmation |
| --- | --- |
| 100 — takes a machine or service down | Two answers: `yes`, then **the target's own identifier typed out**. That cannot be given from muscle memory, and a payload written for one host is rejected by another. |
| 50 — no downtime, large blast radius | One typed `yes`. |
| 0 — read-only or self-contained | None. |

Each operation also carries an `effects` list, written for the person reading the prompt at 3am:
what actually happens, not what the command is called.

---

## 4. The audit trail

Everything the toolkit does is recorded in its own store, and the store is a database you can
query.

| Table | Records |
| --- | --- |
| `job_runs` | Every scheduled command: when it started, how it ended, and what it said. |
| `metric_results` | Every measurement, with its target, metric, status and value. Archived rather than deleted. |
| `sla_runs`, `sla_results` | Every objective evaluation and its verdict. |
| `backup_restore_history` | Every backup and every restore, with what was verified and when. |
| `telegram_send_messages` | Every message queued and its delivery state. |
| `config_items` | The mirror of your configuration files, so a change made through the console is a row with a history. |

Log files under `logs/` carry the same events per scope, with a daily archive.

The reason this is a security property and not just an operations one: **a change made through the
web console or the bot leaves a row, and so does a failure to make it.** An operation nobody can
account for afterwards is a worse problem than an operation nobody was allowed to run.

---

## 5. Running with no outbound network access

Every capability except message delivery and the AI assistant works with no route off the machines
you monitor - the ones that need a dbabrain key given one copied in (the last paragraph below).

- **Metrics, reports, SLA validation, backup and restore** connect only to the targets in
  `db_instances.json`.
- **Delivery** sends nothing until a bot token is stored and a chat has a level (`"enabled"` in
  `data/telegram_config.json` ships `true`, and is a routing switch - see the top of this page).
- **Reports are files.** They are rendered under `runtime/reports`; the web host serves them from
  disk and generates nothing. It can be left off entirely.
- **Installation** needs PyPI once, or a wheel you carry in. The container image needs a registry
  once. Neither is a runtime dependency.
- **The test suite is offline** — no database, no network, no delivery. That is what lets it run
  anywhere, and it is checked rather than promised.

- **The AI assistant** (0.34.0, `data/ai_assist.json`) ships switched on since 1.0.0 and answers
  nothing until the node has a dbabrain key; `"enabled": false` turns it off. It reaches
  `mcp.dbabrain.dev` (`provider: dbabrain`, the relay to the model's API), or `api.anthropic.com`
  on your own key (`provider: anthropic`, set by `ai-key`), **outward only**: tools run on the node
  and their results go up in the next request, so nothing on the internet ever connects in. What leaves is the question, its
  context, the conversation so far and what the read-only tools returned - **redacted of every value
  in the encrypted secret store** and of password/token shapes. Its tools are the MCP server's that only
  read (2.6.0.5), held to `mcp_tools.json`: tables on `store_blocked_tables` are never read, and below the
  admin level only its open tables. Rows `read-store` or `read-instance` returns do leave: that is the tool's
  purpose, and `mcp_read_tools_enabled` switches them all off.
- **No public IP, no inbound port, no server** for any way a model reaches the estate (0.39.0 - the
  operator, 2026-11-14: *say clearly in the docs which path, whether a public IP or a server is
  needed*). The assistant: outbound HTTPS to `mcp.dbabrain.dev:443`, or `api.anthropic.com:443` on
  your own key (either through `http_proxy` in `ai_assist.json`). Telegram: polled outbound (`getUpdates`), no webhook. An MCP app on the same
  machine: stdin/stdout of a child process, no network from dbabrain. claude.ai through
  `mcp.dbabrain.dev`: one WebSocket the node opens outward (`dbabrain mcp connect`). Only
  `dbabrain mcp serve --http` listens, behind a bearer token, for whoever chooses to serve MCP
  themselves (`docs/16_mcp_app.md`).
- **No secret enters through MCP, and none leaves** (R52, 0.39.0). A request written by a model that
  carries a password, a key or a token is refused before it runs; the person types the secret on the
  node (`secret-set`, `ai-key`) and the model names it by its reference. Every answer is redacted.

**A node without a network** (1.0.0): metrics and their grading, scheduled SQL, the SLA checks and
the console run with no network at all, and so do the read-only tools of a local `dbabrain mcp serve`
(1.1.0). Reports, backup / restore, the SRE commands, the MCP server's destructive tools and the assistant need
the node's **registration certificate** (2.3), and `dbabrain mcp connect` a dbabrain key; both come from
dbabrain.dev - `key-request` (an email sign-in), `dbabrain mcp register` every 14 days at most - and need the
network for that. The certificate is then checked on the node (`lib/node_registration.py`: its signature, this
node's node_id and token, its term, its admin an active admin of the store) **and must have been confirmed by
dbabrain.dev within N seconds** (2.3, the operator 2026-12-17: *no exceptions, no fallback*): the node keeps
dbabrain.dev's signed `GET /node/status` answer (`dbbs1`, sealed in the node's row of the runtime store), about this certificate,
`active`, made no more than N seconds ago - N dbabrain.dev's, signed into the certificate (`contact_seconds`; a
certificate without it is invalid, and nothing runs). Until plan item 16 (2026-12-17) N was the node admin's word,
set with the `mcp contact-set` command - removed: an admin who could set N could make the check mean nothing; a new N
comes only in a new certificate (`dbabrain mcp register`). A check that cannot reach dbabrain.dev keeps nothing and is never "the last answer": the
kept proof ages out at N and the premium features stop, said. A node with no network therefore runs none of them
beyond N seconds after its last contact; metrics, the alerts' grading, scheduled SQL and the SLA checks go on. Telegram and the assistant need the network by their nature.

---

## 5a. What this tool does and does not defend (0.25.0 review)

**Secrets never travel as an argument.** The passphrase reaches the daemon and its children in
`DBABRAIN_SECRET_KEY` only; SQL Server logins reach `sqlcmd` in `SQLCMDPASSWORD`; batches that carry
the backup-encryption password go on stdin (Linux) or a private temp file (Windows); SRE commands
that carry a password run as a script on stdin; a recovered console password is printed, not
logged. A password typed to the bot is redacted in the store and deleted from the chat (the bot
needs "delete messages" rights in a group). The secret stores are written atomically, under a
lock, and created `0600`.

**The console.** Report pages need a console session (`reports_require_login`), with no directory
listing. Changes to what runs on the worker, or to who may do what, need admin level and the
password typed again. Logs are admin-only. Estate data embedded in a report cannot close its
`<script>` block, and the login sends a user only to a path on this site.

**The confirmation gate prevents accidents; it is not the security boundary.** A request can make
an operation harder to confirm, never easier, and cannot name the node's own keys as a password.
But `assume_yes` exists for automation, so whoever can run `python -m dbabrain.common.cli` with the
node's data and passphrase can do what the tool can do. The boundary is who can run it: OS
accounts on the node, the console's levels, the bot's levels (free-SQL bot actions are level 50
and 100).

**Transport: the defaults trust whatever answers; a switch per hop verifies it** (0.26.0, review
notes B5.5). The defaults stay because a lab estate connects with them - the worker's own store, for
one, refuses TLS today - but nothing about production is a lab:

| Hop | Default | To verify the machine |
| --- | --- | --- |
| SQL Server (metrics, `run-sql`) | `Encrypt=optional`, then plaintext; any certificate trusted; pymssql as a last resort | `"sqlserver_tls_verify": true` on the instance in `db_instances.json`: `Encrypt=yes;TrustServerCertificate=no`, ODBC Driver 17/18 only, no fallback. Restore and backup steps connect as before. |
| PostgreSQL store | `sslmode=prefer`, which connects without TLS (the setting was read and never passed to pg8000 until 0.26.0) | `"sslmode": "verify-full"` (or `verify-ca`, `require`) in the `postgresql` block of `data/store_config.json`; the system trust store, or `SSL_CERT_FILE` |
| WinRM | HTTP on 5985; with `ssl`, any certificate | `"ssl": true, "cert_validation": true` in the target's `cmd_access` |
| Vault certificate fetch | TLS verified | `certificate_api_verify_tls: false` turns it off, and says so on every fetch |

The session cookie of the console crosses the network in clear while the listener is plain HTTP:
put TLS in front of the console and set `cookie_secure: true` in `webhost_config.json` (`docs/12`).

**Not yet defended - know these before production** (review notes B5.1, F10.2):
- SSH host keys are verified only when `DBABRAIN_SSH_KNOWN_HOSTS` names a file (0.35.0): pinned at
  first use, a changed key refuses (`SshHostKeyChanged`). Unset, every hop accepts whatever key
  answers. Two shell-out hops in the SRE app (`ssh -o StrictHostKeyChecking=no`) are outside it.
- Backup directories are made world-readable (`chmod -R a+rX`) so the copy can read them as the SSH
  user. Restrict the hosts' local accounts accordingly until this changes.

### A changed build and the data key (2.4.0.1)

The premium features (reports, backup / restore, SRE, the MCP tools that change something, the assistant) run only
on a registered node. dbabrain is open source, so a copy with the check taken out is a few lines away; two layers
make that **costly and visible, not impossible** (the operator, 2026-12-18; `docs/16`):

- **The build is recorded.** A node states the digest of its package files (`lib.build_digest`) when it registers
  and at each status ask; dbabrain.dev records it as stated, and its operator compares it on the master with the
  wheel PyPI publishes for that version - the wheel held to PyPI's sha256 - and records `release`, `changed` (naming
  the files) or `unknown_version` back. Until then it is `stated`. Nothing is refused because of it. What it does not
  see: a copy changed to *state* the published digest states it, since the digest is the node's own word; and a
  `.pyc` inside `__pycache__` is not measured (Python writes those), so a changed one beside an unchanged source
  goes unseen.
- **The data key.** Each certificate hands the node a fresh key, wrapped with age to the node's own data identity,
  which is sealed in its store with the passphrase. The catalog facts a restore, a prune or a release acts on are
  signed with it as they are written (`db.data_signing`, since 2.4.0.1 phase 2.3: a backup file's row and hash, a late
  checksum, a repository copy and the source's release, a proven copy, an RMAN chain, a correction, a restore's plan),
  so a catalog written by a copy that never registered does not verify on a registered node, and a row copied from
  another node does not verify here. A node that cannot sign writes nothing - the backup/restore door refuses first.
  Whoever holds the node's store and passphrase holds its keys - the same boundary as the rest of this section.
- **The rows written before, and what reads them.** The rows a node wrote before 2.4.0.1 carry no signature; they are
  signed once (`backup_restore catalog-sign-existing`), on the admin's word - **the migration trusts the catalog as it
  is at the node's first key**, and records how much it trusted: every count, and each row refused (a broken hash
  chain) for ever. Then a restore, a copy, a prune and a release act on a row only when it verifies (rule R61): the
  copy gate refuses the run before it touches a file, a delete keeps the file and says why. The backup files
  themselves are never touched - a row that does not verify leaves its file restorable with the engine's own tools.
- **Where the comparison runs.** Measuring a published wheel (about 4.7 MB, 1,000 files) takes several hundred
  milliseconds of CPU - more than the 10 ms a request of the free Cloudflare Workers plan dbabrain.dev runs on - so
  the Worker only records what a node states, and the operator's master compares (`connector/compare_builds.py`,
  with the operator's token). A verdict is therefore as fresh as the master's last run: between runs a new build
  stays `stated`, and nothing about it is judged.

## 5b. Rebuilding after the worker is lost or untrusted (0.35.0)

The runbook for an attack that took the worker, or left it in doubt (1.226, the plan of
2026-10-29, A3.8). The old node is never repaired in place: a new node is built from what was kept
off it, and the old one is read only as evidence.

**What has to exist before the day it is needed.** The rebuild uses these three things and nothing
else:

| What | How it is made | Where it is kept |
| --- | --- | --- |
| The configuration | `dbabrain export-data '{"bundle": "<name>-bundle.json"}'`, after every deliberate change | off the estate. The bundle is a credential: it names hosts and accounts and carries the secret store as ciphertext |
| The runtime store (catalog, lockdowns, run history) | a backup entry of its own: the store is a PostgreSQL database like any other | off the host the store runs on |
| The passphrase | written once, by a person | **offline, and never beside the bundle**. Without it, the bundle's secrets cannot be read. With it, whoever holds the bundle has every password |

**The rebuild, in order:**

1. **Turn the lockdown on** on whatever node still answers (`/spbot_lockdown on`, or
   `control.cli lockdown on`), so that no node prunes, deletes or overwrites while you work.
2. **A new host**, installed from the published package or image, never copied from the old one.
3. `dbabrain import-data '{"bundle": "...", "plan_only": true}'`: every entry's checksum is checked
   before anything is written, so an edited bundle changes nothing. Then run it again without
   `plan_only`, and set `DBABRAIN_SECRET_KEY` from the offline copy.
4. **Restore the store** from its backup into a new database, and point `data/store_config.json`
   at it. Run `dbabrain.db.cli check`.
5. `backup_restore catalog-verify-chain`: a broken chain means the store copy was edited, so take
   an older copy. Then run `restore-candidates --backup-id <entry>` for each database to be
   recovered, and restore from a chain that is both `verified` and `before_first_signal`.
6. **Rotate every credential the old node held** (`common.cli rotate-password`), then re-encrypt the secret
   store. The bundle carried them, and so did the old node.
7. Turn the lockdown off only when the hosts are clean: `off` asks for a note saying how you know.

**Not yet:** a vault no node can delete from (V-1, decision D2). Until it exists, "off the estate"
is wherever the operator keeps it by hand. The daily copy of each catalog chain's head into the
vault, which makes step 5 hold even against an attacker who rewrote the whole store, waits on the
vault too.

## 6. Reporting a vulnerability

Do not open a public issue. Follow [`SECURITY.md`](../SECURITY.md).
