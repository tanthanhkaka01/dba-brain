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

The password is never written into `store_config.json`. Put it in `secrets/secret_text.json` as a
flat `{"REF": "the password"}` entry, encrypt it, and delete the plaintext:

```bash
dbabrain encrypt-secret --key-base64 <passphrase, base64>
python -m dbabrain.common.cli check-secret '{"ref": "DBABRAIN_STORE_PASSWORD"}'
```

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
| `duplicate key value violates unique constraint "reports_new_pkey"` | The store's own table-rebuild migrations copy rows **with their ids**, which does not advance a `GENERATED BY DEFAULT` identity sequence (SQLite's `AUTOINCREMENT` counter does move). | `backend.resync_identity_sequences()` sweeps the schema at the end of `initialize()`. |
| `relation "telegram_command_messages_new" already exists` — permanent crash loop | The rebuild migrations do `CREATE <t>_new` → copy → drop → rename in **two transactions**. Die in between and the leftover wedges every later startup. | `DROP TABLE IF EXISTS <t>_new` before creating, making the rebuild resumable. |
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

**`metric_results.status` is held to the six metric statuses (MetricStore version 5, 2.1.0, 1.530).** A new table has `status NOT NULL` with the CHECK `ck_metric_results_status` (`dbabrain.lib.metric_status.check_sql()`) in its `CREATE TABLE`, SQLite or PostgreSQL. An existing PostgreSQL table - 27 million rows, 19 GB on the estate - gets it from `hold_results_to_the_stored_statuses` without a scan or a long lock: the statuses it holds are read through `ix_metric_results_status` one value at a time (a loose index scan), each one outside the six is rewritten through the same index (`WARN` and `UNKNOWN` to `WARNING`, NULL to `NO_DATA`, any other word to `ERROR`), and the CHECK is added `NOT VALID` - in a savepoint, waiting at most five seconds for the table's lock, so a long report read never queues the inserts behind the `ALTER`. The rewrite comes first because a `NOT VALID` CHECK is still checked on every `UPDATE`, and the daily report marks old rows. When the lock is not had the schema version stays at 4 and the next process tries again. `VALIDATE CONSTRAINT` (a full read, which blocks no writes) is left for a quiet hour: `db validate-constraints --apply` (1.534). An existing SQLite table keeps its shape: SQLite cannot add a constraint to a table. The archive is not held (`docs/04_metrics_engine.md`).

**Before the schema script, `prepare_run_claims` makes an existing store fit to carry the two claim indexes.** `CREATE TABLE IF NOT EXISTS` will not add a column to a table that already exists, and a unique index cannot be built over data that already violates it: every node killed mid-run left a key holding two `running` rows. So the columns are added, the duplicates are **closed rather than deleted** — the newest row of each key keeps running and the older ones become `timeout`, which is what they always were in fact — and the count is returned so the upgrade can say what it did. On a fresh store it finds no tables and does nothing.

On SQLite the store enables WAL mode, `synchronous=NORMAL`, foreign keys and a busy timeout on each connection; on PostgreSQL those pragmas are skipped and `search_path` is set to the configured schema instead. Schema migrations add missing columns and rebuild selected Telegram/report tables when older shapes are found — these are additive and idempotent, and they work on both backends because `PRAGMA table_info` is translated rather than skipped.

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
archive pass run again; the estate's archives held 544 and 9232) is kept once and the key goes on.

**2.0.0: no store is left keyless** (the operator, 2026-12-03: *every table has a primary key, SQLite and
PostgreSQL*). A SQLite store keys its archives itself when it is initialized - one node's file, rebuilt in
seconds; a PostgreSQL store is keyed by `db migrate-types` (in place, after the types; `--into` makes every
table keyed from the start). `archive-keys` stays for a store that answered `blocked`. On PostgreSQL the key is added where the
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
- `ix_metric_results_target_metric_collected`, `ix_metric_results_collected_at`, `ix_metric_results_status`, `ix_metric_results_daily_report_created`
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

- one `config_items` row per record in a declared collection (`metric_code`, `group_id`,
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
  missing. On PostgreSQL the list CHECKs on `restore_runs.action`, `backup_file_checks.checked_by` /
  `location` and `backup_files.offload_state` are named ones (`ck_<table>_<column>`), dropped and
  added again with today's lists, and so is every added rule - the size rule `NOT VALID`. SQLite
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

**Decimal digits, compared as integers by the reader** - not `NUMERIC`: SQL Server's LSN is `numeric(25,0)`,
wider than a 64-bit integer, and the store's `NUMERIC` is SQLite's `REAL` and a float when PostgreSQL's is read
back (`db.backend`), which drops an LSN's last digits. A PostgreSQL `X/Y` LSN is stored as its 64-bit position.
NULL is *not known* - every row catalogued before schema 17, and a file its engine gave none for (a controlfile
piece, an archivelog set of two redo threads, a `.backup` / `.history` file); the restore page reads such a
file's chain by the catalog's order, as before. Written when the file is catalogued - from the backup script's
receipt (`chain=`, PostgreSQL's `wal_ranges=`; a WAL segment's from its name and size) or, right after the run,
from the source through `run-sql` - and by `catalog-chain-coordinates` for older rows
([`08_backup_restore_app.md`](./08_backup_restore_app.md#chain-coordinates-catalog-chain-coordinates-1570)).
`fill_chain_coordinates` writes a column only where it is NULL: a coordinate is never rewritten. Not in a row's
hash (`CHAIN_FIELDS`): an older row filled later still verifies. Additive: a store of schema 16 gains the six
columns on its next initialize (`RUN_COLUMNS`).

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

## The store read back for a person (`db.cli`)

Three `db.cli` commands answer from the store for a person or a report, and the modules behind
them live here with the store they read (0.25.0). They were `common`'s until the operator put `db`
under rules R03 - *`db` does not import `common` either*; they import only `lib`, and nothing but
`db.cli` uses them.

| Module | Responsibility | Key public API |
| --- | --- | --- |
| `index_check.py` | (2.1, G-08, G-10) The indexes the store's code declares - read from the `CREATE INDEX` statements of this package - against the live ones; `db.cli check` prints and exits 1 on a missing or INVALID index, `db.cli build-index` builds one with its declared statement | `declared_indexes`, `live_indexes`, `compare`, `declared_statement`, `concurrently`, `index_state` |
| `store_sessions.py` | (2.1, G-11) The name each store connection gives itself (`<application_name>:<app>:<pid>`), the store's sessions beside the running jobs, and stopping one of dbabrain's own | `session_name`, `store_sessions`, `running_jobs`, `stop_session` |
| `read_only_query.py` | (0.38.0, 1.312 - moved down from `telegram.ai_tools`) The store read for a model: `store_schema` (its tables and columns, a blocked table neither listed nor readable) and `store_query` (one SELECT through `lib.read_only_sql`, in a read-only transaction with a statement timeout, always rolled back, capped at `max_rows` and saying when it was cut; a column the table does not have is answered with the columns of each table the statement reads - 2.1, G-23). Used by the Telegram assistant, the MCP server and, since 2.88.12, the command line: `db.cli store-schema '{"table": ...}'` and `db.cli store-query '{"sql": "SELECT ...", "max_rows": N}'` (JSON, `@file` or `-`), with the MCP server's limits from `data/mcp_tools.json` - a CLI agent had no way to the store's rows but the ready-made reports (Claude bench round 2) | `store_schema`, `store_query` |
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
`DbaBrainStore.archive_old_job_runs(retention_days=15)` once every 300 s, right after it has
scheduled due app commands, and **moves** aged rows into `job_runs_history` (`archived_at`
stamped on the way in). Nothing is deleted.

Two properties make it safe to run from the scheduler loop:

* **Bounded work per pass** — one 20 000-row transaction, capped by `max_batches`. The first
  sweep on this store had ~2.5 months to clear; uncapped, that single move would have stalled
  app-command scheduling for as long as it took. Capped, the backlog drains over successive
  passes and steady state (~13k rows/day age out) finishes inside the first batch every time.
* **Every failure is swallowed.** A daemon that cannot archive is a table that grows; a daemon
  that dies is every app command on the node not running.

Tuning lives in `dbabrain/jobs/daemon.py` (`JOB_RUNS_RETENTION_DAYS`,
`JOB_RUNS_SWEEP_INTERVAL_SECONDS`, `JOB_RUNS_SWEEP_BATCH_SIZE`, `JOB_RUNS_SWEEP_MAX_BATCHES`).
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
