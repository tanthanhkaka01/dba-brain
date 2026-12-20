# Runtime Store

## Purpose

The Runtime Store is the central state layer for `dbabrain`. It stores operational history for app commands, SQL tasks, metrics, reports, Telegram messages, the Telegram send queue, SLA runs and backup restore history.

It runs on **PostgreSQL or SQLite**, chosen by one key in `data/store_config.json`. Nothing else in the codebase decides it: every store class goes through `dbabrain/db/backend.py`, and no app opens a database connection of its own.

> This is the store dbabrain keeps its **own** data in. The databases dbabrain *monitors* are unrelated and live in `data/db_instances.json`.

**SQLite is the right start** — it needs nothing installed, and a first install should not begin by
provisioning a database for the tool itself. **PostgreSQL is the right answer once the store
matters**: more than one node writing to it, or history you want to outlive the machine. A busy
estate reaches millions of `metric_results` rows within months, at which point this is production
data and wants a real server behind it.

Switching is one word in `data/store_config.json` plus a migration (see [Migrating SQLite to PostgreSQL](#migrating-sqlite-to-postgresql)). Both sections
stay in the file afterwards, fully specified, so switching back is not a rediscovery of host, port
and credentials.

**A leftover `runtime/dbabrain.sqlite` after a cutover is a trap.** It still exists, it is no longer
written to, and reading it gives stale answers that look current. Ask a node what it is actually
writing to rather than inferring from a path:

```bash
python -m dbabrain.db.cli --config config.json store-info
```

### `runtime_nodes` — which clock each node is on

One row per node, keyed by `node_id`, upserted by
`python -m dbabrain.db.cli --config config.json timezone --record` and by the daemon at start-up.
(Without `--record` it reports and writes nothing, and opens no store - `common.cli timezone` did
that until 0.24.0 and went, one command per job: rules R43.)

**`timezone --set <ZONE>`** writes the zone into `config.json` and reports the clock it resolves
to. **It does not change what is stored.** Every timestamp the store writes is UTC — see
`POSTGRES_UTC_NOW` — and elapsed-time arithmetic (`repeat_interval`, `retry_interval`,
stale-running) subtracts those instants in UTC, so it is offset-safe whatever this is set to.

What the setting decides is the *hour* half of a `time_window`: `from_hour`, `to_hour`,
`from_day`, `to_day`. `display_now()` is UTC converted into this zone, and that is what SQL tasks,
backup/restore, metrics and the reports evaluate their windows against; it is also the clock
reports and messages print in. So any zone is a correct answer, as long as the windows are written
for the one chosen — and two nodes on different zones run the same window at different moments,
with nothing in either config mentioning the other.

`init` ships `UTC`; state the zone you mean rather than inheriting it. The name is validated before
it is written, because an unknown zone does not fail loudly, it falls back, and a node quietly on
the wrong clock is the one fault a `time_window` cannot be told from "never due".

| Column | Holds |
| --- | --- |
| `timezone` | the **setting**, as declared: `Asia/Ho_Chi_Minh` or `+07:00` |
| `utc_offset_minutes` | the **snapshot** it resolved to, true as of `updated_at` |
| `tz_abbreviation`, `node_role`, `hostname`, `app_version` | context for reading the row |
| `first_seen_at` | survives every later report — when a node joined is history |

Both the setting and the offset, because under daylight saving the second changes twice a year and
only the first can be written back into a config file. Neither derives from the other in SQL.

It exists because a master and a worker share one store and each reads its own `config.json`.
Nothing else in the store could answer "is the estate on one clock?", and a `time_window` firing at
the wrong hour on one node is indistinguishable from a schedule that was never due.

Every timestamp in this table — including the one recording the display zone — is UTC, like every
other column in the store. See `docs/14_lib.md` §Timezone for why that line must not move.


### Who may touch the store

| Layer | Rule |
| --- | --- |
| `dbabrain/db/store.py` — `DbaBrainStore` | owns `schema_meta`, `runtime_nodes`, `job_runs`, `sql_runs`, `reports*`, `telegram_*`. Since 2026-10-03 composed of one mixin per table family - `store_job_runs.py` (job runs, runtime nodes, the archive), `store_telegram.py`, `store_reports.py`, `store_sql_runs.py` - with `store_base.py` (run claims, archive columns, `utc_now_text`) and `store_schema.py` (`SCHEMA_SQL` and the migrations); `store.py` keeps the constructor, `initialize` and `connect`, and re-exports every name it used to define |
| `dbabrain/db/metric_store.py` — `MetricStore` | owns `metric_runs`, `metric_results`, `metric_results_archive`, `target_health` |
| `dbabrain/db/sla_store.py` — `SlaStore` | owns `sla_runs`, `sla_results` |
| `dbabrain/db/backup_restore_history.py` — `BackupRestoreHistory` | owns `backup_restore_history` |
| the other `dbabrain/db/` stores — `ConfigStore`, `WebAuthStore`, `RunRequestStore`, `BackupCatalogStore`, `AiAssistStore`, `CertificateVault`, `RepositoryEncryptionStore`, `LockdownStore` | each owns the tables its section below names |
| `dbabrain/db/node_certificate.py` (2.3) | `mcp_node_registration`: everything the node holds from dbabrain.dev - node token, linked account, server record (`dbbu1`), certificate (which carries the contact window N, dbabrain.dev's), signed status - in one envelope sealed with the store's passphrase, beside the node_id (`held`, `hold` - written over the version read, read back and compared; `keep_status` asks `/node/status` at the server record's address, verified on every read; `server_here`). With the users (`mcp_requests`) it answers the gate of every premium feature (`gate_here`, `node_standing`) - `lib.node_registration` decides. Only the store the node's own `config.json` names (beside `data/`, or the default for the default `data/`); a store that does not open refuses with why ([03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23)) |
| `dbabrain/db/data_keys.py` (2.4.0.1) | `mcp_node_data_identity`, `mcp_node_data_keys`, `mcp_node_builds` (schema 11): the node's age data identity - made once by `recipient` at `dbabrain mcp register`, sealed with the store's passphrase, re-sealed by a passphrase change; the keyring - each data key a certificate handed the node, kept by its dkid with that certificate after `checked_data_key` opened it with the identity and held it to its dkid (`keep`, `dkids` for the gate, `load` opens every key again into memory - the key itself is never written); and dbabrain.dev's word on the build the node states at each status ask (`record_build_answer`, a row per change; `build_report` for `db.cli node-status`) - recorded only, it decides nothing ([16](./16_mcp_app.md#the-build-and-the-data-key-2401)) |
| `dbabrain/db/data_signing.py` (2.4.0.1) | no table of its own: the signatures the catalog's writers keep beside each fact a restore acts on (catalog schema 26, seven `*_sig` columns), made with the node's data key opened from the node's store (`signer_here`) - one place that names each fact's fields |
| every other module | **must not open a connection.** Call a store method. |

**All four now live below the apps.** They did not always: `MetricStore` moved out of `metrics/`, and `SlaStore` and `BackupRestoreHistory` out of their apps on 2026-08-11. A store class inside an app is shared API in a place nothing else may import from, and the cost was concrete — `db/cli.py` composes the schema from all four, so it had to import *up* into `sla` and `backup_restore`, the one standing exception in `tests/tree/test_import_boundaries.py`. Each old path keeps a re-export shim, and no DDL or schema version changed in the move, so a deployed store needed no migration.

That last table row is enforced by convention, and it is worth keeping: four modules used to call `sqlite3.connect()` themselves — `jobs/status.py`, `reports/inventory_health.py`, `reports/server_report.py` and `control/worker_status.py`. Each worked only because the store happened to be SQLite, and together they were four copies of "read `metric_results`" that had already drifted apart. They now call `MetricStore.fetch_freshness()`, `fetch_health_metrics()` and `fetch_server_series()`. The last three raw queries in app code — the backup-health report's evidence rows, its daily guard and the alert dedupe check — became `MetricStore.fetch_results_since()`, `DbaBrainStore.report_exists_on_local_date()` and `DbaBrainStore.recent_alert_exists()` on the same date. If you need a new read, add a method to the owning store class rather than opening a connection.

Two reads of 2.1.0 serve the metrics that need an earlier result (plan `audits/20261211_plan_metrics_read_from_the_store.md`): `MetricStore.fetch_reads` - the newest *n* reads of one metric by `target_id` or `server_id`, of the stated statuses and items, never a failed read, from the live table, answered by `ix_metric_results_target_metric_time` / `ix_metric_results_server_metric_time` - is the one read behind a metric's `store_reads` ([04](./04_metrics_engine.md#store-reads-a-metric-that-reads-earlier-results-210)); `MetricStore.reported_event_items` - which `event` items of a target's metric a level report already marked told (`daily_report_created`) - is what the reports tell an event once by. They replace `fetch_previous_read` and `stored_event_items`, the engine's own change and event reads until then.

To check nothing has regressed:

```bash
grep -rn "sqlite3.connect" --include=*.py dbabrain/ | grep -v "dbabrain/db/"
```

That should return nothing. `dbabrain/db/backend.py` is the only place a connection is opened; `schema_export.py` and `sqlite_to_postgres.py` are SQLite-specific tools by design.

## Backend Declaration

Which database the store uses is declared in one file:

```text
data/store_config.json
```

`backend` is the switch — `sqlite` or `postgresql` — and the section it names carries the full connection details for that backend. `dbabrain.lib.config.load_config` parses it into `config.store` (a `StoreConfig`), and `python -m dbabrain.db.cli node-status` reports the resolved backend so a node can be asked what it is actually writing to.

| Field | Meaning |
| --- | --- |
| `backend` | `sqlite` or `postgresql`. `postgres` is accepted as an alias. |
| `sqlite.path` | Store file location. Relative paths resolve against the tool root, so `runtime/dbabrain.sqlite` means `<tool_root>/runtime/dbabrain.sqlite` on every node. |
| `sqlite.connection_string` | `sqlite:///<path>` URL. Authoritative when set — the path is read back out of it, so the file cannot name two destinations. |
| `postgresql.*` | Host, port, database, schema, username, `password_ref`, sslmode, connect timeout, application name. `sslmode` means what libpq means since 0.26.0 - `require` encrypts, `verify-ca` checks the chain, `verify-full` the chain and the name; `disable`/`allow`/`prefer` (the default) connect without TLS, as every store did before, because the setting never reached pg8000 (review 0.25.0, B5.5). |
| `postgresql.connection_string` | Full URL with a `{password}` placeholder. Authoritative when set; otherwise built from the fields above. |

No password is ever written to this file. `password_ref` names a key in `data/encrypted_secret_text.json`, decrypted at runtime with `DBABRAIN_SECRET_KEY` and substituted into `{password}` by `StoreConfig.resolved_connection_string()`. The `connection_string` property is the password-free form and is what gets logged.

### Who creates what

The two backends are not provisioned the same way, and the difference is the first thing a new
install trips over.

| | SQLite | PostgreSQL |
| --- | --- | --- |
| The container (file / database + schema) | **dbabrain creates it** — the file and its parent folder, on first use | **must already exist** — dbabrain creates neither |
| The 37 tables `init` builds, their indexes and seed rows (and the few a feature's own store adds) | dbabrain creates them on first use | dbabrain creates them on first use |
| A login | none — whoever can read the file | **`username` + `password_ref`, both already in place** |

So on SQLite a path is the whole configuration. On PostgreSQL you point dbabrain at a database and a
schema that already exist, and it builds only the tables inside them. `StoreTarget.prepare()` is
where the asymmetry lives: it makes a directory for SQLite and deliberately does nothing for
PostgreSQL, because a `mkdir` there would leave a stray `runtime/` folder on every node.

An absent database is a clear failure at connect, not a silent creation — measured against
PostgreSQL 18.6 on 2026-09-07:

```
ERROR: Could not connect to PostgreSQL store postgres@host:5433/dbabrain_probe:
  'C': '3D000', 'M': 'database "dbabrain_probe" does not exist'
```

**A login has to be in place before any of this.** SQLite has none: the file is reached by
path, and whoever can read it is authorised. PostgreSQL needs three separate things, and none is
created for you:

| What | Where it lives | Missing it looks like |
| --- | --- | --- |
| `username` | `data/store_config.json` → `postgresql.username` | `28P01 password authentication failed for user "..."` |
| The password | `data/encrypted_secret_text.json`, under the name `postgresql.password_ref` gives | `Store password ref '...' was not found in the secret text under ...` |
| The passphrase that decrypts it | `DBABRAIN_SECRET_KEY`, or `--key` / `--key-base64` at run time | the same "not found" — a wrong key yields an empty store, not an error |

**A missing role and a wrong password look identical** — measured on PostgreSQL 18.6, an unknown
user gives `28P01 password authentication failed`, not "role does not exist". That is deliberate on
the server's side and it will not tell you which of the two it was, so check both.

The password is never written into `store_config.json`. Store it under its ref with `secret-set`, on
stdin (never on the command line, never in a file):

```bash
printf '%s' '{"ref": "DBABRAIN_STORE_PASSWORD", "value": "<password>"}' | dbabrain common secret-set -
python -m dbabrain.common.cli check-secret '{"ref": "DBABRAIN_STORE_PASSWORD"}'
```

Not `secrets/secret_text.json` + `encrypt-secret`: that replaces the whole store with the file, and on a
node built by command (`instance-add`, `secret-set`, `key-request`) the file holds none of those secrets -
`encrypt-secret` refuses it since 1.5.0 ([`13_common.md`](./13_common.md), *Storing one secret*).

The role also needs rights on the objects it was pointed at — `CONNECT` on the database, and
**`USAGE` + `CREATE`** on the schema, because `init` issues DDL there. `USAGE` alone is not enough,
and the failure comes *after* a successful connect, which reads like a bug in the toolkit rather
than a missing grant. Measured with a role granted `CONNECT` + `USAGE` but not `CREATE`:

```
ERROR: 'C': '42501', 'M': 'permission denied for schema brain_ops'
```

`create-store-database` is the optional helper for when the login is allowed to create them. It is
idempotent, has `--dry-run`, and refuses a hot standby. Where a DBA provisions the database and the
schema instead, skip it and run `init` alone:

```bash
# only when dbabrain may create them itself; otherwise have the DBA do it
python -m dbabrain.db.cli --config config.json create-store-database

# always: build the tables in whatever database + schema store_config.json names
python -m dbabrain.db.cli --config config.json init
python -m dbabrain.db.cli --config config.json check --counts
```

**The schema name is free.** `dbabrain` is only what this repository's `store_config.json` happens to
say. Any identifier works and the tables land there rather than in `public` — including the two
JSON compatibility functions, which is why they are created inside the store's own schema — and a
blank `schema` means `public`. Measured with `"schema": "brain_ops"` on a fresh database:

```
brain_ops    29 table(s)
current_schema = brain_ops
```

One trap: if `postgresql.connection_string` is set explicitly it is authoritative and the sibling
fields are ignored, so its `options=-csearch_path%3D<schema>` has to name the schema you mean.
Leaving it blank and letting the fields build the string cannot disagree with itself.

### How one codebase speaks both dialects

`dbabrain/db/backend.py` is the whole of it. The store classes were written against `sqlite3` — ~69 `with self.connect()` blocks across the four of them, and ~370 `row["column"]` accesses package-wide — so branching at each site was never an option. Instead:

* **SQLite returns a real `sqlite3.Connection`.** No wrapper, no translation. The default path is byte-for-byte what it always was, so this work cannot regress an existing deployment.
* **PostgreSQL returns `PostgresConnection`**, which presents the same connection/cursor/row surface on top of pg8000 — the driver already shipped for Postgres metrics, so there is no new dependency.

Three properties of the two dialects kept that adapter small:

1. **pg8000 accepts `qmark` paramstyle**, so all ~128 `?` placeholders work untouched. It also means a literal `%` (`LIKE '%abc%'`) needs no escaping — the default `format` paramstyle would have required `%%` in every such query.
2. **Both engines implement `INSERT … ON CONFLICT … DO UPDATE`**, so the store's upserts port as-is.
3. Nearly every `strftime` in the codebase is **Python's** `datetime.strftime`. In SQL it appears only in 19 column `DEFAULT`s and one `UPDATE`.

What the adapter does translate:

| SQLite | PostgreSQL | Why |
| --- | --- | --- |
| `PRAGMA journal_mode`, `synchronous`, `foreign_keys`, `busy_timeout` | skipped | tuning with no equivalent; issued on every connection, so erroring would break every call |
| `PRAGMA table_info(t)` | `information_schema.columns` query returning `name` | **not** tuning — it is how six additive-migration sites ask "does this column exist?". Skipping it would report every column missing and re-`ALTER` columns that already exist |
| `strftime('%Y-%m-%dT%H:%M:%SZ','now')` | `to_char(now() AT TIME ZONE 'UTC', …)` | produces the byte-identical string the store writes from Python |
| `INTEGER PRIMARY KEY AUTOINCREMENT` | `BIGINT GENERATED **BY DEFAULT** AS IDENTITY` | `BY DEFAULT` so the migration can insert original ids; `ALWAYS` would reject them |
| `INTEGER` / `REAL` / `BLOB` (DDL only) | `BIGINT` / `DOUBLE PRECISION` / `BYTEA` | restricted to DDL so a query mentioning "integer" in a string literal is untouched |
| `cursor.lastrowid` | `lastval()` | session-scoped, and every `with store.connect()` owns its connection, so nothing else can move it |
| `json_valid()`, `json_extract()` | compatibility functions created in the store schema | `json_valid` is in 12 CHECK constraints; a regex rewrite would have to understand JSON path syntax. As functions, the store's SQL text stays valid on both engines |
| `substr(moment, 1, 16)` | `substr(timestamptz, int, int)`, a compatibility function (2.0.0) | the store cuts a moment to its day or minute on its UTC text; the function cuts the same text from a `timestamptz` |

`PostgresConnection` also mirrors `sqlite3`'s context-manager contract (commit on clean exit, roll back on exception) and additionally **closes** the connection — the store never reuses one after its `with` block, and PostgreSQL has a bounded `max_connections`, so leaving them open would exhaust the server.

### Typed columns (2.0.0, 1.504)

Every column is declared once, in the store's DDL, with its type and its limit - the operator,
2026-12-03: *PostgreSQL must not store text for a datetime column; every column with its type and a clear
limit*. Until 2.0.0 the DDL was SQLite's (588 bare `TEXT`, 247 `INTEGER`, 11 `REAL`) and PostgreSQL took it
as written.

| Declared | PostgreSQL | SQLite | Read back as (both) |
| --- | --- | --- | --- |
| `TIMESTAMPTZ` - every moment, UTC | `timestamptz` (the session runs in UTC) | `TEXT` | `YYYY-MM-DDTHH:MM:SS[.ffffff]Z` |
| `BOOLEAN` - every flag | `boolean` | `INTEGER` | `0` / `1` |
| `NUMERIC(p, s)` - money (18,8), durations (18,3), SLA percentages (12,4) | `numeric(p, s)` | `REAL` | float |
| `JSON` - every document column | `json` (not `jsonb`: its text is kept as written) | `TEXT` | its text |
| `VARCHAR(4000)` - names, codes, paths, states | `varchar(4000)` | `TEXT` | text |
| `TEXT` - free text only (an answer, an error, a command's output, a message) | `text` | `TEXT` | text |
| `INTEGER` | `bigint` | `INTEGER` | int |

SQLite gets the same DDL through `SqliteConnection` (a `sqlite3.Connection` that renders the type words of a
`CREATE`/`ALTER TABLE` as its storage classes; nothing else changes), so it runs as it always has. A
SQL literal compares a flag with `TRUE`/`FALSE`, which both engines read; an optional moment filter binds
`NULL`, never `''`, which is no `timestamptz`. Telegram's `message_date` is a moment since 2.0.0 (it held the
Unix time). New columns follow the same table: never a bare `TEXT` for a moment, a flag or a document -
`tests/db/test_every_store_column_has_its_type.py` holds it.

**A PostgreSQL store made before 2.0.0 is refused** by every store until it is moved (its `schema_meta.updated_at`
is still `text`):

```bash
# every dbabrain process that writes the store stopped first
python -m dbabrain.db.cli migrate-types            # reads: what changes, and what would not convert
python -m dbabrain.db.cli migrate-types --apply    # moves it; refused while a dbabrain session is connected
```

It compares the live columns against what this version makes - every store builds its schema into a scratch
`<schema>_typed_probe` beside the live one, dropped at the end - and counts, in one scan per table, the values
that would not convert (a moment that does not read as one, JSON that is not, a text past its limit). With
`--apply`: the restore moments written in other clocks are moved to UTC; the views are dropped; each table is
moved in one transaction and one rewrite (`''` becomes `NULL`, `0/1` false/true, a Unix time a moment; a text is
assigned, never cut); its partial indexes and 0/1 CHECKs are made again as the scratch schema has them;
`schema_meta` goes last; every store's `initialize` then puts back the views and functions. A table that fails
rolls back alone and is named, and the command run again goes on from there. Every changed table is rewritten
whole: measure it on a copy of the store first. A SQLite store has nothing to move; an older SQLite file keeps
the rows it wrote before (`LATEST`, Unix times) as they are.

**Or copy it into a new schema** and leave the old one as the way back:

```bash
python -m dbabrain.db.cli migrate-types --into dbabrain --apply [--replace]
```

Every store's `initialize` makes the typed store in that schema; each table is then copied into its twin in one
`INSERT ... SELECT` with the same conversions (its plain indexes and CHECKs set aside for the load and made again,
the foreign keys' triggers off - the rows come whole from a store that held them - the identity carried on from
the highest id). The restore moments are moved on a session copy of their two tables, so the source schema is
never written; `schema_meta` is the new version's own. `--replace` drops the schema first when it already holds
tables. The copy holds the rows of the moment each table was read: stop the writers for the one that is kept,
then point `data/store_config.json`'s `schema` at the new schema on every node.

### Schema initialization and concurrency

`initialize()` is called at the top of ~60 store methods. On SQLite that is a cheap no-op script against a local file; on PostgreSQL it is ~55 DDL statements over the network from **eight concurrent app-command processes**, and concurrent catalog writes fail outright with `tuple concurrently updated`. That put the daemon into a crash loop on the first cutover attempt. Three things now prevent it:

1. **In-process memo** — once per process per store.
2. **`schema_meta` version check** — the daemon's app commands are new processes every run, so the memo never helps them. One indexed `SELECT` answers "already built?" instead of running the DDL. Each store owns a version constant (`SCHEMA_VERSION`, `METRIC_SCHEMA_VERSION`, `SLA_SCHEMA_VERSION`, `HISTORY_SCHEMA_VERSION`, `CATALOG_SCHEMA_VERSION`, ... - one per store module); bump one when its tables or additive migrations change. The marker is the **newest** schema built (2.1, G-09): `record_schema_version` raises it and moves `updated_at` with it, and never lowers it - an older tree beside a newer one (a worker on 3, the master on 4) wrote the row over each other, and the date stayed at the row's first insert, so `MetricStore 4` read as written two days before any code said 4. `db.cli check` prints each owner whose marker is not this code's version: *code behind* (a newer tree built it; this one redoes its own `IF NOT EXISTS` DDL each process), *code ahead* (the next `initialize` builds it), *not built*.
3. **Session-scoped advisory lock** — serializes the DDL when it does run. It must be *session*-scoped: `pg_advisory_xact_lock` looked right and protected nothing, because `executescript` commits after each script and that commit released the lock mid-initialization.

`python -m dbabrain.db.cli init` passes `force=True`, which skips both guards — an explicit "build the schema" request should do the work, and it is the only way to re-run a repair on a store whose recorded version has not changed.

### Pitfalls this port hit, and what fixes them

Every one of these was found by running the real thing, not by reading code. They are listed because each is invisible on SQLite and fatal on PostgreSQL:

| Symptom | Cause | Fix |
| --- | --- | --- |
| `function strftime(unknown, unknown, unknown) does not exist` | SQLite's **three-argument** `strftime('%Y-…','now','-N days')` inlined in `archive_old_results`. The translator only rewrites the two-argument UTC-now form. | Compute windows in Python (`db.metric_store.cutoff_text`) and bind them. A guard test now fails if the three-argument form reappears in store SQL. |
| `relation "sqlite_master" does not exist` | SQLite's catalog probed directly to ask "does `metric_results` exist?". | `backend.table_exists()` — portable, uses `information_schema` on PostgreSQL. |
| `duplicate key value violates unique constraint "reports_new_pkey"` | The store's own table-rebuild migrations (gone in 2.3: a start never rebuilds a table) copied rows **with their ids**, which does not advance a `GENERATED BY DEFAULT` identity sequence (SQLite's `AUTOINCREMENT` counter does move). | `backend.resync_identity_sequences()` sweeps the schema at the end of `initialize()`. |
| `relation "telegram_command_messages_new" already exists` — permanent crash loop | The rebuild migrations did `CREATE <t>_new` → copy → drop → rename in **two transactions**. Die in between and the leftover wedges every later startup. | Then: `DROP TABLE IF EXISTS <t>_new` before creating. Since 2.89.92 (2.3) no start rebuilds or drops a table: a table not as built stops the start (`StoreTableNotAsBuilt`). |
| `column "claimed_at" … does not exist` during migration | `CREATE TABLE IF NOT EXISTS` silently leaves a pre-existing table with the wrong shape — here one a rebuild had recreated from an older column list. | The migration reconciles columns (`ALTER TABLE … ADD COLUMN`) before copying. |
| `cannot truncate a table referenced in a foreign key constraint` | Re-running the migration when FKs already exist. | Foreign keys are read from `pg_constraint` and dropped before loading — names cannot be reconstructed, because the store's rebuilds leave PostgreSQL-generated ones like `reports_new_report_type_fkey`. |
| `timed out` mid-`CREATE INDEX` | pg8000's `timeout` is a **socket** timeout on every operation, so `connect_timeout_seconds` silently became a statement timeout. | The socket returns to blocking once connected. |

**Before switching a node's backend, rehearse it.** Run the store classes and the real app commands against a scratch schema (`DBABRAIN_STORE_CONFIG` pointing at a config with a different `schema`), with several processes at once. Every failure above would have surfaced there in minutes instead of on the live worker — that check is what finally made the cutover clean.

Windows are compared against a cutoff computed in Python (`db.metric_store.cutoff_text`) rather than with `strftime('…','now','-N days')`. One of those queries passed the `-N days` modifier as a **bound parameter**, which no textual rewrite could have reached.

### Store CLI

`python -m dbabrain.db.cli` owns the PostgreSQL store's provisioning and the migration off SQLite:

| Command | What it does |
| --- | --- |
| `store-info` | Prints the resolved backend, connection string, SQLite path/size, and the PostgreSQL target. Read-only. |
| `init` | Creates/upgrades the schema on the **active** backend, by running `initialize(force=True)` on all eight store classes `db.cli` composes (`STORE_CLASSES`). `force` bypasses the memo and version guards, so it also re-runs repairs (identity-sequence resync). |
| `check [--counts]` | Connects to the **active** backend and reports table count, `schema_version`, and optionally rows per table. |
| `create-store-database` | Creates the PostgreSQL database + schema on the primary. Idempotent. Refuses a standby unless `--allow-standby`. |
| `create-app-login --role R --schema S --role-password-file F --role-password-ref K` | Gives **another tool** its own login and schema in the store's database. It creates the role (`LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE`) and schema `S`, owned by the role; grants `CONNECT` on the database; and sets the role's `search_path` to `S`. The role gets **nothing** on the store's own schema. Idempotent. The password is read from a JSON file, never from the command line, and is printed as `'***'`. An existing role keeps its password unless `--reset-password` is given. A superuser role, the store's schema, or `public` is refused. `--dry-run` prints the statements without running them. First use: `daily_assists` for `dba-runbooks/tools/daily-assists` (2026-11-04). |
| `migrate-sqlite-to-postgres` | Copies the SQLite store into it. `--dry-run` prints the generated DDL and per-table row counts without writing; `--delta` brings an existing target up to date instead of reloading; `--skip-data` resumes after a failure in the index phase. |
| `verify-migration` | Compares row counts per table between SQLite and PostgreSQL. |
| `snapshot-sqlite --output PATH` | `VACUUM INTO` copy of the live store — a consistent source for a migration. |
| `export-sqlite-schema` | Writes the SQLite structure JSON snapshot. |
| `flow-steps '<json>'` | (2.5.0, 2.2.0.5) The step lists of every backup and restore kind, in the backup catalog: `list`, `show` one kind or step, `set` one step or one kind (its match and whole list) as a new revision, `retire` a step no kind holds or a kind. JSON in (`input_flow_steps`, inline, `@file` or `-`), JSON out (`output_flow_steps`); a write is dry unless `apply`, and says `reason` and `by`. A list that would break a rule is refused by name. `dbabrain/db/flow_steps.py`; see *Schema 23* under the backup catalog. |

`init` and `check` never name a backend — they use whatever `store_config.json` declares, so the same two commands work on both. The same tree, switched only by `backend`, gives the same shape of answer:

```
$ python -m dbabrain.db.cli --config config.json check --counts     # live, backend: postgresql
backend: postgresql
target : postgresql://postgres:{password}@192.0.2.249:5433/db_ops?...
tables : 18
schema_version: 1
  backup_restore_history          513
  job_runs                    1043239
  metric_results              3414935
  metric_results_archive      2953846
  metric_runs                   22370
  ...
  telegram_send_messages        14388
```

`check` needs the passphrase (`--key-base64`, or `DBABRAIN_SECRET_KEY` in the environment) to
resolve `password_ref` — a PostgreSQL backend cannot be inspected without it. `store-info` is the
read-only exception: it prints the declaration and the password-free connection string.

`check` also compares the indexes the code declares with the live store's (2.1, G-08;
`db/index_check.py`): every `CREATE INDEX` with a literal name in `dbabrain/db/*.py`, plus the archive
index `archive-index` builds, against `pg_index` (with `indisvalid`) or `sqlite_master`. It prints
`indexes: N present, N missing, N invalid, N on tables not made yet`, names each missing or INVALID one
(a stopped `CREATE INDEX CONCURRENTLY` leaves an index PostgreSQL keeps and never uses), and exits 1 when
there is one. On 2026-12-08 a never-declared index stopped every metric for 15 minutes and was found only
by that; the estate's store read 89 present, none missing, on 2026-12-09.

`build-index --name <index> [--apply]` (2.1, G-10) builds one of those, with the code's own statement
(`index_check.declared_statement`) - an index the code does not declare is refused, so the next
upgrade's `IF NOT EXISTS` finds what it would have made. Without `--apply` it only reads: the state, the
statement, and on PostgreSQL the table's size with its indexes, since the host's free disk is not
readable from SQL and must be read there (`df`) first. `--apply` runs it `CONCURRENTLY` outside a
transaction (writes go on), drops and rebuilds an INVALID one, and reads the validity back; exit 1 if it
is not valid after. The archive's history index stays with `archive-index`, which also lays the view.

`retire-index --name <index> [--apply]` (2.2, ORD 559) is its counterpart: it drops only an index the code
retired - `index_check.RETIRED`, `{index: (table, why)}`, declared nowhere any more, so no start makes it again.
On PostgreSQL `DROP INDEX CONCURRENTLY`: a plain DROP waits for every query on the table and holds every write
behind it. A store without it is told so; `check` names a retired index a store still has (`RETIRED ... drop it
with retire-index`), not a fault. Retired on 2026-12-16 - none scanned once since the schema was made on 03/12:
`ix_metric_results_importance` (281 MB; the one query on importance is an OR no plan reads it for),
`ix_sla_results_policy_id` and `ix_sla_results_status` (63 and 61 MB; `sla_results` is read by `sla_run_id`).
The same day `ix_metric_results_daily_report_created` (295 MB, read once since 22/10): every read of the flag
bounds `collected_at` first, and while it stood the reports' marking of a told row was never a HOT update -
0 of 8 million - and rewrote all ten indexes of `metric_results`.

`widen-catalog-check --name <constraint> [--apply]` (2.3, audit 2026-12-17 F6) is built as `retire-index` is, for the backup
catalog's CHECKs: only a CHECK the catalog declares by name (`backup_catalog.catalog_checks` - the list CHECKs
`ck_<table>_<column>` and the added constraints) or the catalog version 1 column CHECK it replaces
(`<table>_<column>_check`). Without `--apply` it reads: the table, each constraint it would drop with the text the store
holds, and the CHECK it would add as PostgreSQL writes this version's (the start's own comparison). `--apply` sends the
DROPs and the ADD in ONE transaction - the table is never without its rule - and reads the result back; a row the
new CHECK refuses fails the ADD and rolls the whole change back (exit 1). A CHECK already as this version writes it is
left alone. PostgreSQL only: SQLite cannot change a table constraint in place.

Catalog schema 20 (2026-12-18) is the first to need it: `backup_files.state` takes `damaged` (a stored file its
server could not read), so the version-1 column CHECK `backup_files_state_check` is replaced by the named
`ck_backup_files_state` - `widen-catalog-check --name backup_files_state_check --apply` once on each PostgreSQL store;
the same version adds `damaged_at` and `damaged_why` by `ALTER ... ADD COLUMN`, as every catalog column.

Catalog schema 21 (2.5.0.3) needs it twice, both on `catalog_corrections` (see *Schema 21* below): its `column_name`
list grows, so the column CHECK `catalog_corrections_column_name_check` (schemas 15 - 20) is replaced by the named
`ck_catalog_corrections_column_name` - `widen-catalog-check --name catalog_corrections_column_name_check --apply` - and
`old_value` takes NULL - `widen-catalog-check --name catalog_corrections_old_value_not_null --apply`, a NOT NULL
(`backup_catalog.RELAXED_COLUMNS`, PostgreSQL 18's own name for it) dropped on its column with
`ALTER COLUMN ... DROP NOT NULL` and nothing added: a looser rule every row already meets. The start names each in
turn, the CHECK first; a store made at 21 is built with both.

**Store schema 12 (2.6.0.3) uses it for a table of the store itself**, not of the catalog: `mcp_user_keys.ended_why`
takes `before_tie`, so its column CHECK `mcp_user_keys_ended_why_check` is replaced by the named
`ck_mcp_user_keys_ended_why` - `widen-catalog-check --name mcp_user_keys_ended_why_check --apply` once on each
PostgreSQL store (`store_schema.STORE_WIDENED_CHECKS`, held at the start by `backup_catalog.hold_store_checks`; `db
store-steps` names it, so `deploy-code` takes it before the switch). A SQLite store made before keeps its column CHECK:
a key issued before its tie is then refused by that constraint's name, unrecorded. Until both are applied every backup and restore is
refused (`StoreTableNotAsBuilt`): apply them in the same step as the upgrade, not after it.

`store-steps [--apply]` (2.5) names every step this version's start would stop for, before anything is stopped: each
table or constraint of the list under *The start never drops, rebuilds or deletes*, what was found and the command that
takes it. It reads only; exit 0 is none, 3 is some, 1 a step that failed (rolled back, what is left named). `--apply`
takes them in order, and refuses before the first change when one is for a hand. `deploy-code` runs it in the new image
beside the running container: on 2026-12-19 two such steps were met after the switch, and every backup was refused for
13 minutes. `db/store_steps.py` names the modules it asks; a test holds that list to every module whose start refuses.

**Which session is which process** (2.1, G-11). Every PostgreSQL connection of the store names itself
`<application_name>:<app>:<pid>` - `dbabrain:metrics:2646429` is a metrics pass, the pid its process's (the
daemon's child, as `job_runs.metadata_json.pid` records it). On 2026-12-08 four hung metrics passes were
stopped by PID on the worker by hand, because every process connected under one name. `db.cli store-sessions
[--app metrics] [--all]` lists dbabrain's own sessions - state, wait, how long the statement has run, its first
300 characters, the running job it belongs to - and counts the other applications' on the same database
(the estate's store database is shared; `--all` lists them). `db.cli cancel-session --backend-pid N
[--terminate] --confirm yes` cancels one (`pg_cancel_backend`; `--terminate` closes it); without `--confirm yes`
it only names the session, and a session whose name does not begin with the store's `application_name` is
refused. `migrate-types` finds the store's writers by that prefix, so it still finds them all.

The provisioning and migration commands read the `postgresql` block even **while `backend` is still `sqlite`**, so you can build and verify the new store before flipping the switch.

`DBABRAIN_STORE_CONFIG` points at a different store declaration without editing the shipped file — useful for testing a Postgres target from a workstation:

```bash
DBABRAIN_STORE_CONFIG=/tmp/pg_store_config.json python -m dbabrain.db.cli check
```

### Migrating SQLite to PostgreSQL

The schema is introspected from the live SQLite database (`sqlite_master` + `PRAGMA`), never restated in the migration code — the store's tables are created in four modules (`db/store.py`, `db/metric_store.py`, `db/sla_store.py`, `db/backup_restore_history.py`) and grow by additive migration, so a hand-written PostgreSQL copy would drift. What the translation guarantees:

- SQLite affinity rules → `BIGINT` / `TEXT` / `DOUBLE PRECISION` / `BYTEA` / `NUMERIC`. The copy is therefore
  an untyped store, refused by 2.0.0 until `db.cli migrate-types --apply` has moved it (see *Typed columns*):
  run it after the copy and before the first node starts on the new store.
- `INTEGER PRIMARY KEY AUTOINCREMENT` → `BIGINT GENERATED **BY DEFAULT** AS IDENTITY`, so the original ids are inserted as-is; the sequence is re-based from the copied data afterwards. (`ALWAYS` would reject them, and skipping the re-base makes the first post-migration insert collide.)
- Composite primary keys, `UNIQUE` table constraints (kept as constraints, so `ON CONFLICT` upserts keep working), and `DESC` index direction all survive.
- The store's `strftime('%Y-%m-%dT%H:%M:%SZ','now')` default becomes `to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')` — byte-identical output. An untranslatable expression default **raises** rather than being dropped.
- Rows move via `COPY ... FROM STDIN WITH (FORMAT text)`. Text format is used because its `\N` NULL marker is unambiguous: the store holds both `NULL` and `''` in the same TEXT columns, and CSV cannot separate them reliably. A value that literally *is* `\N` is escaped and survives as text.
- Values are coerced to the target type in Python first, so a type mismatch names the table, column and value. SQLite is dynamically typed — an INTEGER column really can contain text.

Order is tables → `COPY` → indexes → foreign keys → identity re-base → verify. Indexes are built after the load because the big tables (`metric_results`, `metric_results_archive`, `job_runs`) carry most of the store's indexes and loading into them is far slower. A foreign key that fails is reported and skipped rather than rolling back the rest — a long-running store can hold rows whose parent was pruned by a retention job.

**Run it on the node that owns the SQLite file.** On the worker both databases are local, so drive it through the control app rather than copying 5 GB over the network:

```bash
python -m dbabrain.control.cli worker-run --key-base64 "<K>" -- \
    python -m dbabrain.db.cli create-store-database --key-base64 "<K>"

python -m dbabrain.control.cli worker-run --key-base64 "<K>" -- \
    python -m dbabrain.db.cli migrate-sqlite-to-postgres --key-base64 "<K>" --dry-run

python -m dbabrain.control.cli worker-run --key-base64 "<K>" -- \
    python -m dbabrain.db.cli migrate-sqlite-to-postgres --key-base64 "<K>"
```

Restartability is per table: each table is truncated immediately before it is loaded, so an interrupted run resumes with `--only-tables <names>` without duplicating rows. Add `--skip-indexes` when loading in several passes and run once more without it at the end.

### Cutover

A migration against the live store is a point-in-time copy — the daemon keeps writing while it runs. So the switch is done with the daemon stopped:

```bash
# 1. deploy the current build, so the worker has the store CLI (backend still sqlite)
python -m dbabrain.control.cli deploy --key-base64 "<K>"

# 2. stop the daemon so SQLite stops changing
ssh <worker> 'cd /opt/dbabrain && docker compose stop dbabrain'

# 3. provision + migrate + verify (run on the worker: both databases are local there)
python -m dbabrain.db.cli create-store-database --key-base64 "<K>"
python -m dbabrain.db.cli migrate-sqlite-to-postgres --key-base64 "<K>"
python -m dbabrain.db.cli verify-migration --key-base64 "<K>"

# 4. point this node at it (never a hand-edit of store_config.json - see use-store below)
python -m dbabrain.db.cli use-store postgresql --dry-run
python -m dbabrain.db.cli use-store postgresql

# 5. deploy again so the worker gets the changed config, and start the daemon
python -m dbabrain.control.cli deploy --key-base64 "<K>"
python -m dbabrain.db.cli check --counts --key-base64 "<K>"
```

**`--delta` is what you want for a re-run.** A full copy of this store is ~10 minutes; the delta is ~3. Per table it picks one of three strategies: reload whole (small, or no identity key — exact, and the only way to pick up `UPDATE`s, which nearly every store table receives), append rows above the target's max id plus re-sync the recent window, or — for a table with no identity key, like `metric_results_archive` — delta on its timestamp column. It also **prunes** rows the source no longer has, because `archive_old_results()` trims old rows and an append-only delta would otherwise leave the target *larger* than the source.

`snapshot-sqlite` gives a consistent source without stopping anything (needs free disk equal to the store size), but a migration from a snapshot still misses whatever the daemon wrote afterwards — it is for rehearsing and timing the cutover, not for the cutover itself.

**Rolling back** is setting `backend` back to `sqlite` and deploying. The SQLite file is not modified by the migration (it is opened read-only), so it remains a valid store for as long as you keep it. Anything written while PostgreSQL was live stays only in PostgreSQL.

Both backends are supported, so nothing blocks the flip. Two things to know before doing it:

* `dbabrain.db.cli node-status` (formerly `jobs.status`) and `dbabrain.db.cli check` both report the active backend — use them to confirm what a node is actually writing to, rather than inferring it from a path. (`python -m dbabrain.jobs.status` and `dbabrain.jobs.cli status` still answer with the same report.)
* The worker's image must contain the store CLI. An image predating it cannot report its own status, and `control worker-status` now says so and exits rather than falling back to a second, divergent SQLite query with a hardcoded path.

### Path Resolution Priority

1. `sqlite_path` set explicitly in the config being loaded — still supported, still what the standalone layouts use, and it overrides the store file.
2. An inline `store` block in the main config, merged key-by-key over the file.
3. `data/store_config.json` (or `store_config_file` / `DBABRAIN_STORE_CONFIG` when they point elsewhere).
4. The tool default, `<tool_root>/runtime/dbabrain.sqlite`.

Every app keeps reading `config.sqlite_path`; that value is now derived from the store declaration, so the two can never point at different files.

## Schema Initialization

Most tables are initialized by `DbaBrainStore.initialize()` in `dbabrain/db/store.py`, from `SCHEMA_SQL` and the migrations in `dbabrain/db/store_schema.py`. Metrics also initialize `metric_runs`, `metric_results`, `metric_results_archive` and `target_health` from `dbabrain/db/metric_store.py`. Backup restore initializes `backup_restore_history` from `dbabrain/db/backup_restore_history.py`. The SLA/SLO app initializes `sla_runs` and `sla_results` from `dbabrain/db/sla_store.py`.

The config mirror initializes `config_sources`, `config_collections`, `config_items` and `config_item_revisions` from `dbabrain/db/config_store.py`. The web console initializes `web_users`, `web_sessions` and `web_login_attempts` from `dbabrain/db/web_auth_store.py`, the run queue initializes `app_command_requests` from `dbabrain/db/run_requests.py`, and the backup catalog initializes `backup_runs`, `backup_files`, `backup_file_checks`, `restore_runs`, `restore_run_files`, `copy_attempts` and `restore_chain_files` from `dbabrain/db/backup_catalog.py`.

`python -m dbabrain.db.cli init` runs all eight against the active backend, which is the easiest way to create a store from scratch.

**`metric_results.status` is held to the six metric statuses (MetricStore version 5, 2.1.0, 1.530).** A new table has `status NOT NULL` with the CHECK `ck_metric_results_status` (`dbabrain.lib.metric_status.check_sql()`) in its `CREATE TABLE`, SQLite or PostgreSQL. An existing PostgreSQL table - 27 million rows, 19 GB on the estate - gets it from `hold_results_to_the_stored_statuses` without a scan or a long lock: the statuses it holds are read through `ix_metric_results_status` one value at a time (a loose index scan), **since 2.3 any one outside the six stops the start** with `StoreTableNotAsBuilt`, naming each word, its rows and the word it would be (audit 2026-12-17 F5 - until 2.3 the start rewrote them itself); the operator rewrites them with `db.cli metric-statuses` (a plan: each word, its rows, what it becomes) then `--apply` (one `UPDATE` per word through the same index - `WARN` and `UNKNOWN` to `WARNING`, NULL to `NO_DATA`, any other word to `ERROR` - in one transaction, answering how many rows each changed), and the next start adds the CHECK `NOT VALID` - in a savepoint, waiting at most five seconds for the table's lock, so a long report read never queues the inserts behind the `ALTER`. The rewrite comes before the CHECK because a `NOT VALID` CHECK is still checked on every `UPDATE`, and the daily report marks old rows. The worker's store has held the CHECK since 2.1.0, so its start reads one row and goes on. When the lock is not had the schema version stays at 4 and the next process tries again. `VALIDATE CONSTRAINT` (a full read, which blocks no writes) is left for a quiet hour: `db validate-constraints --apply` (1.534). An existing SQLite table keeps its shape: SQLite cannot add a constraint to a table. The archive is not held (`docs/04_metrics_engine.md`).

**Before the schema script, `prepare_run_claims` makes an existing store fit to carry the two claim indexes.** `CREATE TABLE IF NOT EXISTS` will not add a column to a table that already exists, and a unique index cannot be built over data that already violates it: every node killed mid-run left a key holding two `running` rows. So the columns are added, the duplicates are **closed rather than deleted** — the newest row of each key keeps running and the older ones become `timeout`, which is what they always were in fact — and the count is returned so the upgrade can say what it did. On a fresh store it finds no tables and does nothing.

On SQLite the store enables WAL mode, `synchronous=NORMAL`, foreign keys and a busy timeout on each connection; on PostgreSQL those pragmas are skipped and `search_path` is set to the configured schema instead. Schema migrations add missing columns, indexes and constraints — additive and idempotent, on both backends because `PRAGMA table_info` is translated rather than skipped.

**The start never drops, rebuilds or deletes (2.3).** The operator, 2026-12-17, after a 2.89.91 start rebuilt `telegram_command_messages` (copy, `DROP TABLE`, rename) and only another table's foreign key kept its 715 rows: *never drop anything, and the code must never drop or delete on its own.* Every start-up migration that used to drop now reads and refuses with `StoreTableNotAsBuilt` (`db.store_schema`), naming what is missing and what the operator must do; the start's transaction is rolled back, nothing is changed:

| Start-up check | Refused when | The operator's step |
| --- | --- | --- |
| `reports`, `telegram_send_messages`, `telegram_command_messages` (`store_schema`, 2.89.92) | the table lacks a column or foreign key this version builds it with | bring the table to `store_schema`'s definition by hand |
| `repository_keys`, `backup_certificates` (`db.envelope_generations.migrate`) | the table still holds schema 1's UNIQUE (`uq_repository_keys_recipient`, `uq_backup_certificates`) | PostgreSQL: `ALTER TABLE ... DROP CONSTRAINT`; SQLite (cannot drop a table constraint): make the table again from today's `CREATE` with its rows |
| the three archives on SQLite (`archive_keys.require_keyed_sqlite_archives`) | an archive has no primary key (the plan's counts are in the error) | `db.cli archive-keys`, then `--apply` |
| the backup catalog's named CHECKs on PostgreSQL (`backup_catalog._migrate`) | version 1's column CHECK is still there, or a named CHECK says something other than this version's (a list that grew: a new file type, a new run action) | `db.cli widen-catalog-check --name <the constraint named>` (both texts), then `--apply` (drops it and adds this version's in one transaction); or drop it by hand - the next start adds this version's |
| `metric_results.status` on PostgreSQL (`metric_store.hold_results_to_the_stored_statuses`) | the table holds a status word outside the six and has no `ck_metric_results_status` yet | `db.cli metric-statuses`, then `--apply`; the next start adds the CHECK |

`audits/20261217_audit_automatic_drop_and_delete.md` is the inventory of every drop and delete in the code, what triggers it, and which were kept and why.

Each store class takes either a path or a config:

```python
DbaBrainStore(config.sqlite_path)        # a path always means SQLite
DbaBrainStore.from_config(config)        # follows data/store_config.json
```

The path form is deliberate: ~20 call sites in `dbabrain/` and the whole test suite (~75 together) pass one, and none of them should be able to reach a real PostgreSQL server by accident. Application code should use `from_config`.

## Table Ownership by App

| Table | Main owner | Used by |
| --- | --- | --- |
| `schema_meta` | Runtime Store | Schema version tracking. |
| `job_runs` | Runtime Store / App Command Daemon | App command starts, finishes, failures, timeouts, and manual CLI job events. |
| `job_runs_history` | Runtime Store | Rows aged out of `job_runs` (15-day retention). Moved, not deleted — same trade as `metric_results_archive`. Keyed by the `log_id` each row kept (0.24.0). |

`job_runs` cannot be pruned on its own: `app_command_requests.job_run_id` is a real foreign key with no `ON DELETE`, so one finished request pointing into the batch failed the whole delete — and the daemon swallows a failed sweep by design, so the busiest table in the store stopped pruning and said so in one log line per interval. The archive moves the referencing requests first, in the same transaction. Found on 2026-09-04 on a live daemon: `23503 … Key (log_id)=(1601189) is still referenced from table "app_command_requests"`.

| `sql_runs` | SQL Task Runner | SQL task execution history and interval checks. |
| `metric_runs` | Metrics Engine | One row per metrics collection run. |
| `metric_results` | Metrics Engine | Raw metric results; Reports and SLA read this table. |
| `metric_results_archive` | Metrics Engine | Rows aged out of `metric_results` — same columns plus `archived_at`. Kept, not deleted; the largest table after `metric_results`. |
| `target_health` | Metrics Engine | Per-target health summaries rebuilt from a metric run. |
| `report_types` | Reports App | Report type lookup and routing level. |
| `reports` | Reports App | Generated report payloads and push status. |
| `report_send_state` | Reports App | Scheduled report dedupe and last-run state by report/channel. |
| `telegram_messages` | Telegram App | Saved Telegram updates. |
| `telegram_command_messages` | Telegram App | Parsed `/spbot...` command rows. |
| `telegram_conversation_states` | Telegram App | ForceReply-style pending conversation state. |
| `telegram_workflow_steps` | Telegram App | One row per **asked** step of a conversation: the prompt shown, the options offered, the answer (masked when the step is `secret`), and `status='active'` on exactly one row per run - which is how "which question is live" is answered. Schema v4. |
| `telegram_send_messages` | Telegram App | Outgoing Telegram send queue. |
| `telegram_background_tasks` | Telegram App | In-flight background restore subprocesses (pid, stdout/stderr paths, status). |
| `backup_restore_history` | Backup Restore App | Restore history for database/file/status checks. |
| `backup_runs` | Backup Restore App | One row per backup run: entry, server, engine, level, status, the engine's own verification (0.34.0). |
| `backup_files` | Backup Restore App | One row per file a backup wrote: server, database, name, `file_type`, path, size, `checksum_after_backup`, its place in the chain, the virus scan. Never deleted - a pruned file's row stays (0.34.0). |
| `backup_file_checks` | Backup Restore App | Every later hash or virus scan of a stored file: the scrub, a restore's source check, the vault (0.34.0). |
| `restore_runs` | Backup Restore App | One row per restore or copy-only run, both `server_id`s, its `copy_max_retry` (0.34.0). |
| `lockdowns` | Control App, the backup scrub | One row per lockdown (0.35.0, 1.220): `started_at`, `started_by`, `reason`; `ended_at`, `ended_by`, `end_note` once turned off. PK `lockdown_id`; UNIQUE `(started_at, started_by)`; a partial unique index allows one open row. Never deleted. `dbabrain/db/lockdown_store.py` |
| `backup_certificates` | Backup Restore App (`take-certificate`, a restore) | The certificate vault (0.38.0): one row per (server_id, certificate name, thumbprint) - a SQL Server backup certificate pair (`.cer` + `.pvk`) taken off its server, ENCRYPTED with the secret store's passphrase (PBKDF2-SHA256 + Fernet, a salt per row), with each file's sha256, bytes and source path, the thumbprint, the `.pvk`'s `password_ref`, `verified_at` (read back, decrypted and matched) and `source_deleted_at`. Never deleted, never rewritten - the module has no statement that does either. **Schema 2 (1.0.0, 1.411):** `retired_at`, `replaced_by`, `retired_reason`; a passphrase change copies each active row into a new row sealed with the new passphrase and retires the old one, untouched (`db.envelope_generations`); the UNIQUE holds one ACTIVE row per certificate, and a retired id is followed to the active row. Each verified row is also written as a sealed age file on each node (`store_config.json` `certificate_vault`; `backup_restore certificate-files`), opened by dbabrain's identity or the operator's offline recovery key. The only copy once the server's is deleted: the store's own backups matter. `dbabrain/db/certificate_vault.py` |
| `repository_keys` | Backup Restore App (offload, `offload_encrypt`) | The repository's age keys (0.38.0): one ring per server_id; each key's public half, its private half ENCRYPTED with the secret store's passphrase, `created_at`, `encrypt_until` (fixed when made - it never encrypts at or after it, and decrypts for ever), the path of its sealed file (for dbabrain and the offline recovery key) and `proven_at`. Append-only. **Schema 2 (1.0.0, 1.411):** `retired_at`, `replaced_by`, `retired_reason`; one ACTIVE row per `recipient` (a partial unique index); a passphrase change re-seals each active key as a new row and retires the old one; a file's `key_id` naming a retired row is followed to the active row of the same recipient (`identity`), and `keys()` lists the active ones unless `include_retired`. `dbabrain/db/repository_encryption_store.py` |
| `repository_encrypted_files` | Backup Restore App (offload) | One row per file encrypted on the repository: the catalog row, the plain and the `.age` file's bytes and sha256, the key, the age version, when encrypted, proven (decrypted back to the plain facts) and the plain file deleted. Append-only. |
| `repository_encrypted_rows` | Backup Restore App (offload) | A catalog row whose every file is encrypted, proven and its plain file gone on the repository. |
| `restore_run_files` | Backup Restore App | One row per file a run copied: both `server_id`s, file name and type, the checksums before and after the copy, the verdict, the virus scan of the copy (0.34.0). |
| `copy_attempts` | Backup Restore App | One row per copy attempt of one file, with the hash it produced (0.34.0). |
| `restore_chain_files` | Backup Restore App | One row per backup file a restore **applied**, in the order it applied them: the database it holds, the name it was restored as, the step, the backup file it is, and what came of it - `planned` before the first step, then `applied`, `skipped` (a log SQL Server refused that the restore passed over and still reached its end, the reason kept) or `failed` (0.39.0). |
| `run_corrections` | Backup Restore App (`catalog-correct-run`) | One row per correction of a run row's column - `backup_runs.ended_at` or `restore_runs.phase` - with the value it held, the one it holds, what in the store proves it, who and why (2.5.0, catalog schema 22). |
| `flow_steps` | Runtime Store (the start's seed load, `db flow-steps`) | One row per revision of a step of a backup or a restore (2.5.0, catalog schema 23): its unique `code`, `name`, the `step_function` that does it, `recoverable` (yes, no, by_correction), `recovered_by`, `why_not_recoverable`, `off_by_json` (the entry's fields that switch it off), `written_by` (`seed:<revision>` or `command:<who>`). Soft-deleted, never deleted. `dbabrain/db/flow_steps.py` |
| `flow_kinds` | Runtime Store (seed, `db flow-steps`) | One row per revision of a kind of backup or restore (`backup.sqlserver.full`, `restore.oracle.imp`): `app`, `engine`, a backup kind's `level`, `description`. |
| `flow_kind_match` | Runtime Store (seed, `db flow-steps`) | The fields an entry must hold, every one, to be of a kind (`db_type`, a backup job's `level`, `action`, `oracle_backup_method`, `oracle_restore_method`) - never a job's name (seed revision 2, Q10). |
| `flow_kind_steps` | Runtime Store (seed, `db flow-steps`) | A kind's list: each step at its number, from 0 (the plan). One step attached to many kinds. |
| `run_steps` | Backup Restore App | One row per step of one backup or restore run, copied from its kind's list when the run starts (its code, name and number beside the key, so a later revision never changes it): `state` (planned, running, done, failed, off, recovered, abandoned), `recoverable`, the config field that switched it off, its plan and its result, when, and the later run that carried it on. |
| `flow_seed_loads` | Runtime Store (the start) | One row per revision of the packaged seed the start wrote, with what it wrote and each operator's row it replaced. |
| `sla_runs` | SLA/SLO App | One row per SLA validation run (per-status counts and window end). |
| `sla_results` | SLA/SLO App | One row per policy **per instance**: SLI, SLO, error budget, and status. |
| `config_sources` | Runtime Store / Web Host | One row per synced `data/*.json` file, with the app that owns it. |
| `config_collections` | Runtime Store / Web Host | One row per keyed array inside a file, with the field(s) that key a record. |
| `config_items` | Runtime Store / Web Host | The config itself, one row per record. Soft-deleted only (`is_active`). |
| `config_item_revisions` | Runtime Store / Web Host | Every recorded state of a config row: what it said, when, and who changed it. |
| `web_users` | Web Host | Console accounts: username, PBKDF2 password hash, level 1..100. Disabled, never deleted. |
| `web_sessions` | Web Host | Signed-in sessions, three months by default. Holds a token *fingerprint*, never the token. |
| `web_login_attempts` | Web Host | Every login attempt, successful or not, with the reason, IP and user agent. |
| `app_command_requests` | Web Host / App Command Daemon | "Run now" requests. The console writes them; the daemon starts the command and links the run back. |
| `app_command_requests_history` | Web Host / App Command Daemon | Requests whose run has aged out of `job_runs`. Moved with it, in the same transaction — the foreign key is what makes the order matter. **Created by the sweep when it is missing**: `RunRequestStore` builds it only when the console runs, so every store upgraded from an earlier build had the requests table and no archive, and the sweep went on failing. Created once before the first batch, never inside one — `executescript` commits, and copy+delete being one transaction is what stops a row being archived twice. |
| `mcp_roles`, `mcp_users` | MCP (the admin's commands) | The MCP users and roles (2.3.0.1, schema 8) - the store is their only home, no file. A user's level, roles, grants, allowed apps, `tunnel_key_seconds` (NULL = the node's default), `active`; never its email. Soft-deleted, never deleted. See *MCP users and every MCP request* below. |
| `mcp_user_accounts`, `mcp_user_invites`, `mcp_user_clients`, `mcp_user_keys` | MCP | A user's tie to one email at a time, the invites a person redeems to tie their own sign-in, the client_ids each tie may call from (schema 13), and each user's tunnel keys (one live per tie and app). Kept for ever. |
| `mcp_requests`, `mcp_unknown_account_frames`, `mcp_user_changes` | MCP | Every MCP request, written before its verdict and completed after; the frames of an email that is no user's; every change of a user, role, tie or invite. Kept for ever. |

### The archives' keys - `db.cli archive-keys` (0.24.0)

`job_runs_history` and `metric_results_archive` had no primary key until 0.24.0 (rules R22's guard
found them). Each row keeps the id it had in `job_runs` / `metric_results`, and that is its key now:
a store made from 0.24.0 declares `log_id` and `result_id` `PRIMARY KEY` (`BIGINT PRIMARY KEY` on
PostgreSQL - a key, not an identity, so the migration tool still copies the archive by its
timestamp). 2.0.0 keys the third archive, `app_command_requests_history`, by `request_id` (the
operator, 2026-12-03: *every table has a primary key, SQLite and PostgreSQL*); the sweep skips a request
already there. Every archive's insert is `ON CONFLICT DO NOTHING` with no target - two metric batches
archiving at once collided on the key the minute the worker moved onto it - which also runs on a store
whose archive has no key yet, so a key never refuses a row and never stops a sweep.

A store made before keeps its tables: `CREATE TABLE IF NOT EXISTS` changes nothing that exists.
**No app adds the key on its own.** On this estate's `dbabrain` schema the archive is ~14 million rows
(7 GB): adding the key reads all of it and holds the table while the index builds, and one
duplicated id would make it fail - on every start, if an app tried. So it is a command, run when the
store can take it:

```bash
python -m dbabrain.db.cli archive-keys                # reads only: rows, missing ids, duplicate ids
python -m dbabrain.db.cli archive-keys --apply        # keys every table the report found clean
```

Each table answers `keyed` (nothing to do), `ready`, `blocked` (a missing id, or an id held by rows that
differ - left alone, named, exit 1) or, with `--apply`, `keyed-now`. An id held twice by the same row (an
archive pass run again; the estate's archives held 544 and 9232) is kept once in the table and the key goes on.

**Nothing is deleted by it** (2.3, audit 2026-12-17 F3; the operator: *the code never drops or deletes by
itself*). The extra copies of an id are **moved** into a table made for them, `<table>_same_rows_<UTC stamp>`; on
SQLite the table as it was is **kept** as `<table>_before_key_<UTC stamp>` (only its indexes move to the keyed
table - an index holds no row, and its name is the one the keyed table takes). The plan names both under each
`ready` table's `keeps`; `--apply` answers them under `kept` with their row counts and says them in its message.
They stay until the operator removes them by hand (`DROP TABLE <name>` once nothing is wanted from them).
`migrate-types --apply` keys the PostgreSQL archives the same way (its plan's `keys` names the kept tables).

**2.0.0: no store is left keyless** (the operator, 2026-12-03: *every table has a primary key, SQLite and
PostgreSQL*). A PostgreSQL store is keyed by `db migrate-types` (in place, after the types; `--into` makes every
table keyed from the start). From 2.0.0 a SQLite store keyed its archives itself when it was initialized; **from
2.3 its start only reads the plan** and stops with `StoreTableNotAsBuilt` on an archive without its key - keying
is a rebuild (rename, copy) and a move of the rows an id holds twice, so it is `archive-keys --apply`, run by
the operator - which keeps the old copy and the moved rows (above). On PostgreSQL the key is added where the
table stands; a SQLite table is rebuilt from the new declaration and its indexes re-made (in SQLite's
legacy rename, so `metric_results_all` keeps reading the archive by its name).

**2.1.0: a table that holds another's id says so by a foreign key** (1.531; the operator, 2026-12-10: *every
table has a primary key, and a foreign key between the tables that belong together - see whether that is so*).
Every table had its primary key already; sixteen links had none - a metric result, archived result and
`target_health` row to their `metric_runs` run, `backup_files` to the restore and the offload run
(`restore_runs`), the repository's encrypted files and rows to their key and their `backup_files` file, a
repository key to the key that replaced it, a report and a workflow step to the Telegram message that sent
them, a conversation to the command that opened it and the message that answered it, an assistant request to
its Telegram message - and, found on a second read of every `*_id` column with neither key (1.537, 2026-12-11),
a backup certificate to the row that replaced it under a new passphrase (`CertificateVault` schema 3). The
other such columns stay keyless on purpose: configuration ids (`server_id`, `backup_id`, `sql_id`,
`policy_id`), Telegram and Anthropic ids, ids of more than one kind (`source_id`, `by_run_id`), and
`job_run_id` - `job_runs` ages out into its archive and a key would stop the sweep. `dbabrain.db.store_keys` lists them, and each store that builds one of the two tables
adds the key from its `initialize` (MetricStore 6, BackupCatalogStore 16, RepositoryEncryptionStore 3,
DbaBrainStore 7, AiAssistStore 2).

**On SQLite** (1.536) the same keys are part of the table: SQLite cannot add a constraint to a table once
made, and the `CREATE TABLE` both backends share cannot name them - PostgreSQL refuses a reference to a table
not made yet (`backup_files` is made before `restore_runs`). So the store's SQLite connection adds each as a
table constraint when it renders a `CREATE TABLE` (`backend.render_sqlite_ddl` -> `store_keys.with_sqlite_keys`),
from the same list, **only where the parent is there** - made by the same script or already in the file:
SQLite takes a reference to a missing table and then refuses every insert into the child, so the assistant's
store opened before the Telegram tables would write nothing. `db init` makes the Telegram and catalog tables
first, so a store it makes holds all of them. A table made before 1.536 keeps its shape; `db archive-keys`,
which rebuilds an old archive to give it its primary key, gives it the run's key too and copies its rows with
the check off - a run an old row names may be gone - as PostgreSQL adds a key `NOT VALID`. A test that writes
a result, a repository copy or an offloaded file writes its run or key first (`tests/conftest.py`
`metric_run`, `restore_run`, `repository_key`).

- **Added `NOT VALID`.** Every insert and update from then on is checked; the rows already there are not read
  at the upgrade (`metric_results` is 27 million rows, its archive 56 million). On 2026-12-10 the thirteen
  links outside the metric tables had no row pointing at nothing, and the metric results of the last 14,164
  runs all had their run. **Prove the rest with `db validate-constraints`** (1.534): it lists every constraint
  the upgrade added `NOT VALID` - the sixteen keys and the status CHECK of 1.530 - smallest table first, and
  with `--apply` runs `VALIDATE CONSTRAINT` on each in its own transaction (reads and writes go on; it reads
  the whole child, 19 GB for `metric_results` and 31 GB for the archive on the estate, so a quiet hour). One
  whose rows do not all pass is named with the database's answer and stays `NOT VALID`; the others are still
  tried. A rule added `NOT VALID` on purpose - held for new rows, never over the rows before it (the copy
  size rule, `job_runs` / `sql_runs` durations) - is listed apart and validated only when named (`--name`).
  After the 2.89.31 deploy (2026-12-10) all seventeen read `NOT VALID` on the live store.
- **A busy table is not waited on.** Each `ALTER` waits at most 5 s for its lock, in its own savepoint; a key
  not had leaves that store's schema version where it was, so the next process tries again.
- **A key whose other table is not built yet** is left to that table's store, which adds it when it is built.
- **Left without a key, on purpose:** `*.job_run_id` (the run is in `job_runs` while recent and in
  `job_runs_history` after - no one table holds every id); `server_id`, `target_id`, `sql_id`, `policy_id`,
  `command_id` (their parent is the configuration, not a table); Telegram's own `chat_id`, `user_id`,
  `message_id`, `update_id`, and `backup_file_checks.by_run_id` (text naming one of several kinds of run).

### One relation for a past day - `metric_results_all` and `db.cli archive-index` (2.88.13)

A question about a day months back - what blocked a server on 7 October - is answered only from rows the
collector has moved to `metric_results_archive`; the server itself (Agent job history, the DMVs, the plan cache)
has long forgotten it. Every agent in the Claude bench's round 2 UNIONed the two tables by hand, and one such
SELECT took 44 s on a 50 M-row archive that was indexed by `collected_at` only - the archive was deliberately left
unindexed as "read by hand" (see `store_schema.py`), which stopped being true once agents trace history in it.

- **`metric_results_all`** (a view, `MetricStore` schema 2): every live and archived sample, the archive's
  columns; `archived_at` is NULL for a live row. `CREATE VIEW IF NOT EXISTS` on SQLite, `CREATE OR REPLACE VIEW`
  on PostgreSQL. `store-schema` lists it; `store-query` reads it.
- **`ix_metric_results_archive_server_metric_time`** on `(server_id, metric_code, collected_at)`, the live
  table's own read index.

A store made before gets both from the schema-2 DDL, but a plain `CREATE INDEX` on a big archive holds every
write to it - with the schema lock taken - while it builds. Build it first, without stopping writes:

```bash
python -m dbabrain.db.cli archive-index            # reads only: present / missing / INVALID
python -m dbabrain.db.cli archive-index --apply    # CREATE INDEX CONCURRENTLY on PostgreSQL, then the view
```

An `INVALID` index (a concurrent build that was stopped) is dropped and rebuilt by `--apply`.

## Core Tables

Key columns, read from the live PostgreSQL store's `information_schema.columns`. (`runtime/dbabrain_sqlite_structure.json` is a **SQLite-only, point-in-time** export — see [Schema Export Command](#schema-export-command) — so verify against the active backend, not against that file.)

| Table | Key columns |
| --- | --- |
| `job_runs` | `log_id`, `created_at`, `started_at`, `finished_at`, `job_code`, `level`, `status`, `message`, `duration_ms`, `error_text`, `host_name`, `claim_key`, `metadata_json`. |
| `sql_runs` | `sql_run_id`, `created_at`, `run_key`, `sql_id`, `sql_code`, `target_no`, `server_id`, `db_type`, `service_name`, `instance_name`, `database_name`, `credential_name`, `status`, `level`, `message`, `started_at`, `finished_at`, `duration_ms`, `row_count`, `result_json`, `error_text`, `host_name`, `metadata_json`. |
| `metric_runs` | `run_id`, `started_at`, `finished_at`, `status`, `target_count`, `metric_count`, `result_count`, `error_count`, `warning_count`, `critical_count`, `message`. |
| `metric_results` | `result_id`, `run_id`, `target_id`, `server_id`, `ip`, `db_type`, `db_name`, `metric_code`, `metric_item`, `metric_value`, `metric_unit`, `status`, `importance`, `message`, `collected_at`, `daily_report_created`; plus the collector-diagnostic columns `raw_stdout`, `raw_stderr`, `exit_code`, `execution_time`, `collector_type`, `category`, `error_type`, `normalized_error_signature`. |
| `metric_results_archive` | Every `metric_results` column, plus `archived_at`. |
| `target_health` | `target_health_id`, `run_id`, `target_id`, `server_id`, `ip`, `db_type`, `db_name`, `status`, `score`, count columns, `message`, `collected_at`. |
| `reports` | `report_id`, `report_code`, `report_name`, `report_type`, `report_level`, `status`, `report_text`, `source_type`, `source_id`, `created_at`, `pushed_at`, `telegram_send_message_id`, `metadata_json`. |
| `telegram_send_messages` | `send_tlgmsg_id`, `row_ins_date`, `tlgchat_id`, `message_text`, `send_status`, `send_date`, `message_id`, `reply_message_id`, `source_type`, `source_id`, `message_type`, `metadata_json`. |
| `job_runs_history` | Every `job_runs` column, plus `archived_at`. |
| `app_command_requests_history` | Every `app_command_requests` column, plus `archived_at`. No foreign key and no constraints: an archive that can refuse a row is one that can block the sweep. |
| `backup_restore_history` | `restore_id`, `database_name`, `backup_file`, `restore_start`, `restore_end`, `duration_seconds`, `status`, `error_message`, `created_at`. |
| `sla_runs` | `sla_run_id`, `started_at`, `finished_at`, `status`, `policy_count`, `result_count`, `passed_count`, `at_risk_count`, `failed_count`, `no_data_count`, `window_end`, `message`. |
| `sla_results` | `sla_result_id`, `sla_run_id`, `policy_id`, `name`, `target_id`, `scope`, `category`, `status`, `objective_percent`, `actual_percent`, `error_budget_percent`, `budget_consumed_percent`, `budget_remaining_percent`, `total_count`, `good_count`, `bad_count`, `no_data`, `window_hours`, `window_start`, `window_end`, `failures_by_status_json`, `details_json`, `collected_at`. |
| `config_sources` | `config_source_id` (PK), `source_file` (UNIQUE), `app_code`, `display_name`, `description`, `source_ord`, `is_active`, `created_at`, `updated_at`. |
| `config_collections` | `config_collection_id` (PK), `config_source_id` (FK), `collection`, `key_fields_json`, `label_field`, `collection_ord`, `is_active`; UNIQUE `(config_source_id, collection)`. |
| `config_items` | `config_item_id` (PK), `config_collection_id` (FK), `item_key`, `item_ord`, `label`, `item_json`, `content_hash`, `metadata_json`, `revision`, `is_active`, `created_at`, `updated_at`, `deactivated_at`, `updated_by`, `note`. |
| `config_item_revisions` | `config_revision_id` (PK), `config_item_id` (FK), `revision`, `item_json`, `content_hash`, `is_active`, `change_type`, `changed_at`, `changed_by`, `note`; UNIQUE `(config_item_id, revision)`. |
| `web_users` | `web_user_id` (PK), `username`, `display_name`, `email`, `password_hash`, `password_ref`, `must_change_password`, `user_level`, `is_active`, `failed_login_count`, `locked_until`, `last_login_at`, `created_at`, `updated_at`, `deactivated_at`, `created_by`, `updated_by`, `note`. |
| `web_sessions` | `web_session_id` (PK), `web_user_id` (FK), `token_fingerprint` (UNIQUE), `csrf_token`, `issued_at`, `expires_at`, `last_seen_at`, `client_ip`, `user_agent`, `is_active`, `revoked_at`, `revoked_reason`. |
| `web_login_attempts` | `web_login_attempt_id` (PK), `web_user_id` (FK, nullable), `username_tried`, `succeeded`, `reason`, `client_ip`, `user_agent`, `attempted_at`. |
| `app_command_requests` | `request_id` (PK), `app_command_id`, `status` (pending/claimed/started/done/cancelled/expired), `requested_by`, `request_source`, `requested_at`, `claimed_at`, `started_at`, `finished_at`, `job_run_id` (FK -> `job_runs.log_id`), `note`. |

## Important Indexes

High-use indexes include:

- `ix_job_runs_job_code_created_at`, `ix_job_runs_status_created_at`
- `ix_sql_runs_run_key_created_at`, `ix_sql_runs_sql_code_created_at`, `ix_sql_runs_status_created_at`
- `ix_metric_results_target_metric_collected`, `ix_metric_results_collected_at`, `ix_metric_results_status` (`ix_metric_results_daily_report_created` retired 2.2)
- `ux_target_health_run_target`, `ix_target_health_status`, `ix_target_health_collected_at`
- `ix_reports_status_created`, `ix_reports_code_created`, `ix_report_send_state_updated`
- `ix_telegram_send_messages_status_created`, `ix_telegram_command_messages_status_date`
- `ix_backup_restore_history_status_created`, `ix_backup_restore_history_db_created`
- `ux_config_items_active` — **partial**, over `(config_collection_id, item_key) WHERE is_active = 1`. Only one *active* record may hold a key, so retiring one frees the key for a new record without deleting the old row.
- `ix_config_items_collection`, `ix_config_items_key`, `ix_config_sources_app`, `ix_config_item_revisions_item`
- `ux_web_users_active` — **partial**, over `username WHERE is_active = 1`. Same rule as config: disabling an account keeps its row and frees the username.
- `uq_web_sessions_token`, `ix_web_sessions_user`, `ix_web_sessions_expires`, `ix_web_login_attempts_user`, `ix_web_login_attempts_username`
- `ux_app_command_requests_pending` — **partial**, over `app_command_id WHERE status = 'pending'`. One queued run per app: an impatient double-click is told it is already queued instead of running the app twice.
- `ux_sql_runs_claim` — **partial and unique**, over `(run_key, COALESCE(host_name, '')) WHERE lower(status) = 'running'`. **A running row is a claim, not a note.** A scheduler takes its turn by inserting it: whoever the index accepts owns the run, whoever it refuses is told the task is already running and moves on. Before this, "is it already running?" was a SELECT followed by an INSERT, which is safe only while exactly one scan process can exist — and the moment two overlap, both read *not running* and both start.
- `ux_job_runs_claim` — **partial and unique**, over `(claim_key, COALESCE(host_name, '')) WHERE claim_key IS NOT NULL AND lower(status) = 'running'`. The same claim for backup jobs, restores and `sync` app commands. `claim_key` is what a row holds exclusively, or `NULL` for a row that holds nothing: an `async` app command leaves it unset on purpose, because being called again while one is running is what that mode is for, and what must not double is the work inside it. The predicate is `lower(status)` because this store holds both spellings — the daemon writes `running`, backup_restore writes `RUNNING`. A claim is one host's by default; a row with `JobRun.claim_global` (an offload, 0.41.0, 1.383) writes `host_name` as `''` so the index reads it alike on every node, and keeps the host that runs it in the claim's metadata, where `run_claim.claim_owner` reads first.

## Config Mirror (`config_*` tables)

The store holds a copy of `data/*.json`, **record by record**. This is what lets something other
than a text editor change what dbabrain runs: a web UI can list what is configured, edit one record,
and show who changed it — none of which a JSON file on a worker's disk can answer.

`data/config_catalog.json` declares which files are mirrored, which app owns each, and how one
record inside a file is identified. It is also the allow-list: a file not in the catalog is never
synced. `data/encrypted_secret_text.json` is deliberately absent, as are the `*.example.json`
samples and the generated `database-inventory.json`.

Each file becomes:

- one `config_items` row per record in a declared collection (`metric_code`, `group_id`, a server page's card by its `key`,
  `sql_id`+`target_no`, …), and
- one `__document__` row holding everything the file has that is not a keyed record — the scalars,
  the `notes` arrays, the nested policy objects.

Together those rebuild the file exactly (`config_sync.rebuild_payload`), which is what makes the
store a mirror rather than a lossy summary. `tests/db/test_config_sync.py` holds every catalogued file
to that round trip.

**Nothing is ever deleted.** A record that has left its file is flagged `is_active = 0` and keeps
its row, its JSON and its revision trail. Because `ux_config_items_active` is *partial*, the key is
then free again: re-adding it inserts a **new** row beside the retired one instead of resurrecting
it, so the old record still reads exactly as it did when it was retired.

```bash
# what would change, writing no config row
python -m dbabrain.db.cli sync-config '{"dry_run": true}'

# mirror everything, recording who did it
python -m dbabrain.db.cli sync-config '{"actor": "thanh"}'

# one file, or one app's files
python -m dbabrain.db.cli sync-config '{"files": ["metric_definitions.json"]}'
python -m dbabrain.db.cli sync-config '{"apps": ["telegram"]}'

# read it back (the read side the web UI is built on)
python -m dbabrain.db.cli config-items '{"app_code": "metrics", "payloads": false}'
```

**A catalogued file this node does not have is named in the headline**, not only counted in
`data.files[]`. A missing file is reported and never applied — deactivating every record of a file
that is simply absent would empty the store on any partial install — but until 2026-09-14 the
outcome sat in `totals["missing"]`, which nothing printed, so every sync on a node missing ten
catalogued files still said `ok`. One of the ten was `backup_policy.json`, and its absence made the
inventory report grade a 168-day-old log backup as compliant.

**The mirror runs both ways.** `sync-config` reads the files into the store; `export-config`
writes the store back out. The second direction is what makes an edit in the web console take
effect: the apps still read `data/*.json`, so a change that stopped at the store would be one the
operator watched succeed and that nothing acted on. Every console write does both, and the file is
rebuilt from the store rather than patched, so the two cannot drift apart.

```bash
# store -> data/*.json (the console does this on every save)
python -m dbabrain.db.cli export-config '{}'
python -m dbabrain.db.cli export-config '{"files": ["reports_config.json"]}'
```

A file is left untouched when its rebuilt text already matches — these files sit on a bind mount
the deploy compares, and an identical rewrite still shows as an edit nobody made. A file the store
knows nothing about is **skipped, never emptied**: no rows means "the sync has not run", never
"the file should be blank".

Editing goes through `dbabrain/db/config_edit.py`, which the console and the CLI both call, so a
record saved from a browser is validated by exactly the rules a record saved from a shell is. It
refuses: renaming a record in place (that is a delete and an add, and doing half of it silently
leaves two records under one identity), a key that is already live, a literal secret, and retiring
the `__document__` row — which holds every non-record key in the file, so "delete" on it means
"empty the file".

**The store and `data/` can drift, and a deploy checks.** The store is shared between master and
worker; `data/` is per node. A record edited in the console lands in the store and in the
*worker's* files, leaving the master behind — so `deploy` and `build-image` compare the two first
and stop rather than shipping the old values back. See "The config-drift gate" in
[11_control_app.md](11_control_app.md).

Both commands take the JSON-object payload every dbabrain CLI command takes, and both accept a
`store` declaration block so a caller can name a store that is not this node's own.

Three things are refused rather than stored, each per file, so one bad file costs one file and not
the estate:

- **two records on one key** — one would silently overwrite the other;
- **a literal secret** (`password`, `bot_token`, …) — these rows are queried, rendered and backed
  up; dbabrain names secrets by ref (`password_ref`) and the value belongs in the encrypted store;
- **a file that is missing** is reported, never applied — deactivating every record of a file that
  is simply not on this node would look exactly like an operator deleting them all.

## Console Accounts (`web_*` tables)

The web console (`docs/12_webhost_app.md`) keeps its accounts and sessions here rather than in a
file, for the same reason the config mirror exists: a browser cannot edit a JSON file on a
worker's disk, and "who is signed in" is state.

Two things are deliberately **not** in these tables:

- **the password** — only a PBKDF2-HMAC-SHA256 encoding of it, at the same 200 000 iterations
  `data/encrypted_secret_text.json` uses (the constant is imported from `dbabrain.lib.secret_text`,
  so the tool has one KDF setting and not two);
- **the session token** — only its SHA-256 fingerprint. Reading `web_sessions` from a backup, a
  replica or a psql prompt does not let anyone log in as anybody.

`password_ref` names an entry in `data/encrypted_secret_text.json` holding a **readable copy** of
the password — the same place every database credential already lives. It is written by
`user-add` / `user-password` unless `--no-remember` is passed, and read back with
`user-password-show`. Be clear about the trade: with that copy the hash is no longer the only one,
and anyone holding the passphrase can read the password. It is a small reduction *here* because
the same file already holds the postgres superuser and the SQL Server DBA logins; and the login
path never consults it, so it is a note for a person, not a second way in.

A session expires on its own `expires_at`, applied when it is read, so a stale session stops
working whether or not any sweeper is running. Accounts are managed from
`python -m dbabrain.webhost.cli user-add | user-level | user-password | user-password-show |
user-disable | sessions`.

## Run Requests (`app_command_requests`)

The console's "Run now" button does not run anything. It writes a row here, and the **daemon**
starts the command on its next scan — because the daemon owns the working directory, the log
scope, the forwarded secret key, the timeout reaper and the `job_runs` row every run writes. A
console that spawned its own subprocess would be a second executor with none of that: no reaper,
so a hung command runs forever, and a `job_runs` row saying `running` until somebody notices.

```bash
python -m dbabrain.db.cli run-app '{"app_command_id": "APP-METRICS", "requested_by": "thanh"}'
python -m dbabrain.db.cli run-app '{"list": true}'
```

What the shape guarantees:

- **One run per request.** `ux_app_command_requests_pending` is partial over
  `app_command_id WHERE status = 'pending'`, so a double-click queues once and the second press is
  told so.
- **It overrides the schedule, never a run in flight.** A request ignores the allowed-hours window
  and the repeat interval — "run it now" is asked outside the window, right after the last run —
  but never starts a second copy of something already running.
- **It expires.** A pending request older than 15 minutes is retired instead of fired: if nobody
  picked it up the daemon was down, and running the app when it comes back means running it at a
  moment nobody chose.
- **The run is ordinary.** It writes the same `job_runs` row a scheduled run writes, with
  `run_request_id` and `requested_by` in the metadata, so "why did this run at 03:00" is
  answerable from `job_runs` alone.
- **It closes.** The daemon marks the request `done` as it reaps the process, and sweeps any left
  `started` by a daemon that was killed before it could.

## Backup Catalog (`backup_*`, `restore_run*`, `copy_attempts`) - 0.34.0

`BackupCatalogStore` (`dbabrain/db/backup_catalog.py`). Every file a backup wrote and every file a
restore or a copy-only run used, with its checksum, so every run is verified (the operator,
2026-10-29). The design is `audits/20261029_plan_ransomware_resilience_and_backup_integrity.md` §B.1.

| Table | One row per | Its key |
| --- | --- | --- |
| `backup_runs` | backup run | PK `backup_run_id`; UNIQUE `(backup_id, started_at)` |
| `backup_files` | file a backup wrote | PK `file_id`; FK to `backup_runs` and to itself (`chain_parent_file_id` - the newest full of the same database on the same server when the row was written, **whatever that full's state** since 0.38.0 / 1.345: it used to ask for a full still `present`, so a row written after its full was released to the repository names an older full, or none - such rows keep their link, which is under `row_hash`; `chain_rows` gives a server's files by level and time for a reader that needs the true chain); **partial** UNIQUE `(server_id, file_path) WHERE state <> 'pruned'` |
| `backup_file_checks` | later hash or virus scan of a file | PK `check_id`; FK to `backup_files`; UNIQUE `(file_id, checked_at, location, checked_by)` |
| `restore_runs` | restore or copy-only run | PK `restore_run_id`; UNIQUE `(restore_id, source_server_id, target_server_id, started_at)` |
| `restore_run_files` | file a run copied | PK `run_file_id`; FK to `restore_runs` and `backup_files`; UNIQUE `(restore_run_id, source_path)` |
| `copy_attempts` | copy attempt of one file | PK `attempt_id`; FK to `restore_run_files`; UNIQUE `(run_file_id, attempt_no)` |
| `restore_chain_files` | file a restore applied (0.39.0, schema 8; `skipped` and the named result CHECK, schema 9) | PK `chain_file_id`; FK to `restore_runs` and `backup_files`; UNIQUE `(restore_run_id, position)` |
| `run_corrections` | correction of a run row's column (2.5.0, schema 22) | PK `run_correction_id`; FK to `backup_runs` and `restore_runs`, exactly one set (`ck_run_corrections_one_run`); the column held to its table's (`ck_run_corrections_column`) |
| `flow_steps` | revision of a step (2.5.0, schema 23) | PK `flow_step_id`; **partial** UNIQUE `(code) WHERE deleted_at IS NULL`; `ck_flow_steps_why` - `why_not_recoverable` said exactly where `recoverable` is no |
| `flow_kinds` | revision of a kind (schema 23) | PK `flow_kind_id`; **partial** UNIQUE `(code) WHERE deleted_at IS NULL`; `ck_flow_kinds_level` - a backup kind has a level, a restore kind none |
| `flow_kind_match` | field a kind matches (schema 23) | PK `flow_kind_match_id`; FK to `flow_kinds`; **partial** UNIQUE `(flow_kind_id, field)` among the live rows |
| `flow_kind_steps` | step of a kind at its number (schema 23) | PK `flow_kind_step_id`; FK to `flow_kinds` and `flow_steps`; **partial** UNIQUE `(flow_kind_id, number)` and `(flow_kind_id, flow_step_id)` among the live rows |
| `run_steps` | step of one run (schema 23) | PK `run_step_id`; FK to `flow_kind_steps`, `backup_runs`, `restore_runs` (its run, the offload run that carried it, the run that recovered it); exactly one run (`ck_run_steps_one_run`); UNIQUE `(backup_run_id, number)`, `(restore_run_id, number)`; `off_field` set exactly where `state` is off |
| `flow_seed_loads` | revision of the seed written (schema 23) | PK `flow_seed_load_id`; UNIQUE `(revision)` |

What the shape guarantees:

- **A row reads on its own.** The `server_id`s, the file name and the `file_type` are repeated on
  each per-file and per-attempt row, so a row exported or read alone still says where a file came
  from and where it went.
- **"Proven" is the store's rule.** A per-file verdict of `match`, `copied` or `recopied` is refused
  unless `checksum_target_after_copy` equals `checksum_source_before_copy`; an attempt `match` the
  same; `copy_attempts` never exceeds `copy_max_retry + 1`; a backup file has its checksum unless its
  verdict says it could not be hashed. A writer cannot forget these - the `CHECK`s hold them.
- **One list per word.** `file_type`, the verdicts, the check results, the virus-scan status: each a
  list in `dbabrain/lib/integrity.py`, and the `CHECK`s are built from those lists.
- **A run never ends before it starts** (2.5.0, 2.2.0.13). `backup_runs` 25517 and 1378 were stored ending 43 s
  and 22 s before they started: both moments were the worker's wall clock, read twice, and the worker host's clock is
  set back about a minute every day at ~12:00Z. A run dbabrain runs reads the wall clock once, at its start, and
  its end is that start plus its length on `time.monotonic()` (`lib/run_clock.py`): the backup's claim hands the
  run its clock; the catalog holds the clock of each `backup_runs` / `restore_runs` row it started in this process
  (a restore, a copy-only, an offload), and `set_restore_run(end=True)` / `finish_backup_run` end it on that clock.
  Every writer of an end - `record_backup`, `finish_backup_run`, `set_restore_run`, the sweep's
  `close_ended_restore_run` - refuses an end before the row's start by name, before it reaches the store. **Not
  held by the database**: a `CHECK (ended_at IS NULL OR ended_at >= started_at)` on the run tables would need a
  schema step on the live PostgreSQL store, the operator's call; `job_runs` has the same hazard in every writer
  that reads the wall clock for `finished_at` (the backup run's own row and a restore's step-11 row are on the
  run's clock now).
- **The first checksum is never updated** (the operator, 2026-10-29: *backup, restore*). A backup
  file's `checksum_after_backup`, and a copied file's `checksum_after_backup`,
  `checksum_source_before_copy`, `checksum_target_before_copy` and `checksum_target_after_copy`,
  are written once - an empty one may be filled, the same value again is harmless, any other value
  is refused (`backup_catalog.FIRST_CHECKSUMS`, held in the one update path every writer goes
  through). They are the evidence every later check is held to: one that could be rewritten would
  let a changed backup be "fixed" by recording its new hash. A later hash is a row of its own
  (`backup_file_checks`, `copy_attempts`) or `checksum_last_check` / `*_checked_at`. **The
  database holds it too**, against any writer - a hand-written `UPDATE`, another tool: a `BEFORE
  UPDATE` trigger per table (`trg_backup_files_first_checksum`,
  `trg_restore_run_files_first_checksum`), SQLite's `RAISE(ABORT)` and PostgreSQL's
  `dbabrain_first_checksum_guard()`, created with the tables. Only a database owner who drops
  the trigger can get past it. **The first size is held the same way**: `backup_files.size_bytes`
  and `restore_run_files.size_source_bytes`; a later size is `size_now` on a check.
- **Every file states its size in bytes** (the operator, 2026-10-29). Each backup script measures
  what it wrote (`stat -c %s`, `.Length`, `du -sb` for a PostgreSQL base-backup directory). A file
  whose size could not be read is `size_failed`, never `ok`, and `ck_backup_files_sized` refuses an
  `ok` file with no size.
- **Each restore marks the files it used** (the operator, 2026-10-29: *when, server_id, target_id,
  result*). `backup_files.last_restore_run_id` / `_at` / `_action` / `_target_server_id` /
  `_result` (the run's phase) / `_verdict` (this file's copy verdict); the source is the row's own
  `server_id`. Only the store writes them (`_mark_used`), on every write to the run or its files, so
  the result follows the run to its end, and a mark only moves forward. NULL means never used. Every
  use, not only the last, is a `restore_run_files` row; `server_backup_files` counts them
  (`used_count`), plus the ones that restored the file OK (`restored_ok_count`): a proven copy in a
  `restore` run that ended `done`. A copy-only run proves a copy, never a restore.
- **The repository copy** (schema 2, 1.240; schema 3, its retention). `backup_files` carries
  `offload_state` (NULL - the entry does not offload; `pending`, `verified`, `failed`,
  `quarantined`, `expired`), `offload_server_id`, `offload_path`, `offload_run_id`,
  `offload_attempted_at`, `offload_verified_at`, `offload_error`, `source_deleted_at` and
  `offload_expired_at`. The copy itself is a `restore_runs` row of action `offload` (with its
  files and attempts), which is never a use of the file: `_mark_used` and `used_count` leave it
  out. Two rules are held by the store on every backend, and by constraints on PostgreSQL:
  `ck_backup_files_offload_verified` (a verified copy names its place, run and time) and
  `ck_backup_files_source_deleted_after_copy` (a source is deleted only after its copy is
  verified), and `ck_backup_files_offload_expired` (only a verified copy expires, and says when).
  A restore from the repository reads each file's proof from the offload runs' own file rows
  (`repository_proofs`), so a base backup's members are proven too. A check of the repository copy is a `backup_file_checks` row with `location
  repository`. It never moves the source's own `on_disk` / `checksum_matches` / `state`. A proven
  copy's size equals its source's (`ck_restore_run_files_size`, 1.245).
- **Schema versions 2 and 3 are reached in place** (`_migrate`). The new columns are added where
  missing. On PostgreSQL the list CHECKs (`WIDENED_CHECKS`: `restore_runs.action`,
  `backup_file_checks.checked_by` / `location`, `backup_files.offload_state`, every `file_type` ...) are
  named ones (`ck_<table>_<column>`), declared by that name in the `CREATE TABLE` (2.3 - before, a new
  table's `file_type` carried a column CHECK the start then dropped), and so is every added rule - the
  size rule `NOT VALID`. **A CHECK is never dropped (2.3):** one a table lacks is added; one it holds is
  compared with this version's, as PostgreSQL writes it (`pg_get_constraintdef` of the same text added
  to a temporary copy of the table's shape, in a savepoint rolled back), `NOT VALID` aside; one that
  says something else, or version 1's backend-named column CHECK (`<table>_<column>_check`), stops the
  start with `StoreTableNotAsBuilt` naming both texts - a list that grows is changed by hand. SQLite
  cannot alter a constraint, so it gets the columns only.
- **Schema version 4** (0.35.0, 1.248): `restore_runs.tier` (`daily` / `weekly` / `monthly` / NULL),
  the drill's tier recorded per run, added in place (`RUN_COLUMNS`). The reports judge a drill by it
  without reading the backup app's configuration (`lib.drill_tiers`).
- **Schema version 5** (0.35.0, 1.224): `backup_files.row_hash`, a hash chain per entry. Each row's
  hash is sha256 over the entry's previous `row_hash` and the row's own fields that never change
  (`CHAIN_FIELDS`: names, path, size, checksum, times, baseline), taken over the row as stored. The
  state, the checks and the offload move later and are not in it. `catalog-verify-chain` walks it;
  rows written before version 5 carry NULL and are counted, not judged.
- **Schema version 6** (0.35.0, 1.233): `backup_files.pruned_by`, what removed a pruned file. It
  holds the retention window of its type, found by the scrub, or the offload's release.
- **Schema version 7** (0.35.0, 1.233): `backup_runs.retention_json` and `pitr_reach_seconds`, the
  retention each run's job stated and its point-in-time reach. NULL with a retention stated means
  kept, no limit by age. The pages read them here (`retention_by_entry`).
- **No foreign key to `job_runs`.** `job_run_id` is a plain column: `job_runs` ages out, and a real
  key into it blocked the archive sweep before (the run requests above).
- **The virus-scan columns are NULL until a scan runs** - NULL is "never scanned", not "clean".
- **Where the file is on its server, and whether it still is** (the operator, 2026-10-29). A backup
  file has `file_path` - where the engine wrote it, inside its container when it runs in one - and
  `host_path`, the same file on the server itself through the container's mount (`''` for a file
  in no mount: it lives in the container alone), with `container_name`. `on_disk` and
  `checksum_matches` answer *is it still there* and *is it still the bytes the backup wrote*,
  **against the checksum this catalog stored**, as of `last_checked_at`: 1 / 0, NULL = not known.
  A copied file carries the same on **both** sides - `source_host_path` / `target_host_path`,
  `source_on_disk` / `source_checksum_matches` / `source_checked_at` and the `target_` three - held
  to `checksum_after_backup`, or, for a file no backup recorded, the source's hash at the copy.
  The comparison is the store's own (`check_backup_file`, `check_run_file`): a caller hands in what
  it found on disk, never a verdict.

`copy_max_retry` comes from the restore entry's `integrity` block and is required on every run row:
the store never fills it in (`docs/08_backup_restore_app.md`, *The copy gate*).

**Schema 8 (0.39.0).** `restore_chain_files`, and `restore_runs.landed_json` - what the target
itself recorded of where each restored database stopped (the name it landed under, its state, the
STOPAT, the end of the last backup applied, the verdict). Both additive: a store of schema 7 gains
them on the first run of 0.39.0. While a node of an earlier build shares the store, each side re-runs
its own DDL when it finds the other's version recorded - nothing is lost, the rows of the new table
are simply not read by the older build.

**Schema 15 (2.1.0, G-25).** `catalog_corrections` - one row per correction of a catalogued file's
`file_type` (`CORRECTABLE_COLUMNS`; a name, path, size or checksum is evidence and never corrected):
`file_id`, `column_name`, `old_value`, `new_value`, `how` (`applied` - the command changed the rows;
`recorded` - they were changed outside dbabrain, and the record catches up), `tables_changed`,
`reason`, `corrected_by`, `app_version`, `corrected_at`. Additive. `file_type` is in a row's hash, so
`catalog-verify-chain` hashes a corrected row with the value of its **first** correction's `old_value` -
the value it was written with - and counts it (`corrected`): the chain holds and the correction shows.

**Schema 17 (2.1.0, 1.570).** A backup file's **chain coordinates** - its place in its engine's log sequence
(the operator, 2026-12-11: *store first_lsn, last_lsn, checkpoint_lsn, database_backup_lsn, differential_base_lsn
when a backup file is catalogued, and compute the log chain by LSN instead of by date; for PostgreSQL and Oracle
too*): `backup_files.chain_first`, `chain_last`, `chain_checkpoint`, `chain_base`, `chain_diff_base`,
`chain_timeline`, all `VARCHAR(40) NULL`. One meaning per engine (`lib.chain_coordinates`):

| Column | SQL Server (`msdb.dbo.backupset`) | PostgreSQL | Oracle (`V$BACKUP_*`) |
| --- | --- | --- | --- |
| `chain_first` | `first_lsn` | base: earliest WAL-Ranges `Start-LSN`; WAL segment: its first LSN | archivelog set: min `first_change#` |
| `chain_last` | `last_lsn` | base: latest `End-LSN`; WAL segment: the next segment's first LSN | archivelog set: max `next_change#` |
| `chain_checkpoint` | `checkpoint_lsn` | base: its start (what an incremental names) | level 0/1: min datafile `checkpoint_change#` |
| `chain_base` | `database_backup_lsn` | - | - |
| `chain_diff_base` | `differential_base_lsn` | incremental: its parent's earliest start (`INCREMENTAL FROM LSN`) | level 1: min datafile `incremental_change#` |
| `chain_timeline` | - | base: its last WAL-Ranges timeline; WAL: the name's | `resetlogs_change#` |
| `chain_sequence_first` | - | - | archivelog set: min `sequence#` (schema 24) |
| `chain_sequence_last` | - | - | archivelog set: max `sequence#` (schema 24) |

**Schema 24 (2.6.0.4).** `chain_sequence_first` / `chain_sequence_last`: an Oracle archivelog set's sequences, which
join it to the next log of its thread (`chain_base`) - an SCN may jump between two logs of a thread, which Oracle
allows, and joined by SCN the RAC source's eleven such logs of 2026-12-19 read as missing. A set with no sequence has
no place in a chain, as one with no range; `catalog-chain-coordinates` asks the source for the sets catalogued
before, while it keeps their record (`control_file_record_keep_time`, 7 days there).

**Schema 25 (2.6.0.4).** `backup_runs.redo_threads_json` (the declared `output_redo_threads_record`): each redo
thread's state as an Oracle source stated it right after the run (`V$THREAD`: status, last redo sequence and SCN), or
why it could not be asked. A thread `CLOSED` then, whose logs the chain walked to its last sequence, holds back no
moment of the chain up to when it was read (`lib.chain_coordinates.closed_until`) - with one RAC node off, every
later moment was refused. Nullable, added by the start; a run before it states no thread, and every thread is then
read as open.

**Schema 26 (2.4.0.1, layer 2).** A signature beside each fact a restore, a prune or a release acts on, made with
the node's data key (`db.data_signing`): `backup_files.row_sig` (the row as written and its `row_hash`), `late_sig`
(a late first checksum), `offload_sig` (where the repository copy is, the source's release),
`restore_run_files.proof_sig` (a proven copy), `backup_runs.chain_sig` (the RMAN chain), `catalog_corrections.sig`,
`restore_runs.plan_sig` (the ordered chain a restore applies). `VARCHAR(200) NULL`, added by the start; each written in
its fact's own transaction, over the values read back from the store. Beside the row hash, not in it:
`catalog-verify-chain` still needs no key. Rows written before it carry none.

**Schema 27 (2.4.0.1, phase 2.4).** `data_signing_runs` - the one run that signed the rows written before 26
(`one_run` unique: once per node; `dkid`, `started_at`, `ended_at`, `snapshot_json` the highest id of each table it
read, `counts_json` per kind signed / as found / refused / already, `by_whom`, `app_version`) - and
`data_signing_refusals` (`signing_run_id` FK, `table_name`, `row_id` unique per table, `why`): a row refused then reads
`refused_at_migration` for ever. Written by `BackupCatalogStore.sign_existing` (`backup_restore catalog-sign-existing`).

**Decimal digits, compared as integers by the reader** - not `NUMERIC`: SQL Server's LSN is `numeric(25,0)`,
wider than a 64-bit integer, and the store's `NUMERIC` is SQLite's `REAL` and a float when PostgreSQL's is read
back (`db.backend`), which drops an LSN's last digits. A PostgreSQL `X/Y` LSN is stored as its 64-bit position.
NULL is *not known* - every row catalogued before schema 17, and a file its engine gave none for (a controlfile
piece, an archivelog set of two redo threads, a `.backup` / `.history` file): such a row has no place in a chain -
a chain that needs it stops there and names it until `catalog-chain-coordinates` fills it (2.5.0.1; never read by
the order the backups ended in). Written when the file is catalogued - from the backup script's
receipt (`chain=`, PostgreSQL's `wal_ranges=`; a WAL segment's from its name and size) or, right after the run,
from the source through `run-sql` - and by `catalog-chain-coordinates` for older rows
([`08_backup_restore_app.md`](./08_backup_restore_app.md#chain-coordinates-catalog-chain-coordinates-1570)).
`fill_chain_coordinates` writes a column only where it is NULL: a coordinate is never rewritten. Not in a row's
hash (`CHAIN_FIELDS`): an older row filled later still verifies. Additive: a store of schema 16 gains the six
columns on its next initialize (`RUN_COLUMNS`).

**Schema 21 (2.5.0.3).** `catalog_corrections` records a file's **`backup_started_at` / `backup_ended_at` given
later** to a row written without them - from the source's own record (SQL Server's `msdb.dbo.backupset`, in UTC by
that backup's `time_zone`), by `catalog-chain-coordinates` or the read after a run
([`08_backup_restore_app.md`](./08_backup_restore_app.md#chain-coordinates-catalog-chain-coordinates-1570)). Both
are in the row hash (`CHAIN_FIELDS`), so a fill without a record would read as tampering: `column_name` takes
`file_type`, `backup_started_at`, `backup_ended_at` (`CORRECTED_COLUMNS`; `catalog-correct` still changes the type
only - `CORRECTABLE_COLUMNS`), its list CHECK by a name of ours (`ck_catalog_corrections_column_name`, `WIDENED_CHECKS`),
and `old_value` is NULL for such a row - the value it was written with, which `catalog-verify-chain` hashes it with
(`_first_values`, `_as_written`). Written by `BackupCatalogStore.correct_backup_times` only where the row holds none:
a moment written is never changed. Files catalogued from what was found on their server since (`catalog-backfill`, a
dead run's adopted files) are asked of their source first and written with their moments - nothing to correct.

The migration changes no stored rule by itself (2.3). **PostgreSQL**: a store made before holds the column CHECK
`catalog_corrections_column_name_check` and `old_value` NOT NULL; its start stops at each in turn, naming
`db.cli widen-catalog-check --name catalog_corrections_column_name_check` and then `--name
catalog_corrections_old_value_not_null` (each `--apply` once; see *widen-catalog-check* above). No table is rebuilt
and no column type changes, so `db migrate-types` reads the store as before. **SQLite**: a catalog made before keeps
its `catalog_corrections` as it was made - SQLite cannot change a table's rules in place and dbabrain does not rebuild
a table - and records version 21; there a moment is not written and the answer says why
(`time_corrections_refused`), while a `file_type` correction works as before.

**Schema 22 (2.5.0, 2.2.0.11 / 2.2.0.13).** `run_corrections` - one row per correction of a **run row**'s column by
`catalog-correct-run` ([`08_backup_restore_app.md`](./08_backup_restore_app.md#correcting-a-run-rows-record-catalog-correct-run-250)):
the run (`backup_run_id` or `restore_run_id`, exactly one, each a foreign key), `column_name`, the value the row held
(`old_value`) and the one it holds after (`new_value`), `proof` - what in the store proves the new value, the rows and
the values it was read from - `tables_changed`, `reason`, `corrected_by`, `app_version`, `corrected_at`. A table of
its own beside `catalog_corrections`, not more columns on it: a run row is no backup file - it has no `file_id`, no
row hash - and making `catalog_corrections.file_id` nullable and widening its column list would have been two more
operator steps for nothing. The corrected run row holds the new value, so every page and report reads it there, as
a corrected `file_type` is read off its row; `run_corrections` keeps what it held. Two columns only
(`RUN_CORRECTABLE`): `backup_runs.ended_at` and `restore_runs.phase`, held by `ck_run_corrections_column`.
**Additive**: a new table the start makes whole on both backends (`CREATE TABLE IF NOT EXISTS`) - no stored rule
changes, so no `widen-catalog-check` step comes with it; a store of schema 21 gains it on its next initialize.

**Schema 23 (2.5.0, 2.2.0.5).** The step lists of every backup and restore, one per kind, as rows of the store - the
plan is [`audits/20261217_plan_backup_restore_steps_in_the_store.md`](../audits/20261217_plan_backup_restore_steps_in_the_store.md).
Six new tables (`flow_steps`, `flow_kinds`, `flow_kind_match`, `flow_kind_steps`, `run_steps`, `flow_seed_loads`,
above), each with its keys in full on both backends; a revision soft-deletes the row it replaces, so a code, a
kind's number and a kind's step are unique among the live rows (partial unique indexes). **Where the first rows come
from:** the packaged seed `dbabrain/db/catalogue/flow_steps_seed.json` (its model `flow_steps_seed`), written by the
start when the store holds an older revision - its revision is kept in `schema_meta` as `FlowStepsSeed`, beside the
catalog's own version, and each load is a `flow_seed_loads` row. Between versions **the store is the authority**:
`db flow-steps` lists, shows, sets (a step, or a kind with its match and its whole list, as a new revision) and
retires (a step no kind holds, or a kind), each write dry unless `apply`, saying who and why. A list that would
break a rule - a number twice in a kind, a gap, a step twice in a kind, a code two steps hold, a function the
reference does not list, step 0 not the plan - is refused by name and nothing is written. **A new version's list is
followed** (the operator, 2026-12-17): a seed of a newer revision is written over the kinds and steps it names, and
each operator's row it replaces is named in its load's `replaced_json`. **Additive**: six new tables the start makes
whole (`CREATE TABLE IF NOT EXISTS`), then the seed's rows; no table that was there changes, so no operator step
comes with it. A run made before has no `run_steps`, and none is invented. A later backup's recover step reads
`flow_steps.open_backup_steps`: the `run_steps` of earlier runs of one level on one server that `failed` and are
`recoverable: yes`, oldest first - by the server and the run's level, never by an entry's name. **Seed revision 2**
(S5, Q10): a backup kind matches a job's stated `level`, not its `job` name. **A backup's run** opens its
`backup_runs` row `RUNNING` at step 0 and writes its `run_steps` there; the row is filled whole at its end
(`record_backup`'s `backup_run_id`), or by the adoption of a run that died (`open_backup_run`), and
`job_runs_catalogued` counts only a written row.

## AI Assistant (`ai_*`) - 0.34.0

Written by `dbabrain/db/ai_assist_store.py` (schema `AiAssistStore` 1) for the Telegram AI
assistant ([`07_telegram_app.md`](./07_telegram_app.md#the-ai-assistant-0340)). Every key in
full; no foreign key to `telegram_messages` / `telegram_send_messages`, which age out.

| Table | One row per | Natural key |
| --- | --- | --- |
| `ai_conversations` | conversation of one user in one chat; `closed_reason` `new` / `idle` / `length` | `(chat_id, user_id, created_at)` |
| `ai_requests` | message the assistant read: a `question`, or a `command` (`/new`, `/usage`, `/help`, or a message left to others) - **a refused question is a row** (`status blocked`, `reason`). Tokens (input, output, cache read, cache write, total), `cost_usd`, turns, tool calls, `answer_text`, `reply_send_ids`; a running question holds `est_tokens` / `est_cost_usd` in the limits | `(chat_id, message_id)` - the claim |
| `ai_messages` | message of the conversation exactly as the model takes it (thinking blocks included) | `(ai_conversation_id, seq)` |
| `ai_api_calls` | call to the model: model asked and served, Anthropic's `request-id`, stop reason and details, the four token counts, `cost_usd`, `price_known`, duration, the whole response | `(ai_request_id, turn_no)` |
| `ai_tool_runs` | tool call: input, output (redacted, up to `tool_kept_output_chars`), characters sent, error, rows, duration | `(ai_request_id, tool_use_id)` |

```sql
-- What the assistant cost this month, by user
SELECT user_id, user_name, COUNT(*) AS questions, SUM(total_tokens) AS tokens, SUM(cost_usd) AS usd
FROM ai_requests WHERE kind = 'question' AND status <> 'blocked' AND started_at >= '2026-11-01T00:00:00Z'
GROUP BY user_id, user_name;
```

`python -m dbabrain.telegram.cli ai-usage --days 30 --by user|day|model` and
`ai-show --id <ai_request_id>` (the question with every message, call and tool run) read them back.

**The report pages' corner box** (2.1, 1.569; schema `AiAssistStore` 3): two more tables, written by the web
console and the assistant's job. A question asked in the box is answered as any question - its request, calls
and tool runs are the rows above, under `chat_id` / `user_id` `web:<console username>`; these keep what the
box itself was asked and left, with who, where and when (petweb's record of its AI and feedback boxes).

| Table | One row per | Natural key |
| --- | --- | --- |
| `ai_web_questions` | question asked in the box: `web_username`, `web_user_name`, `web_user_level`, `page`, `lang`, `turn` (1 = the box's talk started again: a new conversation), `question`, `client_ip`, `user_agent`; `status` `queued` (the console) -> `taken` (the job, once) -> `answered` / `failed` (the answer or the refusal in `answer_text`, why in `reason`, its `ai_request_id`), or `expired` (withdrawn by the console when nothing took it in `web_answer_wait_seconds`); `asked_at`, `taken_at`, `answered_at` | `ai_web_question_id`; `ai_request_id` unique |
| `web_feedback` | message left in the box's feedback, bug or question-for-a-person tab: `kind` (`feedback` / `bug` / `question`), `message`, `email` (optional), `page`, `lang`, the reader (`web_username`, `web_user_name`, `web_user_level`, `client_ip`, `user_agent`), `nonce`, `state` (`new` / `seen` / `done`), `node_host`, `app_version`, `created_at` | `nonce` - a send retried is kept once |

```sql
-- What was asked in the report pages' box this week, and what it cost
SELECT q.asked_at, q.web_username, q.page, q.status, q.question, r.cost_usd
FROM ai_web_questions q LEFT JOIN ai_requests r ON r.ai_request_id = q.ai_request_id
WHERE q.asked_at >= '2026-12-07T00:00:00Z' ORDER BY q.ai_web_question_id DESC;
```

## MCP users and every MCP request (`mcp_*`) - schema 8, 2.3.0.1; the node's registration - schema 9; dbabrain.dev's request id - schema 10; the data keys and the build - schema 11

The operator, 2026-12-17: *each time dbabrain receives an MCP request it must store the whole request ... after it
runs, store its result too; each request with a primary key entirely its own, a foreign key to the users table* -
and *never delete*. The same day: the users and roles live in the store, written only by the admin's commands. The
plan is `audits/20261217_plan_mcp_users_levels_grants.md` (2.4-2.6a). `DbaBrainStore.initialize` makes the eight
tables from `store_schema.MCP_SCHEMA_SQL` (`mcp_schema_sql(backend)`); everything that writes them is
`dbabrain/db/mcp_requests.py`.

**Migration.** `SCHEMA_VERSION` 7 -> 8 (`DbaBrainStore`'s rows `SCHEMA_OWNER` and `SCHEMA_ROW` in `schema_meta`). The tables are new and made by
`CREATE ... IF NOT EXISTS`, so an existing PostgreSQL store gets them from its own `initialize` the first time a
process of this version finds the marker at 7 - under the schema lock, no rewrite of any table, no step by hand.
`db.cli init` does the same at once. **Schema 9** (2.3, the operator 2026-12-17: *one place, not two*) adds
`mcp_node_registration` the same way - a new table, `CREATE ... IF NOT EXISTS`, nothing rewritten - and nothing moves
into it: what earlier 2.3 candidates kept as refs of the secret file is not read (no fallback); a node linked before
relinks (`dbabrain mcp connect --relink`) and registers again. **Schema 10** (2.3, the operator 2026-12-17: *store both
ids in both places*) adds **`relay_request_id`** to `mcp_requests` and `mcp_unknown_account_frames` - dbabrain.dev's
`DBB_REQUESTS.request_id` of a relayed call, read from the frame's verified pass (`lib.frame_pass`), never from
anything unsigned: `VARCHAR(36) NULL`, CHECK 36 characters when present, an index on each. `ALTER TABLE ... ADD COLUMN`
on SQLite and PostgreSQL alike (`store_schema.add_relay_request_columns`, asked through `PRAGMA table_info`, which
PostgreSQL reads from its catalog): nothing is rebuilt or copied, and every row before keeps `NULL`. A new store gets
the column the same way, after `MCP_SCHEMA_SQL`, so it has one definition. **`NULL` is also every local call's**
(stdio): it came through no dbabrain.dev request. dbabrain.dev keeps the other way round - the frame's id and this
row's `request_id` on its `DBB_REQUESTS` row ([16](./16_mcp_app.md#both-ids-of-a-relayed-call-in-both-places-oracle0005-store-schema-10)).
**Schema 11** (2.4.0.1, the operator 2026-12-18: *every registered node gets its data key*; *record the build only*)
adds three tables the same way - `CREATE ... IF NOT EXISTS`, nothing rebuilt, no row of an earlier table touched:
`mcp_node_data_identity`, `mcp_node_data_keys` and `mcp_node_builds` (`dbabrain/db/data_keys.py`). Tables of their
own, not fields of the registration's envelope: `db.node_certificate` refuses a field it does not know, so a new one
there would stop an older process sharing the store.

| Table | Key | Rules the store holds itself |
| --- | --- | --- |
| `mcp_node_registration` | `registration_id` | (schema 9) FK `node_id` -> `mcp_node_identity`; one envelope `state_envelope` (valid JSON, sealed with the store's passphrase - PBKDF2-SHA256 + Fernet, as `repository_keys` and `backup_certificates`) holding the node token, linked account, server record, certificate, signed status and N; `state_version >= 1`, raised by each write, which is made only over the version it read; one ACTIVE row per `node_id` (partial unique index); `retired_at` / `retired_reason` set together, `replaced_by` FK to its own table - a passphrase change re-seals it as a new row and retires the old one (`db.envelope_generations`, `dbabrain control rotate-passphrase`). Its own table rather than columns of `mcp_node_identity`: that row is made once and never changes, and a re-seal is a new row |
| `mcp_node_data_identity` | `identity_id` | (schema 11) FK `node_id` -> `mcp_node_identity`; `recipient` the `age1...` public half (62 characters); `identity_envelope` the `AGE-SECRET-KEY-1...` sealed with the store's passphrase, as `mcp_node_registration`'s; one ACTIVE row per `node_id` (partial unique index); `retired_at` / `retired_reason` together, `replaced_by` FK to its own table - a passphrase change re-seals it as a new row (`db.passphrase_rotation`); kept across a relink |
| `mcp_node_data_keys` | `dkid` | (schema 11) FK `node_id`; `cert_id` UNIQUE; `certificate` - the `dbbr1` as received, which carries the key wrapped to the node and is its own proof; `recipient`; `received_at`. Never deleted: a key from before a rotation or a relink still verifies what it signed |
| `mcp_node_builds` | `build_record_id` | (schema 11) FK `node_id`; `build_digest` (64), `stated_version`, `state` NULL or release / changed / unknown_version, `why` (required when there is no state), `answer_json` - dbabrain.dev's word as received; a row when the word changes, not per ask |
| `mcp_roles` | `role_id` | `grants_json` valid JSON; soft delete (`deleted_at`) |
| `mcp_users` | `user_id` | `level >= 0` (the top, `admin_level`, is checked by `lib` before a write); `roles_json`, `grants_json`, `allowed_apps_json` valid JSON; `tunnel_key_seconds` NULL or >= 1; soft delete. No email column |
| `mcp_user_changes` | `change_id` (uuid) | `object` in user / role / tie / invite; `changed_by` NOT NULL; `before_json` / `after_json`. One row per write, in the write's own transaction |
| `mcp_user_accounts` | `binding_id` (uuid) | FK `user_id` -> `mcp_users`; UNIQUE (`account`) and UNIQUE (`user_id`) WHERE `unbound_at IS NULL` - one live tie per email and per user; `unbound_at`/`unbound_by` set together, never before `bound_at` |
| `mcp_user_invites` | `invite_id` (uuid) | FK `user_id`; UNIQUE `token_sha256` (64 hex - never the token); FK (`binding_id`, `user_id`) -> the tie it made; redeemed fields all set or all NULL; never both redeemed and revoked |
| `mcp_user_clients` | (`binding_id`, `oauth_client_id`) | (schema 13, ORD 568) FK `binding_id` -> `mcp_user_accounts`; `allowed_at`/`allowed_by` NOT NULL; `revoked_at`/`revoked_by` set together. A key of a client_id not listed and live here is refused |
| `mcp_user_keys` | `key_id` (the Worker's id) | FK `binding_id`; UNIQUE (`binding_id`, `oauth_client_id`) WHERE `ended_at IS NULL` - one live key per user and app; `ended_why` in expired / rotated / revoked / too_long / before_tie (`ck_mcp_user_keys_ended_why`, schema 12); `expires_at <= issued_at + lifetime_seconds` unless `too_long` |
| `mcp_requests` | `request_id` (uuid) | FK `user_id` NOT NULL; FK (`binding_id`, `user_id`) -> the tie that held; FK `key_id`, NULL only when `via = 'local'`; `status` in received / running / done / failed / refused / interrupted; `verdict` pending / allowed / `refused_*`, and `refused` exactly when the verdict is a refusal; only `allowed` runs; `frame_id` and (schema 10) `relay_request_id` - the frame's id and dbabrain.dev's request id, from the pass, NULL for a local call |
| `mcp_unknown_account_frames` | `frame_key` (uuid) | the frame of an email that is no user's - no user, so no FK; `verdict` `refused_*`; `frame_id`, `relay_request_id` as above |

Indexes on `mcp_requests`: `(user_id, received_at)`, `(received_at)`, `(verdict) WHERE verdict <> 'allowed'`,
`(frame_id)` (a frame id seen twice is kept twice: the replay shows, the store does not refuse it), `(host_name)
WHERE status IN ('received', 'running')`, `(relay_request_id)` (schema 10; and on `mcp_unknown_account_frames`).

**What differs from the plan, and why.** A document column is `JSON`, as every store document is (not `jsonb`), and
`server_ids` is a JSON list, not `text[]` (SQLite has no arrays). A uuid is `VARCHAR(36)`. `job_run_id` has no
foreign key: `job_runs` rows move to `job_runs_history`, and a key would stop that sweep (`store_keys`). `frame_id`
is indexed, not UNIQUE per day (above). A key stated longer than its lifetime is recorded, ended `too_long`, so the
request that came with it can name it. The key-lifetime CHECK is the one statement written per backend: PostgreSQL
compares epochs, SQLite Julian days (to within a millisecond); `key_seen` holds it exactly before any write.

**The flow.** `request_received` writes the row (`received`, verdict `pending`) before anything is decided, with
the tie that holds now and the request after the node's redactor - a value of a secret-shaped field
(`lib.mcp_tools.secrets_carried`) is stored `[redacted]` whatever the caller sent. A row that cannot be written raises
`McpRequestNotStored`, and the call is refused. Then `request_verdict` (once), `request_running`, `request_finished`
(`finished_at`, `duration_ms`, the whole answer as sent and its length). `close_interrupted` closes this host's rows
left `received` / `running` - only this host's: master and worker share one store.

**Ties.** A live tie ends only by a redeemed invite of that user or the explicit `account_untie` - and with the user
on `user_remove` (which also revokes its open invites); every tie that ends revokes its live keys. `tie_account` ties
only a user tied to no email: a user already tied is refused (`already_tied`) until it is untied. Making,
revoking or letting an invite end, or a refused redemption, never touches it. A moment that would end a tie before it
began (the worker's clock steps back a minute a day) ends it at its `bound_at`.

**Read.** `users_and_roles` answers every live role and user with its live `account`; `users_version` is the row count
of `mcp_user_changes` (it only grows), so a node re-reads only when it moves. `read-store` reads every `mcp_*` table
(none is in `store_blocked_tables`) and marks its answer untrusted, as every `store-query`. **Nothing deletes a row of
the eight tables** - `tests/db/test_the_mcp_users_table.py` fails on any `DELETE` / `TRUNCATE` of them in `dbabrain/`
(nor of `mcp_node_identity` / `mcp_node_registration` / `mcp_node_data_identity` / `mcp_node_data_keys` /
`mcp_node_builds`, which are in `MCP_TABLES` too).

## The store read back for a person (`db.cli`)

Three `db.cli` commands answer from the store for a person or a report, and the modules behind
them live here with the store they read (0.25.0). They were `common`'s until the operator put `db`
under rules R03 - *`db` does not import `common` either*; they import only `lib`, and nothing but
`db.cli` uses them.

| Module | Responsibility | Key public API |
| --- | --- | --- |
| `index_check.py` | (2.1, G-08, G-10) The indexes the store's code declares - read from the `CREATE INDEX` statements of this package - against the live ones; `db.cli check` prints and exits 1 on a missing or INVALID index, `db.cli build-index` builds one with its declared statement; `RETIRED` the indexes it no longer declares, `db.cli retire-index` drops one | `RETIRED`, `declared_indexes`, `live_indexes`, `compare`, `declared_statement`, `concurrently`, `index_state` |
| `store_sessions.py` | (2.1, G-11) The name each store connection gives itself (`<application_name>:<app>:<pid>`), the store's sessions beside the running jobs, and stopping one of dbabrain's own | `session_name`, `store_sessions`, `running_jobs`, `stop_session` |
| `read_only_query.py` | (0.38.0, 1.312 - moved down from `telegram.ai_tools`) The store read for a model: `store_schema` (its tables and columns, a blocked table neither listed nor readable) and `store_query` (one SELECT through `lib.read_only_sql`, in a read-only transaction with a statement timeout, always rolled back, capped at `max_rows` and saying when it was cut; a column the table does not have is answered with the columns of each table the statement reads - 2.1, G-23). Used by the Telegram assistant, the MCP server and, since 2.88.12, the command line: `db.cli store-schema '{"table": ...}'` and `db.cli store-query '{"sql": "SELECT ...", "max_rows": N}'` (JSON, `@file` or `-`), with the MCP server's limits from `data/mcp_tools.json` - a CLI agent had no way to the store's rows but the ready-made reports (Claude bench round 2). 2.6.0.2: a `reading` (`lib.store_reading`) below the admin level lists and reads the open tables only, refuses a statement naming a closed one, and answers a table with rows held back through a temporary view of its own name, made in the read's transaction (SQLite: dropped after it, its CREATE being outside any transaction) | `store_schema`, `store_query` |
| `restore_drill.py` | Was a restore actually *proven* for this database inside its policy window — the question behind the `restore-drill-status` CLI. A backup that exists is not a backup that restores. | drill status per database |
| `sql_run_history.py` | What the SQL task runner has actually been **doing** — `sql_runs` read back for a person, newest first, each run with the reason it failed. `sql_tasks` answers what is configured; this answers what ran, and the two never import each other. | `collect`, `render` |
| `node_status.py` | (1.0.0, was `jobs.status`) This node's app commands - on this node?, active, last run, its status, due now, inside its window - and metric freshness per target: `db.cli node-status [--json] [--no-metrics]`. It reads by `lib.app_schedule`, the rules the daemon schedules by, so the master's `control worker-status` runs a shared command in the worker's container, not the jobs app's CLI (rules R42; the full suite of 2026-11-21). `python -m dbabrain.jobs.status` still answers, as this module | `build_status`, `render` |
| `telegram_command_history.py` | What *you* last asked the bot, each command written back as the one line that runs it again. A command answered one prompt at a time is not one message — the message that started it says `/spbot_run_sql_task` and nothing else, and its arguments are separate messages further down — so the answers are joined back in argument order. Distinct by that line, with repeats counted. | `collect`, `rebuild_command`, `render` |

## Queries Used by Apps

The App Command Daemon reads latest `job_runs` grouped by `job_code` to decide if each `app_command_id` is due.

The SQL Task Runner reads latest `sql_runs` by `run_key` and writes one row per attempted task/target run. It also reads **every** row still `status='running'` (`fetch_running_sql_runs`, served by `ix_sql_runs_status_created_at`) before each scan: a run abandoned by a killed process stops being the latest of its `run_key` as soon as the next cycle starts, and the reaper that turns it into an `error` and alerts on it would never see it again.

The Metrics Engine writes `metric_runs`, writes many `metric_results`, then rebuilds `target_health` for the run.

The Reports App reads latest `metric_results`, writes `reports`, updates `report_send_state`, and pushes rows into `telegram_send_messages`.

The Telegram App reads pending queue rows where `telegram_send_messages.send_status = 0`, writes send outcomes with `send_status`, `send_date`, and `message_id`, saves updates into `telegram_messages`, and copies command messages into `telegram_command_messages`.

Two outcomes are neither sent nor failed: a row refused for Telegram's **own rate limit** (a 429 is a pause rather than a refusal) and, since 1.2.0, a row that never reached Telegram (a 5xx, a timeout, a reset, a TLS failure) go back to `send_status = 0` through `reset_telegram_send_message_pending`, and the next pass sends them. That method **merges** its `last_fail_text` into `metadata_json` rather than replacing the object — it had no caller until 2026-09-16, and as written a re-queued document row would have lost `document_path` and gone out next cycle as a plain message. (`mark_telegram_send_message_failed` still replaces the object; a `-1` row is terminal and nothing re-sends it.)

`/spbot_list_my_commands` reads one person's own history back out of these two tables at once (`fetch_recent_telegram_command_messages`): `telegram_command_messages` for the commands, left-joined to the **last** `telegram_conversation_states` row carrying the same `source_telegram_command_message_id`, because a command answered one prompt at a time keeps its arguments there and not in the message. Ordered by `telegram_command_message_id`, not by `message_date`: the date is nullable and the two engines disagree about where NULLs sort in a DESC order.

The Backup Restore App writes `backup_restore_history` for restore starts/finishes and also records workflow-level events in `job_runs`.

## Useful Manual Troubleshooting Queries

```sql
-- latest metric results
SELECT *
FROM metric_results
ORDER BY collected_at DESC, result_id DESC
LIMIT 100;

-- pending Telegram queue
SELECT *
FROM telegram_send_messages
WHERE send_status = 0
ORDER BY row_ins_date ASC, send_tlgmsg_id ASC;

-- failed or errored app command runs
SELECT *
FROM job_runs
WHERE status IN ('error', 'timeout', 'FAILED')
   OR level IN ('error', 'critical')
ORDER BY created_at DESC, log_id DESC;

-- latest restore runs
SELECT *
FROM backup_restore_history
ORDER BY restore_start DESC, restore_id DESC
LIMIT 20;

-- latest SQL task failures
SELECT *
FROM sql_runs
WHERE upper(status) <> 'SUCCESS'
ORDER BY created_at DESC, sql_run_id DESC
LIMIT 50;

-- report rows waiting to be pushed
SELECT *
FROM reports
WHERE status = 'created'
ORDER BY created_at ASC, report_id ASC;
```

## Cleanup / Retention Queries

**`job_runs` retention is automatic too — the daemon sweeps it.** `dbabrain.jobs.daemon` calls
`DbaBrainStore.archive_old_job_runs(after_seconds=...)` once every 300 s, right after it has
scheduled due app commands, and **moves** aged rows into `job_runs_history` (`archived_at`
stamped on the way in). Nothing is deleted.

**How old a row is before it moves is the node's own field** (2.3, audit 2026-12-17 F2 - until then
the constant `JOB_RUNS_RETENTION_DAYS = 15` in the daemon): `job_runs_archive_after_seconds` in
`data/store_config.json`, a whole number of seconds above 0 (anything else refuses the file). A
store config without it is **not configured**: no row moves, and the daemon logs
`app.daemon.job_runs_sweep|status=not_configured` once, naming the field. `upgrade-config` (step
`job-runs-archive`) writes `1296000` (15 days) - the value every node ran on - into a node's file
that states none, and says so; a node's own value is kept. `init` writes the same value.

Two properties make it safe to run from the scheduler loop:

* **Bounded work per pass** — one 20 000-row transaction, capped by `max_batches`. The first
  sweep on this store had ~2.5 months to clear; uncapped, that single move would have stalled
  app-command scheduling for as long as it took. Capped, the backlog drains over successive
  passes and steady state (~13k rows/day age out) finishes inside the first batch every time.
* **Every failure is swallowed.** A daemon that cannot archive is a table that grows; a daemon
  that dies is every app command on the node not running.

The pass's mechanics stay in `dbabrain/jobs/daemon.py` (`JOB_RUNS_SWEEP_INTERVAL_SECONDS`,
`JOB_RUNS_SWEEP_BATCH_SIZE`, `JOB_RUNS_SWEEP_MAX_BATCHES`).
A sweep that moved anything logs `app.daemon.job_runs_sweep`.

**Metric retention is automatic — do not hand-delete `metric_results`.** Every `metrics collect`
run starts by calling `MetricStore.archive_old_results(retention_days=archive_days)`
(`metrics/collector.py`, default 30 days, `--archive-days` on the CLI). It **moves** aged rows into
`metric_results_archive` in one transaction; nothing is dropped. A manual `DELETE` here destroys
history the archive was built to keep, and it is why `metric_results_archive` is the second-largest
table in the store.

The remaining tables have no automatic retention, so the queries below are the manual path. **They
are PostgreSQL** — the active backend. SQLite's `strftime('…','now','-N days')` does not exist in
PostgreSQL, and inlining it is exactly the bug that killed the metrics and SLA app commands right
after the cutover (see the pitfalls table above); the store's own code now computes every window in
Python and binds it.

Timestamps are stored as ISO-8601 UTC **text** (`2026-07-31T06:21:18Z`), not as `timestamptz`, so a
cutoff is compared as a string:

```sql
-- sent Telegram queue rows older than 30 days
DELETE FROM telegram_send_messages
WHERE send_status = 1
  AND row_ins_date < to_char(now() AT TIME ZONE 'UTC' - interval '30 days',
                             'YYYY-MM-DD"T"HH24:MI:SS"Z"');

-- saved Telegram updates and parsed commands older than 30 days
DELETE FROM telegram_command_messages
WHERE created_at < to_char(now() AT TIME ZONE 'UTC' - interval '30 days',
                           'YYYY-MM-DD"T"HH24:MI:SS"Z"');

DELETE FROM telegram_messages
WHERE created_at < to_char(now() AT TIME ZONE 'UTC' - interval '30 days',
                           'YYYY-MM-DD"T"HH24:MI:SS"Z"');

```

`job_runs` is deliberately **not** in that list any more: the daemon sweep owns it, and a manual
`DELETE` there destroys history the archive exists to keep. To read archived runs, query
`job_runs_history` — same columns, plus `archived_at`.

Count first with the same predicate, run inside a transaction, and confirm local retention
requirements before committing. On a SQLite store the equivalent cutoff is
`strftime('%Y-%m-%dT%H:%M:%SZ','now','-30 days')` — do not paste that at PostgreSQL, and do not
paste the PostgreSQL form at SQLite.

## Carrying a Stand-in Node's History Back (`backfill-from-sqlite`)

When the worker is stopped and the estate is run from somewhere else — a laptop, a fresh install —
that node's store is a local SQLite file. The work is real; the *record* of it lands in a file
nobody queries, and the shared store shows a hole exactly as wide as the outage. Every question
asked of history afterwards is then answered from a series with a gap in it.

```bash
python -m dbabrain.db.cli backfill-from-sqlite --source <stand-in>/runtime/dbabrain.sqlite --plan-only
python -m dbabrain.db.cli backfill-from-sqlite --source <stand-in>/runtime/dbabrain.sqlite
```

**Read the plan first.** It names, per table, how many rows the source holds and the destination's
own newest row — the watermark the window starts from. A row crosses only if it is strictly newer,
which is what makes the apply safe to repeat: a second run against an unchanged source carries
nothing, and an interrupted one is finished by running it again.

**No row carries its key.** Every primary key here is an identity column, and a store that started
numbering at 1 has ids that are already taken in a store with millions of rows. Rows go in without
their key and the new key is read back — which makes the links the whole problem:

| Link | Without remapping |
| --- | --- |
| `sla_results.sla_run_id` | a real foreign key: the insert is **refused** |
| `metric_results.run_id`, `reports.telegram_send_message_id` | plain integers: accepted and **silently wrong**, pointing at whatever row here holds that number |

The second is worse, because nothing reports it. So parents are carried first, their old-to-new
mapping is kept, and every child is rewritten through it — which is also why the table order in
`dbabrain/db/backfill.py` is not cosmetic.

A link whose parent predates the window has no mapping, and what that costs depends on the column:
nullable (`reports.telegram_send_message_id`) means the row crosses without the link and the count
says so; NOT NULL (`metric_results.run_id`) means the row is **left behind** and counted, because
attaching a measurement to the wrong collection is the failure the whole command is arranged to
prevent. Both numbers are printed at the end.

`target_health` is deliberately not carried: it is current state, rebuilt by the next metrics run,
and carrying it would describe the estate as the stand-in last saw it. A table that neither store
has — `sla_runs` on a store whose SLA app never ran — is skipped rather than raising.

## Schema Export Command

The store's own command (`db.cli`). The root entry point's copy of it - `dbabrain --export-sqlite-schema`,
with the `--message` / `--recent` smoke test beside it - went in 0.24.0: the root holds nothing of its
own (rules R41).

```powershell
python -m dbabrain.db.cli --config config.json export-sqlite-schema
```

**This is SQLite-only, whatever the active backend is.** `db/schema_export.py` opens
`DbaBrainStore(sqlite_path)` — the path form, which always means SQLite — initializes it, and reads
`sqlite_master`/`PRAGMA`. On a PostgreSQL node it therefore describes the local
`runtime/dbabrain.sqlite` file, not the store the apps are writing to, and `runtime/dbabrain_sqlite_structure.json`
is a snapshot of exactly that. It stays useful for the migration path (the SQLite schema is what
`migrate-sqlite-to-postgres` introspects) and as a schema reference, since both backends are built
from the same `initialize()` methods.

To describe the **live** store instead, ask the active backend:

```bash
python -m dbabrain.db.cli --config config.json check --counts        # tables, schema_version, rows
```

```sql
-- columns of the live PostgreSQL store
SELECT table_name, column_name, data_type
FROM information_schema.columns
WHERE table_schema = 'db_ops'
ORDER BY table_name, ordinal_position;
```

### Pointing a node at its own store — `dbabrain db use-store` (2026-09-09)

`data/store_config.json` is catalogued configuration, so it **travels inside a config bundle**: an
`import-data` faithfully points a machine that has never run at the store the bundle came from —
in practice the shared production one. That is right for the file and wrong for a node being
proved, so every procedure that stands one up ended with "now edit that file and change `backend`
to `sqlite`".

There is now a command, because a hand-edit in a procedure is the step that gets skipped, and this
is the one where skipping it writes an unproven build's rows into the record every other node
shares:

```bash
dbabrain db --config config.json use-store sqlite              # this node writes to its own file
dbabrain db --config config.json use-store sqlite --dry-run    # print the change, write nothing
dbabrain db --config config.json use-store postgresql          # and back, once it has proved itself
```

**And which PostgreSQL store**, since 2026-09-14. The backend flag was all this could set, so
moving a node onto a *named* store was still the hand-edit the command exists to remove:

```bash
# its own schema on the shared server - a store of its own without a server of its own
dbabrain db --config config.json use-store postgresql --schema dba_brain --dry-run
dbabrain db --config config.json use-store postgresql --schema dba_brain

# or a different server entirely
dbabrain db --config config.json use-store postgresql \
    --host 192.0.2.115 --port 5433 --database dbabrain --schema dbabrain \
    --username postgres --password-ref POSTGRE_192_0_2_115_5433_POSTGRES
```

Only what is named moves; everything else in the block is left as the declaration has it, and
`--password-ref` names a secret — a password is never written here.

**`connection_string` is rebuilt when the target moves, and that is the point.** It is
authoritative when non-empty: the reader returns it verbatim and never looks at the fields beside
it. So setting `--schema` on a declaration that carries one would otherwise change the
human-readable breakdown and *nothing about where the node writes* — `store-info` would report the
new schema while the node went on writing to the old one. Two nodes silently sharing a store while
both believe they are separate is the worst thing this file can produce, which is why the rebuild
is not optional and why the command prints the resolved connection afterwards.

A declaration that leaves `connection_string` blank keeps it blank: the sibling fields are
authoritative there, and growing one as a side effect of a schema change would move the file from
one shape to the other behind the operator's back.

Three properties worth knowing:

- **The other section is kept.** Switching to sqlite does not discard the postgresql block — the
  usual reason to switch is to prove a node on its own file *before* pointing it back, and a
  switch that erased the way back would make the return a retyping exercise.
- **A section that cannot be read is refused**, naming the missing field, rather than resolving at
  connect time inside whichever app command touches the store first. Completeness is decided by
  calling the same `parse` the reader uses, not by a second list of required fields.
- **It prints the resolved connection afterwards**, because the mistake this command exists to
  prevent is *believing* a node is on its own file.


## What a drift report says

`content differs: sql_targets[29|1] changed (time_window, note)` — the record by its catalogued key,
then the fields that differ, up to four and then `and N more`. Nested values are named at their top
level: a `time_window` whose `weekdays` changed reads as `(time_window)`.

The field names are there because this one line is the whole of what an operator decides
`--on-config-drift keep` against `adopt` from, and those are opposite actions. Measured on
2026-09-22 the record above differed by `time_window` and `note`, both master-side additions the
store had not been synced with, which makes `keep` obviously right. Had it differed by `active`,
`keep` would have been obviously wrong. Naming the field is the difference between a decision and a
guess, and until 0.21.0 the message stopped at `changed`.
