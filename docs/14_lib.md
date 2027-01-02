# 14. Lib (pure helpers)

`dbabrain/lib/` is the only layer every other component may import **in-process**. It holds values, vocabularies and rules about values — never operations.

It is the counterpart to [`13_common.md`](./13_common.md). The two split the shared surface between
them on one question, and the question is not "who calls it":

> Does this thing **do** something — reach a host, run SQL, move a file — or does it **decide**
> something from arguments it was handed?

An operation goes through the `common` CLI as a subprocess. A value, or a rule about values, is
imported.

---

## Why the layer exists

The rule "an app does not import `common`, it calls the `common` CLI" is right for operations,
because an operation can be a process. It cannot apply here, and the reasons are mechanical rather
than aesthetic:

* **A class does not come back from a subprocess.** `metrics` builds `MetricResult` objects;
  `NotifyConfig` and `ParsedTimeWindow` are parsed once per config load and passed around for the
  life of the run. JSON round-tripping them would mean rebuilding them at every boundary.
* **Some of it runs per row.** `policy_engine` classifies every metric row — roughly 29,000 for a
  single database's index inventory — and `time_window` is consulted on every daemon tick. A
  process per call is not a slower design, it is a broken one.

So the split is by what a thing *is*, not by who needs it.

---

## The two rules, and they are a mirror

> **`common` may not be imported — it is only ever run as a CLI.**
> **`lib` may not run a CLI — it is only ever imported.**

The two shared layers are opposites on purpose. `common` **does** things, so it is reachable only
across a process boundary, where the request is a JSON object and the answer is the envelope. `lib`
**decides** things from its arguments, so it is reachable only in-process.

Crossing either direction fails differently: importing `common` routes around the CLI contract,
while spawning a CLI from `lib` puts an operation inside the layer that everything imports.

Rule A and Rule B are R06 and R07 in [`rules.md`](./rules.md), the one numbered list of the
project's rules, with their guards and the exceptions left.

### Rule A — a `lib` module imports nothing from `dbabrain`

Not `common`, not `db`, not an app, not `config.json`. Everything it needs arrives as an argument.

Guarded by **`tests/lib/test_lib_is_pure.py`**, which walks the AST of every module under `dbabrain/lib/`
including `restore/`. The guard is three tests, not one: the import check, plus two that keep the
allowance list honest — every allowance must still name a real module, and every allowance must
still be used. An allowance that has been fixed fails the suite rather than lingering.

### No allowances left (0.24.0)

```python
ALLOWED_DBABRAIN_IMPORTS = {}
```

There were two - `notify.py` and `telegram_route.py`, each reading `dbabrain.config`. The
configuration parser moved into this layer (`lib/config.py`; the `dbabrain.config` alias it left
behind was deleted in 0.25.0), so both read a sibling and the rule is absolute (R06). So are the data-folder reader
(`lib/data_sources/`) and the version (`lib/version.py`), which moved in with it: `common` reads
them from here, because `common` may import nothing but `lib` (R04).

### Rule B — a `lib` module does not launch a CLI

Guarded by the same file, on the AST rather than a text search: roughly a third of the package
mentions `subprocess` in a docstring explaining why it is **not** one, and a grep counts those.

None does, since 0.24.0 (R07, absolute):

```python
KNOWN_CLI_LAUNCHERS = {}
```

There were two, and the open question behind them - which layer owns the launch every app needs to
reach `common` - is answered by [`15_transport.md`](./15_transport.md): **`lib` builds the command
and reads the answer, `transport` starts it.** `common_cli.py` keeps the building (`CommandSpec`,
`build_command`) and the reading (`read_answer`, `decode`); `telegram_route.py` stopped needing a
process at all - routing is a function of the configuration, read in-process.

---

## Where a new thing goes

Three mechanisms, and the choice is not a matter of taste:

| The thing | Goes to |
| --- | --- |
| a **value or a rule** — pure, takes its inputs as arguments | `dbabrain/lib/` |
| a **read of `data/`** | `dbabrain/lib/data_sources/` — the one reader |
| an **operation** — touches a database, host, file, or the network | a `common` CLI command |

A module that does two of these is doing two jobs and gets split. That split is not hypothetical:
`backup_policy`, `capacity_forecast`, `report_archive` and `inventory_render` each arrived as one
module doing both, and in every case the pure half was the only half the apps ever imported. The
read went to `data_sources`, the judging stayed here **with the document as a required argument** —
no default that silently reaches for this repo's data folder.

---

## The modules

### Vocabulary — a name spelled once

The smallest and most-copied category. Each one exists because the same string was being spelled
differently in two places.

| Module | What it names |
| --- | --- |
| `backup_kinds.py` | the three kinds of backup |
| `backup_level.py` | what `full`/`diff`/`log` is called on each engine |
| `backup_run.py` | the tag a backup run is started and stopped by (`DBABRAIN_RUN_TAG`, `<backup_id>_<job_runs id>`) - the backup app hands it to the script, `common.cli backup-stop` finds the run's pid file and sessions by it (0.34.0) |
| `cmd_access.py` | the `cmd_access` vocabulary — how to reach a *host* |
| `sql_access.py` | the `sql_access` vocabulary — how to reach a *database*. `secret_refs(block)` answers which secret-store entries it names (`secret_ref`, the shared secret a bridge token is signed with; `connect_ref`, a whole connect string), because nothing else in the tree knew these fields named secrets at all — `check-credentials` skipped a legacy target and `check-secret` read five config files, none of them this one, so a configured bridge secret was invisible to both while every collection for that target failed on it |
| `target_profile.py` | what a target **is** — engine, engine version, OS version, runtime — and which tool that implies |
| `connection_spec.py` | one database connection stated **in full**, so nothing has to be looked up |
| `task_output.py` | what a scheduled SQL task does with its result set: the format words, `parse_output` for the `output` block, and `merge_result_sets` |
| `task_input.py` | the reserved `{target_*}` placeholders a task's `input.args` may use without declaring them — the runner fills them from the `sql_targets` entry it is running for. Here because both sides need it and neither may import the other: `common.sql_task_admin` validates the args at registration, `sql_tasks.python_source` substitutes them at run time. |
| `instance_bundle.py` | what an instance-metadata bundle is — its manifest, its `server/` folder, the two phases, the order of the artifacts, and the folder a run writes or reads |
| `ssh_errors.py` | what can go wrong reaching a host over SSH, as four names |
| `docker_db_registry.py` | the lab-database connection registry (`data/docker_db_connections.json`: build an entry, upsert, relocate, the engine it records) and the password around a build (resolve from the environment or the store; check, then store after the build). `sre/docker_db/` until 0.24.0 - here because `control worker-create-db-docker` builds the same thing, and an app imports neither another app nor `common` |
| `docker_db_spec.py` | what a lab database Docker instance **is** - `DockerDbSpec` and its validation, `ENGINE_META` (image, port, login, health ceiling per engine), the lab subnet rule, and the default folders. Here since 0.23.0 because both sides of the `common.cli` boundary need it: `sre` for its argparse choices and the connection record, `common.docker_db` to build the instance |
| `target_flags.py` | per-target on/off flags - the `active` -> `metrics` -> `reports` cascade - and `is_record_active` - one rule for a Telegram chat or person switched on by `active` or the older `status: "active"`, absent meaning on |
| `report_policy.py` | an instance's `report_policy.disabled_metric_codes`, the one switch for a machine's metric alerts, read one way: `report_policy_codes` answers `(every_metric, codes)` - `["*"]` every metric, one added later included - and refuses `*` beside codes by name; `problems` is the reference's `object_checked_by` for the same field. Read by the reports only; the SLA does not read it. `retire_alerts` / `without_alerts_lines` are `upgrade-config`'s `retired-alerts` step: the instance field `alerts` taken out where it says what `reports` says, a conflict where it does not |
| `remote_host.py` | `RemoteHost` - a Linux host reached through `common.cli`: `run` / `run_script` (`run-cmd`), `put` / `get` (`push-file` / `pull-file`), `exists` / `stat` / `listdir_attr`, and `put_files` / `get_files`, which move many files as one tar. What `control` and `backup_restore` hold instead of an SSH client (rules R03). It builds each request and reads each answer; the one thing that starts a process is the `call` the app passes in - `dbabrain.transport.common_cli.run_allowing_failure` - so it starts nothing itself (R07). `put_bytes` writes a few kilobytes from memory, base64 on a here-document, so a certificate's private key touches no local disk |
| `package_rename.py` | what a node's configuration says about the code under its name before 0.29.0, and what it says after (`renamed`): a module path, a path into the package and the `tools/` alias (each with either slash - the daemon reads `tools\...` as the same alias; a path counts as into the package by what comes before the name - a relative step, the tool root, a checkout, `site-packages` - so `/opt/<old>/reports/...` on a host keeps its name and `../<old>/sre` does not), the name of an environment variable this version reads - and nothing else, so the store's schema and tables, a host folder, an id or a secret ref that share the letters keep them. The one module that writes the earlier name, because finding it is its job; `upgrade-config`'s `package-rename` step runs it |
| `earlier_defaults.py` | the defaults the code once supplied, written into the records that had been running on them - so a default made the tool's own name, or a field made required, changes nothing a node does. Each function changes a document in place and returns what it wrote; `upgrade-config` reads and writes the files. Step `earlier-defaults`: `state_backup_certificate` (the earlier certificate name into every SQL Server backup job and restore that names none, `BACKUP_CERT_NAME`), `state_staging_marker` (the earlier marker name into every restore entry that stages on its target and names none) and `state_lab_folders` (the two lab folders into `sre.docker_db`). `state_app_commands` writes the value the daemon gave each field an app command left out; `state_reports_async` moves `APP-REPORTS-CREATE` from the `sync` / 1 every node was shipped to `async` / 3, and no other shape; `state_job_runs_archive` (step `job-runs-archive`) writes `job_runs_archive_after_seconds: 1296000`, 15 days, into a `store_config.json` that states none; `state_batch_workers` (step `batch-workers`) writes the `metric-batch` processes a collect pass keeps - `collection.batch_workers` as the node's own `max_parallel_servers` (1 where it states none), and `batch_worker_max_batches` and `batch_worker_leave_seconds` **as the shipped catalog handed to it states them**: it holds no number of the two; `state_table_file_limit` (step `table-file-limit`) writes `max_unpacked_mb` into each bot command that loads a file into a table, as the shipped one states it; `state_warning_rules` (step `notify-warning`) copies each `notify` object's `alert_on_error` into the `alert_on_warning` it lacks, one with neither a named conflict. Step `console-levels`: `state_console_levels`, each level `webhost_config.json` leaves out, at what the console ran on. Step `store-admin-only`: `state_store_admin_only`, `store_admin_only` true on the bot commands of `FREE_SQL_ACTIONS`. Steps `service-leave` (`state_service_leave`) and `pending-level-limit` (`state_pending_level_limit`): how long a service may leave, and how long a level given to a username waits. A node's own value is always kept. The one other module that writes an earlier name, because stating it is its job |
| `lab_folders.py` | where a node keeps its lab databases, as its configuration states it: `read` takes a parsed `sre_config.json` and `load` a data directory, and both answer `LabFolders(containers_dir, backup_mount)` from `sre.docker_db`, empty where nothing is stated. For the apps - `sre.cli` and `control` resolve a flag, else this, and put the folder in the request, because the command that builds or moves a lab reads no configuration (rules R09) and `docker_db_spec` holds no folder to fall back to |
| `hidden_input.py` | what a person types and nobody sees: `hidden` (`getpass`; `twice` for a password being made), `stdin_is_a_console` (never the null device), `first_passphrase_again` - the passphrase asked for once more before the first secret of a node is sealed with it, on a terminal only - and `said_without`, an error's text with no secret in it: a short value is not cut out of a word, the reason is left out. Here because the apps ask too, and may not import `common` (rules R03) |
| `moved_commands.py` | `MOVED_COMMANDS` - which command moved from which CLI to which (`common.cli self-status` -> `db.cli`), the table `upgrade-config`'s `moved-commands` step rewrites an old command line by. Here because it is a value, and `common` may name no CLI module in its own code (rules R05) |
| `webhost_endpoints.py` | where this node's own pages are — parses `--port`/`--mount` out of the webhost serve `command_text`, builds the console and reports base URLs, and names the pages that exist under stable names. A per-server page stays a `{server_id}` template: a real server id in shipped code is what `check-identifiers` refuses |
| `report_links.py` | `page_relative` / `href_for_page` — turning an absolute report URL into a relative href when it is one of our own pages. The report text stays absolute for Telegram; the rendered page gets the relative form, which resolves against whatever host served it rather than the one that rendered it |
| `report_pages.py` | (2.11) the pages dbabrain publishes, in one list: code, kind (`landing`, `report`), label, file, icon, what each answers, what makes it. The menu, the landing page's cards, the console's links and `webhost-endpoints` read it; a page that is not in it gets no head (`page`) |
| `report_blocks.py` | (2.11) what each page is made of: its first-level blocks, each with its number (a float: the page is drawn by it, and one put between two moves no other), kind, title and when it is shown. `arrange(page, html)` puts the blocks a builder hands over in that order and refuses a page that holds another, lacks one, or has anything between two. What stands here is what a version ships: a number and a name set on the node are handed to it from the store (`own`), and `settable` says what may be set |
| `report_settings.py` | (2.11) how far back a block looks, and its other settings: the shipped value and over it the operator's, by metric or kind of alert; what may be set; how the block's head says it. |
| `refusals.py` | (2.11) who was refused, by the engine or the host: rows of overlapping reads made one count by the hour, and the addresses that several servers refused. |
| `restart_block.py` | (2.11) the restarts of the last day as a block of the fleet page and of the picked server's page, in their own content - it was a parameter of the shared head |
| `page_banner.py` | the one head and foot of every published page, **the same for all of them** - called through `db/report_head.py`, never by a page itself (2.11). Since 2.1 the parts of the kit's app frame, each between `<!--dbo:NAME-->` markers: the side menu (product mark and name, relative links to the sibling pages that **exist** - *Overview* `index.html` by itself, then the reports under their heading - each with its kit icon, the page shown `aria-current`, `dbabrain <version>` and `kit <version>` at its foot), the top bar (drawer and fold buttons, scope and title, `snapshot <time>`, the print, picture and theme buttons), the lockdown banner and the footer. Pure: the stamp is passed in already rendered, so a page rebuilt for a past day says that day. `siblings_present(exists)` takes a predicate rather than a directory, because touching the filesystem is an operation. `snapshot_stamp(markup)` reads that stamp back out, so a page copied off a node can be named after the moment it states rather than the moment it was copied. `page_state(markup)` reads what a page says of itself - level, sentence, moment - for its card on the landing page. *Index usage* is a sibling like the others: `index-usage.html`, the list of the index reports |
| `engine_sections.py` | which section of a report page a target belongs to - SQL Server, Oracle, PostgreSQL, MySQL, Host only, Other - read from its `db_type` (`section_of`, every spelling the estate's files have used; no `db_type`, or `os_only`, is Host only), with the label and the order (`section_label`, `section_rank`, `present_sections`). The SLA page, the server-metrics picker and the index-report picker all group by it, so one target cannot be SQL Server on one page and Other on the next |
| `page_frame.py` | dbabrain.dev's kit **app frame** around a page (2.1, the family header hidden on a node). `wrap(page)` moves the parts `page_banner.render` wrote out of the page and wraps the body in `<!-- kit:header -->` + `.k-app` (side menu, `.k-app__main`: top bar, `main.k-app__body` holding the alert then the page), with `THEME_SYNC` (Tabler's `data-bs-theme` kept equal to the kit's `data-theme`); `finish(page)` inlines `kit.js` at the head's end and the kit icons the page uses as `<symbol>`s. The page scrolls with the window (not `k-app-fill`). On a node `<!-- kit:header -->` stays a comment; dbabrain.dev's build fills it with the family header. Idempotent; a page without a banner is untouched. Called by `page_kit.inline` |
| `page_source.py` | what a page is made of, without the comments of its source: `read(path)` a template or a script of the package, `page(text)`, `style(text)`, `script(text)`. Cleaned once a process and before any data is put in, so a statement that reads `/* ... */` stays; a script is read token by token (strings, template literals, regular expressions), and one that cannot be followed is refused (`SourceUnreadable`). A licence's `/*! ... */` and the marks a program reads stay |
| `page_kit.py` | the UI kit every published report page is drawn with: **Tabler 1.6.1** (MIT), vendored in `vendor/tabler/` with its license and shipped as package data, because the worker that serves the pages has no internet. `inline(page)` puts, as the page's first `<style>`, only the library's rules whose classes are words in the page (markup or script), the library's copyright comment first. `ALIASES` maps Tabler classes to the pages' own names (`.b-crit` is `.bg-red-lt`, `.tbl-scroll` a card), copying Tabler's rules onto them word for word; `SHADOWED` lists the page words Tabler uses for something else (`alert` on a stat card), which never get its rules. Around Tabler, **dbabrain.dev's site kit** (2.0.0, `vendor/site_kit/`, copied from that repository's `kit/`, never edited here): `stylesheet` gives `kit.css`, Tabler, `bs/kit-bs.css` in the kit's order, each filtered the same way, the kit's fonts inlined as `data:` URLs (their latin subset; `site_kit_version`). Since 2.1 the copy also carries `kit.js` and the frame's Phosphor icons (`icons/`, MIT), and `inline` frames the page (`page_frame`) - the stylesheet filtered to the framed page plus the classes kit.js sets at run time, before kit.js itself is in it. `tests/lib/test_the_vendored_site_kit_is_dbabrain_devs_own.py` holds every vendored file equal to dbabrain.dev's. Reads its files, once, the way `config` reads its own |
| `corner_box.py` | (2.1) the assistant's corner box on a report page, as the web host serves it to a reader at its level: the kit's `k-assist` box marked on `<html>`, its rules and icons read from the vendored kit, its settings and the assistant's name (`with_corner_box`, `box_style`, `box_symbols`, `box_texts`), and what the box's two routes take on dbabrain.dev's terms (`question_of`, `feedback_of`, `same_origin`). Never written into a page on disk. [`12_webhost_app.md`](./12_webhost_app.md) |
| `page_style.py` | the stylesheet the published report pages share, on top of `page_kit` - `TOKENS` (ok / warn / crit / idle, ink, line, brand, each one of Tabler's variables since 2026-10-30) and `PARTS` (the layout Tabler has no class for: masthead, KPI strip, section head, picker grid, dots, legend) - and `kpi_class`, a counter coloured only when it is not zero. `.wrap` is the fluid container - the whole window, not a centred fixed column. The SLA and index pages use it; the inventory and server-metrics templates carry the same tokens and the same rule in their own files |
| `pseudonym.py` | stable fake names for a real estate's identifiers — what each real term *becomes*, given that the caller decides which strings are terms. Hashed rather than counted, so two runs agree; shaped, so a `server_id` keeps its construction and an index keeps its `PK_`; and every fake address is RFC 5737, which is exactly what `identifier_scan.ALWAYS_ALLOWED` permits. `Mapping.apply` makes **one pass** over the text - a name is matched as a token and looked up, an address as a substring, a shorthand under its own boundary - because an estate's index report names 52,000 objects and a `re.sub` per term does not finish. `add(loose=True)` rewrites a term inside a longer name too, for what an operator names by hand; `add_pair` records a replacement the caller worked out, so a shorthand lands on the same fake machine the full address did. `inventory` renders by **shape** - address, `server_id`, or host name - because `collect_identifiers` reports a whole inventory under one kind, and falling through to `generic` made every address on a page read `redacted4187`; `procedure` keeps a `usp_`/`sp_` prefix the way `index` keeps `PK_`. **No two databases share one fake**: a database whose first pick another holds takes the next salted pick, then a numbered one past the word pool; the constructor takes its terms sorted, so a collision resolves the same way on every run. Deliberately not reversible |
| `levels.py` | the four severity levels every event, route and alert speaks in (`normalize_level`). A root module until 0.24.0, when the root package stopped holding anything of its own (R41) |
| `sql_instance.py` | a SQL Server instance address - `host`, `host,port`, `host\instance` - read into a host and a port (`parse`), because a restore entry says `localhost,1453` and the driver that checks it wants the two apart |

### Reading a value that may not be what it claims

| Module | Purpose |
| --- | --- |
| `coerce.py` | `as_bool` / `as_int` / `as_optional_int` / `as_float` / `as_text` / `as_epoch` / `as_utc_datetime`; `json_safe` - a driver's value as JSON holds it, the one rule of every answer that carries rows - and `span_text`, a time span as PostgreSQL prints it |
| `rows.py` | `row_value` / `row_text` — one column out of a store row that may not have it |
| `json_io.py` | reading a `data/*.json` the one way the whole tool reads them - through `config_check`; `raw=True` for a writer and a check. Also the JSON-request reader of every CLI (`read_json_request`: inline, `@file`, `-`), whose parsing alone is `parse_json_request` - a command's standing form reads a request a line and refuses a broken one in the same words |
| `config_check.py` | (2.2, P4) a configuration file read through its strict models: each record the reference places in the file (`used_in`) is judged by its model, deepest first; one of many that breaks it is **left out** and said on stderr (`config: <file>:<record> is left out - it breaks <object>: ...`), the others load, the file is never touched; a block that is not one of many refuses the file (`InvalidConfig`). `_`-keys are the estate's comments, kept and not judged. `refused(path)` answers the same without leaving anything out - `control`'s push gate. Checked once per file version (path, mtime, size) |
| `text_format.py` | one-line text helpers more than one component must agree on — the stored timestamp (`format_utc`) and the `\|`-safe log value. `format_message_time` still lives here as the name producers import, but it is now one call into `timezone.py` rather than a second implementation |
| `timezone.py` | **the one clock dbabrain shows.** Parses `config.json`'s `timezone` (an IANA name or a fixed offset), resolves it, and renders every operator-facing time as `2026-09-07 07:32:56 +07`. Also `display_now()` — what a `time_window`'s `from_hour`/`to_hour` are compared against — `display_today()`, `file_stamp()`, `label_from_file_stamp()` and `format_display_text()` - plus the two inverses a file that leaves the estate needs: `parse_display()` reads a rendered stamp back into the moment it names (refusing one with no offset rather than guessing a zone) and `utc_file_stamp()` writes `20260912T0130Z`, which says which clock it is on. Bound once by `dbabrain.lib.config.parse_config`; see §Timezone below |
| `secret_value.py` | a secret named in a JSON object, resolved: an explicit value, an environment variable, or a ref it was handed (`resolve_secret_value`). `common.remote_exec`'s until 0.24.0 - an app needs the same resolution and may not import `common` (R03) |
| `credential_files.py` | `users.json`'s database and remote credential groups, read (`load_credentials_file`, `load_remote_credentials_file`) - moved out of `common` in 0.24.0 with the data-folder reader, which needs them |
| `sqlserver_objects.py` | the names SQL Server gives its own objects - 3,433 of `master`, `msdb` and `tempdb`, read off new 2022 and 2025 instances (`is_ms_shipped = 1`). Whether an `sp_` is somebody's or the engine's is a question of this list, never of the prefix: `common.showcase_names` asks it before it takes a name for a customer's |
| `sql_task_catalog.py` | the SQL task configuration, read - `sql_commands.json` and `sql_targets.json` into `SqlCommand` / `SqlTarget`, decided once for the runner and the bot. A target's `credential_name` is its own: no instance's `default_credential_name` stands in for it (`sql_target_logins` is what `upgrade-config` wrote it from) |


### Timezone — one clock, bound once

`timezone.py` is the answer to a question that used to have three: the machine's `TZ` (27
`datetime.now()` call sites), a hardcoded `+07` in the reports app, and an env var nobody set. A
published tool cannot take its operator's timezone from whichever image or compose file happens to
be running, and a wall-clock time printed without an offset is a second, unlabelled clock that
nothing can be compared against.

Two halves, split along the `lib`/`common` line:

| | Where | Kind |
| --- | --- | --- |
| The rule | `dbabrain/lib/timezone.py` | pure — parse, resolve, render. Imports nothing from `dbabrain` |
| The operation | `python -m dbabrain.db.cli timezone` | reads this node's config and says what it resolved - `node_id` and `listing` here are its rules. Opens no store unless asked to record, so it answers when the store is down (0.24.0: `common.cli timezone` did this, and went - rules R43) |
| The record | `python -m dbabrain.db.cli timezone --record` | upserts this node's row in `runtime_nodes`. In `db.cli` because `common` may not import `db` |

**Bound once, in `dbabrain.lib.config.parse_config`.** Producers deep in the reports and telegram apps
call `format_display()` without being handed a timezone they have no other reason to know about —
the plumbing alternative always misses one, and the one it misses prints a second clock. No app
parses the field. `DBABRAIN_TIMEZONE` overrides it per node, exactly like `DBABRAIN_NODE_ROLE`.

**Storage is not affected and must never be.** `format_utc` stays `%Y-%m-%dT%H:%M:%SZ` on both
backends. Every range query in the tool compares that text lexically, so a timestamp written in
`+07` would sort between two UTC rows and land in the wrong window seven hours wide. The invariant
is held by `tests/db/test_runtime_nodes_timezone.py`.

`tzdata` is a core dependency because an IANA name needs a zone database and Windows ships none —
without it the same `config.json` would work in the image and raise on the master. Fixed offsets
need no zone database, and no daylight saving follows them.

### Judging — the rules, as pure functions

This is where the decisions live. Each takes the document or the rows as an argument and returns a
verdict; none of them reads a file.

| Module | Question it answers |
| --- | --- |
| `policy_engine.py` | how does one metric row classify — the per-row hot path |
| `json_io.py` | reading and writing this project's JSON one way - `atomic_write_text` is the writer for every state file (since 0.26.0 also the docker-db registry, the store declaration, the daemon state file, scaffolded files and the deploy's merged files: each was truncated first, and a failure mid-write lost it). A file it replaces keeps its mode and owner; a **new** one gets the mode a plain write would give it, by the umask, unless the caller says `private=True` (0600) - which only the secret files do; on a sealed node (2.0.0) every write is also sealed into the tree in the same call, and a link is written through to its target, so the configuration `init` creates stays readable by a daemon that runs as another user — including `read_json_request`, the `<json>` / `@file` / `-` contract every "one JSON object in" command takes, and `read_json_request_answered`, the answer to one it cannot read (a missing `@file`: stderr, exit 2; not a JSON object: the envelope, exit 1). Both are here rather than in `common/cli.py`, where they began, because an app CLI - and since 0.25.0 `db.cli` - may not import `common` and needed the same forms |
| `backup_policy.py` | is each database actually protected, per database and per backup type — and `policy_is_configured`, because "no rule requires this" and "there is no policy" must not produce the same verdict. Each database's `findings` (what, state, the page's words, the SLA's) are what every reader prints; `JUDGEMENT_FIELDS` are the policy's six required ones, and `finish_text` puts a finish on the page's clock |
| `backup_evidence_upgrade.py` | `upgrade-config`'s `backup-evidence` step: the policy's judgement fields at the shipped values (`state_policy`), the shipped `store_reads`, `grader`, `collector_env` and `sql_settings` of the two backup metrics and the live I/O sample, and `BACKUP_LAST_RESULT`'s interval where it is the earlier shipped one (`state_metrics`) |
| `catalog_backups.py` | what a grader reads of the backup catalog handed to it and the pairs it writes: which backups count (`backups_of`), where a copy stands (`copy_state`, `owed`, `copy_pairs`), the runs a row was made from (`source_pairs`) and why a hand-over says nothing (`unread`) - read by both backup graders and `backup_policy` |
| `backupfiles_retention.py` | which backups the retention window no longer covers. `retention_seconds` is the window exactly as `cleanup_retention` states it (whole days made anything under a day 14 days); `retention_days` is still read when no seconds are given. The cutoff is on the clock that stamped the files wherever the listing gives `age_seconds` (0.26.0): `finished_at` carries no zone, and the node's own wall clock was eight hours off a UTC host |
| `capacity_forecast.py` | when does this run out |
| `repository_capacity.py` | how full each backup repository is and whether it will still fit (2.1): `repositories` groups the backup entries by `offload_server_id` and folder, `lines` makes one line per host and mount from the host's `OS_DISK_USAGE` rows and the catalog's `repository_flows`, `forecast` settles each entry's file type at its rate times its `offload_retention` (kept for good: grows without end; younger than the window: named, never guessed), `stated_settings` holds `reports_config.json` `repository_capacity` to its rules. Pure - the reports app reads, this decides |
| `state_transition.py` | does a recurring check have anything *new* to say |
| `event_policy.py` | which events matter |
| `data_sources/request_fill.py` | what an app does **before** it calls `common.cli` (0.24.0): `fill_request(command, request)` turns a `server_id` into the fields the command needs stated - `connection` (the SQL login, password resolved), `access` (the host's `cmd_access` with its login), `policy` (the maintenance policy, defaults then the server's own; or the instance policy), `rules` (the node's ladder entry) and a replay's `secrets`. `FILLS` says which command needs which; what the caller already stated is kept. `common.cli` reads no configuration (rules R09), so this is the other half of it - imported by apps only, never by `common` |
| `confirmation_ladder.py` | one reading of an `emergency_operations.json` ladder - `operation_rules(document, operation)`, strictest for anything unpriced, and `rules_from_request` for the `rules` a request states. Both sides read a ladder since 0.24.0 - the app its node's file, `common.confirm` the shipped one when a request states none - and this is why they read it the same way |
| `metric_target.py` | `MetricTarget` - one target metric collection runs against, resolved from config. Here since 0.24.0 with its loader, `data_sources/collection_targets.py` (`dbabrain.metrics.targets` is that module under its old name): `common.cli check-credentials` asks it, and `common` may import only `lib` |
| `inventory_file.py` | the database inventory file an explicit `--inventory` names - JSON, or YAML read without PyYAML. From `common.sql_execution` (0.24.0), which the metrics target loader could not import |
| `metric_score.py` | how a set of metric rows scores for one status — the fleet ordering rule |
| `health_areas.py` | which metric answers which health area of the server page: `reports_config.json` `health_areas`, held to its fields (2.5) |
| `server_tables.py` | the lists the server page shows whole: `reports_config.json` `server_tables`, held to its fields (2.9) |
| `page_rules.py` | how a report page reads and judges what is stored: `reports_config.json` `page_rules` - the windows, thresholds, read-back spans and row counts - held to its settings, with the readers every page shares (2.5) |
| `health_model.py` | what is true about a target *now*, shared by every page that claims to say so |
| `severity_map.py` | a target's `severity_map`, read in one place: the level a metric row's **alert** is told at - never its grade, which the collector stores. `resolve` (target, then metric, then item, key by key), `alert_level`, `told_rows` (a row a map moves as a copy at its alert level, its message ending `Policy: severity remapped X->Y by metric_overrides.`), read by the alert reports, `metrics.cli alert-summary`, the restart block and the pages' *silenced* mark (`health_model.silenced_to`). Its readers take the map from a target's `metrics_config`, a stated field of both loaders' targets (`ConfiguredTarget` for the reports, `MetricTarget` for the collector): a target without it is an error, never a server with no map |
| `metric_status.py` | the six statuses a metric result is stored with (2.1.0) - `RESULT_STATUSES` (`OK`, `LOGGING`, `WARNING`, `CRITICAL`, `ERROR`, `NO_DATA`), what a collector may print beside them (`ACCEPTED`: `WARN`, read as `WARNING`; `UNKNOWN`, a script's own failed collection), `normalize` and the store's CHECK (`check_sql`). The metric definitions' failure severities and the severity maps name the same six |
| `notify_route.py` | how an entry's `notify` block narrows a node's route |
| `integrity.py` | what a backup file is and what a restore must prove about it, in one place (0.34.0): the words the backup catalog stores - `FILE_TYPES`, the verdicts, the check results, `AV_SCAN_STATUSES`, and `CHAIN_FIELDS` (the columns a row's hash covers and its signature signs, read by `db.backup_catalog` and `db.data_signing`) - which the store's `CHECK`s are built from (`check_list`), and the restore entry's **`integrity`** object - `copy_max_retry` (**mandatory**, 0-10, default 3), `copy_retry_interval_seconds`, `verify_source_before_copy`, `uncatalogued`, `engine_verify_before_restore`, `algorithm`. `parse_restore_integrity` reads it (None when absent), `require_restore_integrity` refuses an entry without it (R50 - never a silent 3), `state_restore_integrity` is `upgrade-config`'s `stated-integrity` step. `production_target_refusal` says why a restore target is refused: one the inventory calls production, and one it does not list or lists with no `environment`, each with what to do; `allow_production_target: true` on the entry lets any through. Also the one pattern for a digest written as hex - `SHA256_HEX`, `SHA1_HEX` (0.38.0): it was compiled in five modules and in two. The tuning values an entry states (`size_anomaly_factor`, `size_history_min`, `backfill_settle_seconds`, `partial_settle_seconds`, `staging_copy_timeout_seconds`, the restore and listing limits) are read by `tuning_value(record, name, ran_on=, low=, high=, label=)` - refused when malformed, the ran-on value only for an entry whose run is refused anyway; `size_anomaly(size, history, factor=, history_min=)` takes the entry's two; the constants (`SIZE_ANOMALY_FACTOR`, ..., `LISTING_TIMEOUT_SECONDS` by engine) are only what `upgrade-config` writes, and `listed_through_a_shell(db_type)` says which engines state a listing limit (Oracle, PostgreSQL). |
| `pg_recovery.py` | whether a PostgreSQL cluster has left recovery, asked so the answer cannot be misread (2.2): `SQL` answers the object `output_postgresql_recovery` of `shared_config_objects.json` with json_build_object (`in_recovery`, `replay_paused`, `databases`); `read` takes the line of psql's output that matches the declaration (`problems` = `shared_objects.check_record`) and returns it as built, its types untouched; `answered` adds `server_warning` - a WARNING the server printed on connecting (a collation version mismatch after a restore onto another glibc) - beside it; `unread` - what a run with no such object said, for the error |
| `pg_names.py` | where PostgreSQL looks for a bare name of dbabrain's own SQL: `CATALOG` (`pg_catalog`), and `PSQL`, the words that start a `psql` which is told so in its environment (`PGOPTIONS`) |
| `pg_tls.py` | whether a PostgreSQL connection is encrypted, for the store and for a target: libpq's `sslmode` as pg8000's `ssl_context` (`context_for`), and `connect`, which asks the server for TLS once a process and host. Asked at every connection the driver reads the machine's whole list of certificate authorities each time, for a context that checks no certificate |
| `oracle_state.py` | what an Oracle instance and its database are after a restore step (2.2): `SCRIPT` answers `output_oracle_instance_state` (v$instance) and `output_oracle_database_state` (v$database) as JSON built by concatenation (11g has no JSON_OBJECT); `read` returns both, `None` where none matched (the database in NOMOUNT) |
| `container_state.py` | a Docker container's state as Docker answers it (2.2): `FORMAT` for `docker inspect -f` builds `output_container_state` (`status`, `restart_count`); `read` returns it or `None` |
| `chain_coordinates.py` | a backup file's place in its engine's log sequence (an Oracle archivelog set's sequences too, `placed_log`, and `follows` joins a thread's logs by them; `backup_of` - one backup from its pieces - and `thread_ends` / `least_reach` / `merged` - where each redo thread stops and what every thread reaches - the one reading the planner, the calendar, the RPO and the file chains take a chain's reach from; `THREAD_STATES_SQL` / `thread_states` / `redo_records` / `closed_until` - a thread read CLOSED after a run holds back no moment up to then): the eight `chain_*` columns of `backup_files` and what each means on SQL Server (msdb LSNs), PostgreSQL (WAL-Ranges, a segment's name) and Oracle (`V$BACKUP_*` SCNs); `as_int` reads one exactly (an LSN through a float loses digits); `from_receipt` reads a backup script's `chain` / `wal_ranges`; `postgresql_wal` / `postgresql_base`; `source_sql` / `source_rows` - the read-only SELECT the backup app runs through `run-sql` and its answer; the chain rules - `roll_from`, `holds`, `follows`, `parent_of`, `walk`, and `still_at` / `still` (2.3: a SQL Server log ending AT the point is never applied but shows nothing was written there until it was taken - an idle database's chain is whole to it; `RestoreSet.still`) - which `reports.restore_calendar` reads chains by |
| `interval_rates.py` | reading structured fields back out of a collector's message text, and the two arithmetics a stored series takes: `window_delta` differences two samples of a **cumulative counter** into a rate, `window_gauge` summarises several samples of a **gauge** into latest / lowest / highest. Which one a metric takes is a property of the metric — a differenced gauge is a figure that looks like a rate and means nothing, and one reading of a gauge is an instant rather than a profile - which is why the two sit here under names that say which is which |
| `report_windows.py` | what a report page judges over a span of stored rows and not by the newest one, **graded on the `graded_window`** of `page_rules` (as shipped the last hour, printed beside the latest interval and the last 24 hours): disk latency (`PERFORMANCE_IO_LATENCY`) from its file counters differenced, a direction with too few I/Os left out - its figure only, its severity the interval metrics' own; `PAGE_LIFE_EXPECTANCY` as the window's average against the page's thresholds; and the collector-graded single samples (CPU, the disk queue, the wait sample) by `held_severity`, the highest severity the collector stored on at least `held.share` of the window's samples, its thresholds untouched (a sample's grade; a remap lowers its alert, not the page). Which metrics, spans and thresholds is `page_rules`', never this module's. `rejudge` for a page built from series, `rejudged_row` for one built from rows. Never the collector's or an alert's: alerts judge the instant and only the report pages read the store |
| `latency_percentiles.py` | pure arithmetic for latency percentiles across collections: collapses overlapping Query Store intervals to the newest collection, differences cumulative Oracle wait event histograms into power-of-two bucket upper bounds, and computes calls-weighted percentiles of per-statement means for `pg_stat_statements`; shares `weighted_percentiles` with SQL Server's server-side Query Store calculation |
| `record_form.py` | how one config record becomes editable fields, and how those fields become the record again |
| `log_tail.py` | reading a log file from the end, a page at a time, and what one line means |
| `network_policy.py` | can this host's container networks take a monitored database off the map. See below |

#### `network_policy.py` — the failure that looks like nothing

Docker's default address pool is `172.17.0.0/16`–`172.31.0.0/16`, and an estate may route real
databases inside it. When a bridge claims one of those ranges the **host route table** starts
sending that traffic into the bridge, so the database vanishes from that one host while staying
reachable from everywhere else. Every symptom is an ordinary connect timeout.

The usual answer is *pinning*, in three places that all matter:
`dbabrain.lib.docker_db_spec.lab_network_subnet` (every generated lab compose file), the worker's own
compose file (dbabrain's network) and `dbabrain/sre/host_config/docker-daemon.json` (the host's own
allocation). Pinning works — but only where somebody applied it.

So this module does not pin anything. It **detects**, from what a host's networks actually are:

| Finding | Means |
| --- | --- |
| `HIJACK` | a container network holds a monitored address *now* — the outage, in progress |
| `OVERLAP` | it overlaps a routed range with nothing monitored inside yet — the next instance there vanishes on arrival |
| `UNCONFINED` | it is outside every declared container range — Docker chose the range, so this host's pool is unpinned |

`UNCONFINED` is the one that pays for the module: it fires on a host where nothing is broken yet,
which is the only moment the fix is free. What it checks against is
[`data/network_reservations.json`](../data/network_reservations.example.json) — the estate's routed ranges
as data, not literals — and `dbabrain.control.cli worker-status` is what runs it.

### Config objects parsed once

`notify.py`, `time_window.py`, `task_output.py`, `cleanup_retention.py`, `cmd_access.py` and
`sql_access.py` hold the seven shared config blocks — six objects and one field. They are parsed **once** per config load and
passed around as values. A per-app copy of any of them is a bug — the reason they are here rather
than in `common` is exactly the class-does-not-survive-a-subprocess point above.

**The field-level reference is data** - for these blocks, for every config record, and (from 0.22.0) for every `common.cli` request and answer: `data/shared_config_objects.json`, read by
`shared_objects.py` and answered by `python -m dbabrain.common.cli describe-object`. Each field
carries both a `range_text` for a person and a `constraint` a program can evaluate — kind, nullable,
min, max, enum, special values — because a prose range cannot be checked and an unchecked reference
goes stale. `shared_objects.check_data_dir` is that check: it walks every path the file declares and
reports a required field missing, a value out of range, and **a field nothing reads** (a typo in a
schedule is otherwise silent — the parser ignores what it does not recognise and the record runs on
the default while looking configured). `python -m dbabrain.common.cli check-objects` is its CLI face
and `tests/lib/test_shared_config_objects_reference.py` runs it over this estate. It also counts, as
`fallback` violations (notices in 0.26.0), the active records that leave a which-thing fact to a
default - `stated_facts.py`, the owner's no-fallback rule (rules R50, `docs/13_common.md`,
*check-objects*). The same module holds one record where it is used: `require_instance_facts`
(`SQL_FACTS` for a connection, `HOST_FACTS` for reaching the host) raises `FactNotStated` naming the
field, and `restore_gaps` is what the restore loaders refuse an entry on.
[`configuration.md` §5](./configuration.md) is the same material for a reader.

A `used_in` path says where records live: `a.b[]` is each item of a list, `a{}` each value of a map (a policy keyed by level), an empty path the file itself. A field's `kind` is `string`, `integer`, `number` (a quantity with a fraction - `integer` refused 15.0 GB), `boolean`, `object`, `array` or `json` - any JSON value, a cell of a row whose type is the engine's. An `object` or `array` says its inside: `object` / `item_object` name the entry each is, `item_constraint` holds a list's plain items, `map_of` a map whose values are an entry's; a map whose keys are the caller's own is `free_form` with `value_constraint` (its values' type) and `free_form_reason`. An entry whose record is a file's root lists that file's own documentation keys in `document_keys`. A site is read from `data/<file>`, else its `.example.json`, else - for a file that ships as a packaged default rather than an example (`ops_status_request.json`) - the copy its `packaged` names inside the package, the one `init` writes the file from; `shared_objects.site_file` is that lookup, and the test pins `packaged` to `scaffold.PACKAGED_DEFAULTS`. Entries of kind `input` and `output` describe `common.cli` requests and answers - and, where its `mcp_tools` names one, an MCP tool operation's own (`input_mcp_*`, `output_mcp_*` - `lib.mcp_requests`, `lib.mcp_answers`, [16](./16_mcp_app.md)); an input entry's `one_of` lists groups of fields of which a request states exactly one. **An entry may take its fields from another**: `narrows` names the object, `takes` the fields it takes as declared there, `requires` those of them it requires (a delete's `dry_run`, defaulted on the command line, stated over MCP); its own `fields` add one or replace one taken. `shared_objects.narrowed` reads such an entry in wherever the reference is loaded (`load`), so a model, `check_record` and a schema see one list - a field's type and purpose are never copied; a name the object does not declare, an object not described, an entry that both narrows and extends, or a `requires` it does not take is no reference. They are held to the code by `tests/lib/test_every_json_the_tool_reads_or_writes_is_described.py`, not walked by `check_data_dir`.

**A tool's answer is read only as its declared object** (2.2). When a step asks sqlplus, psql, `docker inspect` or a script, the tool builds a JSON object on one line and the step reads it with `shared_objects.declared_lines(object, output, where=...)`: the lines that parse as JSON objects **and** pass `check_record` against their entry, in output order. A line that does not match is no answer - never a letter, a word or a column position read off the text. The objects are entries of kind `output` (`output_postgresql_recovery`, `output_oracle_instance_state`, `output_oracle_database_state`, `output_container_state`, `output_oracle_newest_log_scn`).

**An answer is checked to its JSON types, its arrays item by item** (2.2). An array's constraint names what each item is: `item_kind` (`string`, `integer`, `number`, `boolean`, `object`), `item_object`, a described object each item is checked against, or `item_constraint`, a whole constraint each item is held to - a row that is itself a list of `json` cells - so a backup's `files[]` is `output_backup_file`, a verify's `databases[]` `output_verified_database`, a restore's `steps[]` `output_restore_step_run`. An entry of kind `output` is checked `typed`: `"5442"` is not an integer there, `"true"` not a boolean, a number not text. A config file or a request a person writes keeps the lenient reading its parser has (`"confirm": "yes"`). The suite holds every backup / restore step function to its declaration for the whole session (`tests/conftest.py`, `DECLARED_STEP_ANSWERS`): whatever a test makes a step answer is checked.

`config_references.py` is the second half of that idea and a different guarantee: not *is
this field valid* but *does this field's pointer land anywhere*.
`data/config_references.json` declares the pointers between config files — a backup job's
`server_id` into `db_instances.json`, a SQL target's `credential_name` into `users.json` —
and `check` follows them, failing only on **active** records. It was written the morning an
active backup failed every cycle with `server_id not found in db_instances.json`: both files
were valid, and nothing in the tree compared one against the other.

* `notify` — `logging_on_run` / `alert_on_warning` / `alert_on_error` → Telegram level → chat.
  `rule_for_level`: a warning is `alert_on_warning`, an error or a critical `alert_on_error`, the rest
  `logging_on_run` (a warning was `alert_on_error`'s until then). An object that states no
  `alert_on_warning` is read on its own resolved `alert_on_error` - what it ran on - and
  `earlier_defaults.state_warning_rules` writes that copy for `upgrade-config`'s `notify-warning` step (there, not in `notify`: `notify` reads the node's chat levels, and the upgrade works from its request alone); a `NotifyConfig` built
  with two rules gets the same.
* `time_window` — ten wall-clock bounds, one day-of-week set (`weekdays`, ISO 1-7) and three intervals.
  Consulted on every daemon tick. The weekday reaches every scheduler through one `if` in
  `time_window_closed_reason`, because `is_time_window_open` is that function negated.
  **A reader that only shows a window reads it through `window_of(record)`** (rules R20):
  the parsed `TimeWindow`, or `None` when the record's window does not parse - a listing never fails
  on a record the scheduler refuses.
  **Every interval is measured from the previous run's start.** `due_from_row` (row in, verdict out)
  decides it for the daemon, `sql_tasks`, `metrics` and `backup_restore`, with `run_anchor` the only code
  that picks the anchor column and `explain_due` producing the verdict and its reason together; the
  reports app asks `repeat_due` with the start of the run that last sent. Given `this_node`, a run still
  `running` on **another node** is never due, not after its timeout either: that node closes it
  (`run_claim.another_node`).
* `cleanup_retention` — how long a directory of backups keeps them, in **seconds**: one name on a
  backup job and on a restore entry. Mandatory on both — an absent field reads exactly like a
  considered one. `0` means *no age gate*, not "keep everything".
  Since 0.35.0 it may also be an object of windows per file type (`parse_per_type` ->
  `Retention.window_for`, `"keep"`, `default`), with the rules that hold across types: a
  dependent kept past its base, a chain incremental with a window of its own, the point-in-time
  reach, a window under the job's interval. `parse` still answers one number: the longest.

### Rendering and formatting

| Module | Purpose |
| --- | --- |
| `result_format.py` | render one result set the way the caller needs to read it; `shown` - every character that draws nothing written out as `<U+200B>`, for an answer a model reads: zero width, tags, the blank braille cell, delete, private-use characters, and a `U+FE0F` that follows another (one alone belongs to its emoji) |
| `xlsx_export.py` | dependency-free XLSX writer for a single result-set sheet |
| `xlsx_import.py` | read one sheet out of an XLSX, build a table on any engine dbabrain knows. A file is held to the `max_unpacked_mb` its caller states before a part of it is unpacked or a row kept (`ReadBudget`) |
| `delimited_import.py` | the same, for tab / comma / semicolon / pipe text |
| `inventory_render.py` | merge a health overlay into the canonical inventory and render it; `seed_inventory` builds a first canonical file from `db_instances.json` servers — identity only, no credential reference (the reports app writes it under the webhost root). Hides nothing by default — see below |
| `listing.py` | what a `/spbot_list_*` reply shows |
| `report_archive.py` | naming and daily archiving of published reports — path in, path out |
| `telegram_text.py` | fit a body into Telegram's limit **by splitting, never by cutting** |
| `telegram_command_text.py` | read a `/spbot...` message into a command and arguments, and write one back as the line that runs it |
| `process_liveness.py` | (0.26.0: `stop_process_and_children` stops a process this one did not start, with everything under it, only while it carries a recorded start time - for a SQL task run past its timeout) is this PID a *running* process — the zombie trap on POSIX and the `OpenProcess` one on Windows, in one place. Since 0.26.0 also `process_start_marker` (the start time that tells a reused PID from the original), `child_start_marker` (the same, only for a child of this process - read right after a `Popen`), `own_group_kwargs` (start a child as the head of its own tree) and `stop_process_tree` (`killpg` on POSIX; on Windows every descendant from a process snapshot, terminated through the API - `lib` runs no CLI, so not `taskkill`). Since 2.9 `stop_started` ends a process this one started, through its `Popen`, with everything under it, and answers the pids it could not end; `stop_and_collect` does so for one whose pipes were being read - the one way a run stopped at its deadline is ended (`transport.process`, `transport.standing`, `mcp.entry_restore`). **A tree is walked only while its PID still carries the start marker taken at launch** - a walk from a bare PID ends whoever holds the number now; without a match only the `Popen` itself is stopped. `stop_own_children`: a process ends everything it started, and theirs, at once and without grace - for a standing `metric-batch` process whose owner went away in the middle of a batch, so that a collector script does not finish for nobody |
| `drill_tiers.py` | (0.35.0) a restore drill's `tier` - daily, weekly, monthly: how often it is meant to run. `parse_tier`; `backup_restore` records it on each run and the restore page shows it. It judges nothing: `db.restore_drill` does |
| `restore/landing.py` | (0.39.0) which databases a script-driven SQL Server restore takes and the name each lands under: `parse_landing` (`database_mappings` or `restore_all_databases` - exactly one; two databases under one name, a list also in `env.MSSQL_DATABASES`, or a mapping on a whole-instance engine refused by name), `require_landing` (refused inside the entry's run when it states neither), `state_restore_landing` (`upgrade-config` moves `env.MSSQL_DATABASES` over) |
| `report_texts.py` | (0.39.0) the texts a report page shows, as data: a metric's `report_policy.label` / `action` / `action_by_platform` / `action_by_db_type`, and `reports_config.json`'s `page_texts` (each health area's label, threshold and note; each fleet card's title, body and action). `pick` reads one text as it is said for an engine, else an operating system, else in general; `state_metric_texts` / `state_page_texts` are what `upgrade-config` (`report-texts`) writes into a node's own files where it states none |
| `bot_menu.py` | (0.39.0) the bot's "/" menu read from `telegram_support_commands.json` - each command's `menu_description` in `sort_order`, for the commands the node may run (`menu_from_commands`: the menu, `not_described`, `switched_off_here`, a line Telegram would refuse named); `state_menu_descriptions` is what `upgrade-config` (`menu-descriptions`) writes into a node's commands that state no line |
| `restore/stated.py` | (0.39.0) the fields of a backup or restore record that decide its run, one table per kind - `SCRIPT_RESTORE_FIELDS`, `SHARE_RESTORE_FIELDS`, `BACKUP_ENTRY_FIELDS`, `BACKUP_JOB_FIELDS` (`allow_production_target`, `checkdb`, `copy_selection`, `space_check`, the switch, the window's three intervals, the notify rules, the check's limits, the tier, the copy, the share-driven target's instance and timeouts, a backup's scrub): each with what a record that left it out ran on and what it decides; `unstated` (what a record leaves out - a share-driven entry read with the block above it, never with the parser's table), `require_stated` (refused inside its run, naming each), `state_record` / `state_restore_fields` (`upgrade-config` and the registrars write the value it ran on, every value read before the first is written). Holds `RESTORE_PARSER_DEFAULTS` and `DEFAULT_REPEAT_SECONDS`, which the share-driven parser and the scheduler import; reads a notify rule without `lib.notify`, which checks a level against the node's config (R09). Also each field's one home (`HOME`, `misplaced`, `require_in_place`), the tuning values and the restore steps' limits (`restore_timeout_seconds`, `recovery_timeout_seconds`, `verify_timeout_seconds`, `listing_timeout_seconds` - a ran-on value may be a function of the record, 600 / 300 by engine), the env a restore reads (`env.ORACLE_SID`, `env.PGDATA`, `env.PG_STAGING`, `env.IMP_*`), `server_metadata.on_unsupported`, `server_metadata.agent_jobs_enabled` (stated by a block that replays Agent jobs; it has no ran-on value, so nothing writes it), and the ran-on words the parsers load an entry on (`VM_PLATFORM_RAN_ON`, `METADATA_SOURCE_RAN_ON`, `METADATA_ON_UNSUPPORTED_RAN_ON`) - one place, never a second copy in a parser |
| `consistency_check.py` | (0.37.0) a restore entry's `checkdb_timeout_seconds` (60-86400; `upgrade-config` writes 3600) and `checkdb_jobs` (1-16; writes 1, `pg_amcheck --jobs`): `parse_timeout`, `parse_jobs`, and `verify_fields` - the `verify-restore` fields they become, read from the entry with no default of their own, which `verify-restore` requires. Read by both restore-entry loaders, so the share-driven and the script-driven entry cannot disagree |
| `repository_check.py` | (0.37.0) what a server's repository folder must hold - every proven copy at its bytes, an encrypted copy as its `.age` (its plain file no longer once deleted) - and the findings that fail the offload run: `stray`, `missing`, `size_differs`, `not_a_file`. `expected_files`, `findings`, `is_clean`, `describe`. Pure: `backup_restore.offload.check_repository` lists the folder (`list-files`) and reads the catalog |
| `trie_regex.py` | (0.35.0) `alternation(words, fold=False)`: one regular expression for many literal words, written as a trie - the same matches as `a|b|c` sorted longest first, without `re` trying every branch at every position. `check-identifiers` took over ten minutes on the shipped tree, 90 % of it in one 856-spelling alternation; about a minute since. `common.identifier_scan` and `lib.pseudonym` (the showcase scrub) build their word lists with it |
| `node_environment.py` | (0.35.0) how this node runs: `operating_system`, `runtime` (docker / kubernetes / host), `install_form` (pip or a source tree), `shell` (`powershell-5.1`, `powershell-7`, `bash`), and `summary_line` - the one line the AI assistant writes its command lines for. `self-status` imports the first two from here; they were its own until the assistant needed them, and an app cannot import `common` |
| `backup_runbook.py` | (0.38.0) how to run one backup or restore entry by hand, as facts built from the entry's own configuration; no caller builds a runbook now. `node_form` writes a line for the node it is typed on (`dbabrain backup-restore ...` when pip-installed, `<that Python> -m dbabrain.backup_restore.cli ...` in a source tree) and the master's `control.cli worker-run -- ...` form; `bot_twins` finds this node's bot commands that run a backup, a restore or a copy by what they **run** (`command_argv`), with their level; `backup_runbook` / `restore_runbook` give the entry's facts, its flow step by step (each on or off as its `offload_*` fields state), the steps - dry run first - each saying whether it changes anything, what it touches and what can refuse it, and where to watch the run; `build` finds the entry by `backup_id`, `restore_id` or `server_id`, lists every entry when none is named, and answers a name nothing carries with the close ones; `for_asker` takes a changing step's lines away from an asker whose Telegram level may not run the bot command that does the same - the comparison is the bot's own rule, passed in. `LOG_STREAM_JOBS` (the jobs with no full / diff level) is read by `list-backups` too. Pure: its caller reads the files and knows the asker |
| `ai_assist.py` | the AI assistant's settings and rules: every field of `ai_assist.json` with its shipped value (`SETTINGS_FIELDS`, `shipped_document`, `state_ai_assist` - what `upgrade-config` writes), `parse_ai_assist`, a call's price, and `decide` - may a question go, and with how much. Since 0.38.0 the assistant's name: `assistant_name` (kind `name` - one line, never empty, the shipped value written here once), `stated_name` for a reader that only shows it (the console), and `called_by_name` - a message that starts with the name, or carries `@<name>`, is addressed to the assistant. `RELAY_PATH` (`/ai`) is the relay's path on dbabrain.dev; the address before it is the node's server record |
| `node_identity.py` | the tool root's own identity - a random id in `runtime/node_identity`, written once (by the shared writer, so a sealed node keeps it in its tree across restarts), handed by the daemon to its children in `DBABRAIN_NODE_IDENTITY` and recorded on every claim - because a container's host name changes on every recreate and the node does not. `""` when the root cannot hold the file, which reaps nothing sooner |
| `app_timeout.py` | the timeout the daemon will enforce on this process, read from `DBABRAIN_APP_TIMEOUT_SECONDS` (which the daemon sets on every child whose command has one), and a budget as a share of it - `None` outside the daemon, where nothing kills the process; `PROCESS_STARTED`, what both are counted from |
| `file_lock.py` | `FileLock(path, wait=True)`: an exclusive lock on `<path>.lock` for one read-modify-write - `flock` on POSIX, `msvcrt` waited for on Windows (`LK_LOCK` gave up after ten tries and raised). With `wait=False`, raises `LockHeld` immediately if held. The secret stores, Telegram routing files, and metric batch claims share it |
| `daemon_state.py` | the daemon's own start, left in `runtime/` so something that is not the daemon can say how long DBA Brain has been up — believed only while its pid is alive |
| `sql_task_target.py` | where a SQL task target runs, in true words - `server/instance.database` on SQL Server, `master` when no database is named, never the `service_name` SQL Server does not have - and which part of a failed connection failed: `classify_connect_failure` (4060 database / 18456 login / unreachable), `near_match` (the same name in another case first), and the messages naming the instances or databases the server does have |
| `driver_warnings.py` | is a driver error only a **warning** - every SQLSTATE it carries class `01` (pyodbc joins all the diagnostic records into one message, so the first is not enough) - and `read_next_set`, the `nextset()` every result loop calls: a warning is recorded and ends the reading instead of failing the run. Measured, not assumed: pyodbc closes the statement there, the rest of the batch still runs on the server, and nothing after it - result sets or errors - reaches the client, so the caller decides what an open transaction may conclude |
| `store_outage.py` | which store failures are worth waiting out — the PostgreSQL SQLSTATEs that mean *not now* (`08xxx`, `57P01`–`57P03`, `53000`/`53100`/`53200`/`53300`), the socket failures that carry no code (pg8000's *Can't create a connection to host …* among them since 0.27.0 - it wraps every refused or timed-out connect, the socket's own words one link down), and a **bounded** backoff (6 hours per outage - long enough for a person to free a full disk). Without it a two-second restart of the store's container ends the daemon on `FATAL 57P03`; past the budget the error is raised exactly as before, because a daemon that waits forever schedules nothing while looking alive |
| `restore_space.py` | the room a restore must find before it starts: `free >= bytes x factor`, default **2.0** for every engine (1.5 until 0.26.0), asked of the files still to stage (`remaining_bytes`: one the target holds at its size is not counted) - and, only for an entry that says `measure_restore: true`, once more before each database's first RESTORE, of the files the backup says it holds less the ones it overwrites (`judge_restore`). Arithmetic and vocabulary only — no filesystem, no SSH — so the rule can be read without a host to run it against; the `df` a Linux target is asked with and its reading (`free_space_command`, `parse_df_free_bytes`) are here too, as text, with the PowerShell a Windows target's drive is asked with (`windows_free_space_script`, `parse_windows_free_bytes`, 0.39.0), because both restore paths ask it - the app's share-driven copy and `common`'s copy between two hosts. |
| `run_claim.py` | who owns a run that is still `running`, and when that ownership may be taken away: a live pid on this host holds its claim **however long it has run**, a dead one frees it at once, a row this node claimed under a host name it no longer has (a recreated container, `node_identity`) is freed at once, and another host's row that names no node waits for its timeout plus an hour. **A row another node claimed is never freed from here** (`another_node`: its claim names a node identity that is not this one's) - not by age, not at its timeout: that node closes it, or `db.cli scheduler-node-gone` does. `at_timeout` is the SQL-task reaper's rule: a row the rules above would keep is closed all the same once it is past its timeout - another node's excepted - and `claim_started` records when the claiming process started, so that process and no other is stopped first. Reaping a row is what releases its key, so this and “may another run start?” are the same question |
| `instance_fields.py` | (2.2, rules R59) which `db_instance` field each engine needs: `TABLE` - per field, per `db_type` one of `REQUIRED`, `ON_HOST` (`required_on_host`: an engine on the host itself, no `container_name`), `OPTIONAL`, `NOT_USED` - the same table as the reference's `required_by`, held equal by the guard; `gaps(record, leave_out=)` names every gap of one record (`missing`, or `value` for a field its engine does not use; an inactive record has none) and `sentence` says them, for `instance-add`; `lib.shared_objects` reads the reference's copy for `check-objects`. `ENTRY_ENV_FACTS` maps a restore entry's env keys that restated its target machine's facts (`ORACLE_HOME`, `ORACLE_SID`, `PGDATA`, `PG_BIN_DIR`, `PGPORT`) to the instance field that holds each; `move_entry_facts` is `upgrade-config`'s `instance-facts` step, `oracle_sid` the SID a restore uses (`sid`, else `instance_name`); `misnamed` - what a server may be called: `instance-add` refuses a text that is no name, `check-objects` names one written before |
| `login_addresses.py` | where each stored password is sent: `served` reads the addresses a `password_ref` serves out of the inventory and `users.json`, `at_new_addresses` names those it did not serve before - what `instance-add` and `remote-credential-add` answer as `logins_at_new_address`. Names, never a value |
| `field_names.py` | one name per concept (0.22.0): `RENAMES` is the one table of old -> standard field names per object - an instance's `enabled`/`env`/`ord`/`database`/`db_name`, app and Telegram commands' sort order, a SQL task's `sql_name`, a restore entry's `databases` and its blocks' `password_env` / `sql_password_env`, a docker connection's `engine`/`database`/`password_env`, the store's and the policy overrides' `database`, an SLA policy's `name` and synonyms, credentials' `notes`, a console block's `ord`. `MOVED_ONLY` holds names moved in the files but not handed out under both (`sqlserver_major_version`); `STATUS_TO_ACTIVE` the records whose string `status` became the boolean `active`. `read` / `with_both_names` let a reader take either spelling; `standardize` moves one record in place and reports - never chooses - when its two spellings disagree. `common.cli upgrade-config` runs it over `data/`, and the reference's `legacy_fields` are held to this table by the suite |
| `node_role.py` | whether a record declaring a `node_role` runs on a node of a given role (`runs_on`). The daemon, the Telegram processor and `self-status` ask the same question; the first two had separate copies that already disagreed about what an empty role means, so each caller now passes its own `default` (`all` for an app command, `worker` for a support command) and the rest of the rule is written once |
| `run_mode.py` | whether the daemon waits for an app command to finish before starting it again: `sync` (the default, and what every command did before the field existed) or `async` with a `max_parallel` cap. An `async` command **must** refuse its own duplicate work, because the daemon will not — which is safe only because each unit of work claims a `running` row the store's unique index will not issue twice |
| `telegram_severity.py` | the severity emoji, applied once at the send layer |
| `powershell.py` | quoting, encoding, and the `Invoke-Command` wrapper |
| `wmi_run.py` | a command's round trip over WMI alone: the `.cmd` script (`set "NAME=value"`, a `%` doubled), the VBScript runner and the one `Win32_Process.Create` command line that echoes and starts it (under cmd.exe's 8191 characters), and a local login named `MACHINE\user` - `<address>\administrator` is refused where `<host name>\administrator` logs in. `common.wmi` carries it |
| `sql_text.py` | SQL text and result limits — the parts of running a query that are not the running. Since 0.28.0 also `apply_sql_settings`: a metric's `sql_settings` written into the `DECLARE`s its SQL file carries - or a `<number> AS name` line of an Oracle / PostgreSQL `params` CTE - a number only, into a name the file declares exactly once. `sql_literal` is the one place a value becomes a string of an engine's SQL, for what takes no bind parameter: MySQL's backslash doubled, PostgreSQL's written `E'...'` so it reads the same with `standard_conforming_strings` off |
| `sqlserver_certificate.py` | `DEFAULT_NAME`, the one name a backup's certificate takes when a record states none (`dbabrain_backup_cert`; the backup script, both restores and `restore-key` each held a copy until 0.29.0), and **the one batch that makes a backup-encryption certificate available on SQL Server** (`import_batch`, and `parse_marker` for its answer): by thumbprint - the SHA-1 of the `.cer` - and never dropping one; a taken name becomes `<name>_<8 hex digits>`. `restore-key`, the SMB restore and (written out) the shell restore send it (0.24.0) |
| `folder_rights.py` | (2.11) who else on the host may change a node's folder, and so have the daemon run a command: `init` and the daemon's start say it (`app.daemon.folder_rights`), with the command that ends it |
| `pg_verifier.py` | (2.11) what PostgreSQL keeps of a password (SCRAM-SHA-256, md5), made here: a rotation sends that and never the password, which a server that logs its DDL would write down |
| `mysql_locks.py` | (2.11) who waits for an InnoDB row lock behind whom, asked so that the question holds nobody up: from 8.0 on by key from the transactions that wait, before it by the view of `sys` |
| `mssql_ddl.py` | SQL Server DDL rendered from catalogue rows - pure text in and out, no connection; the counterpart of `common.schema_catalog`, which reads `sys.*` |
| `name_filter.py` | which names a request selected, and which of its patterns matched nothing (`select`, `unused_patterns`) - the third answer is the one that kept being forgotten |

`telegram_text` and `telegram_severity` are order-dependent and the order is load-bearing:
splitting must happen **before** decoration, because `telegram_severity` tells a first chunk from a
continuation by the `[part i/n]` marker that the splitter writes.

### A call to `common.cli`, and the routing

* **`common_cli.py`** — builds the call to `common.cli` / `db.cli` (`CommandSpec`: the argv, the
  stdin bytes, the deadline, whether stderr streams) and reads the envelope back - the whole of
  stdout, or the last JSON object in it when a native tool printed a line first (0.26.0); an answer that is not an object is no answer. Starting it is
  `transport`'s ([`15_transport.md`](./15_transport.md)). Also
  `build_standing_command`: the call for a command's standing form, which carries no request; and
  `quoted`: what a process that gave no answer wrote, cut as `read_answer` always cut it - one
  function, so a kept process's sentence quotes exactly what a one-shot's does.
* **`standing_form.py`** — what the two ends of a standing form spell the same way:
  the word that asks for it (`FLAG`, `--standing`), a request as one line (`request_line`), and the
  line a standing process writes about itself (`state_line`, `read_state`). Here because its two
  ends cannot share it any other way: `transport.standing` owns the process and
  `common/cli_standing.py` is the process, and neither imports the other.
* **`telegram_route.py`** — the notification route (`telegram_route`, `telegram_groups`), read from
  the configuration in-process and cached for a minute; it fails closed and says why.

### Infrastructure

| Module | Purpose |
| --- | --- |
| `stdout_lines.py` | `line_by_line()`: what a command prints leaves at the end of each line, wherever its output goes - Python holds 8 KB back from a file or a pipe, and a run that is stopped loses it. Each app's `main` calls it first; not `mcp`, whose stdout is the protocol's, nor `common.cli`, which prints one answer there and says where it is on stderr |
| `response.py` | the one response shape every `common` CLI command returns - since 0.26.0 with `error_kind` (`null` on success; `fail(..., kind=)`, default `failed`, an unlisted kind recorded as `internal`); since 2.2 `emit` prints a success only as its command's answer model (`held_to_its_answer`): one whose `data` breaks it is answered as a failure of kind `internal`, every field named; `one_line` is that same response on one line, for a command's standing form, where the line is what tells one answer from the next |
| `request_types.py` | renders the reference's `input_*` / `output_*` entries as static types (`render`), the typed overloads of `transport.common_cli.run` / `run_allowing_failure` (`render_transport_stub`) and the pydantic models every record is held to (`render_models`, `lib/models.py`) - one description of a request, the reference, and the types derived from it rather than written beside it. Pure: text in, text out; `control.cli request-types --write` writes the files |
| `cli_types.py` | **generated** by `request_types.render` - a `TypedDict` per request (`<Command>Request`) and per answer (`<Command>Answer`); held to the reference by `tests/control/test_cli_types_match_the_reference.py` |
| `models.py` | **generated** by `request_types.render_models` (2.2) - every object of the reference (input, output, field, object) as a strict pydantic model, `MODELS` by the object's name, each class made by a factory of its own the first time it is asked for, so a `common.cli` process does not pay for all of them at import; `COMMAND_REQUESTS` / `COMMAND_ANSWERS` name each command's two objects, `MCP_REQUESTS` / `MCP_ANSWERS` each MCP tool operation's own, by `lib.mcp_tools.operation_key` (`read-instance errorlog`, `run-select`) - one request, an answer per shape it can send; a field whose name a Python attribute cannot carry (`schema`, `list`) keeps it as its alias; a field an MCP operation offers, at any depth, carries its purpose as its `description`. Held to the reference by `tests/lib/test_the_models_are_the_reference_rendered.py`. |
| `model_rules.py` | what the models share: `Declared` (`strict`, `extra="forbid"`), the not-blank / unique / `object_checked_by` checks, `problems(object, record)` in `check_record`'s findings shape, `fields_at(object, path)` (what the object at a path of a record takes), `refusal_said` / `declares` (what a stored `DeclarationError` named, and whether the reference declares it now) and `validated(...)`, which raises `DeclarationError` naming the object, the step and each field; a class with a `one_of` refuses a record stating none or several of a group. A model never reads an older spelling, a stand-in field, an enum without its case or a word as a boolean: each value is its declared form |
| `declared.py` | `@declared(takes="input_x", answers="output_x")` (2.2): a function's request (the parameter `request`, or the one named) is validated against its model before it runs - refused as kind `request` - and its answer after - a `DeclarationError` of kind `internal`, the step named. Returns what the function returned, untouched. `or_none=True` declares `None` as an answer: nothing to say; `attribute="metadata"` holds the answer's attribute instead of the answer (a result object). The object's name is checked at import, its class built at the first call. Every backup and restore step carries it |
| `errors.py` | the kinds of error, named - `request`, `not_configured`, `refused`, `unreachable`, `failed`, `config`, `internal` (`KIND_*`, `KINDS`) - and a base per kind (`RequestError` and `ConfigError` are also `ValueError`; `NotConfigured`, `Refused`, `Unreachable`, `OperationFailed` also `RuntimeError`; `InvalidConfig` and `InvalidRequest` are the `config` / `request` kinds for a site that raised a bare `RuntimeError`), so a module's own error class gains a kind without any `except` changing - every class in the tree has one, and no bare `RuntimeError` is raised (rules R48). `kind_of(exc)` - its own kind, `unreachable` for the built-in connection and timeout errors a driver raises, else `internal` (never a guess). The kind is what an answer carries as `error_kind` and `lib.common_cli.CommonCliError.kind` reads back |
| `request_check.py` | a `common.cli` request held to its command's request model before the command reads it (rules R49): `check(command, request)` validates it against the strict model rendered from the **packaged** reference (never a node's `data/` - R09) - since 2.2 every finding refuses, an undeclared key and an older spelling included, and a blank string is a value, not "not given" (until then those were measured, not refused); `refusal(findings)` is the sentence. `common/cli_request.py` calls it, and appends every finding to `DBABRAIN_REQUEST_CHECK_LOG` when that is set |
| `paths.py` | where the tool is on disk, and — separately — where its configuration is. See below |
| `shell.py` | cross-platform shell helpers |
| `server_place.py` | where a server runs, in the pages' words: the machine (physical, or virtual and what its host calls it) and the engine (in a container, or installed on the OS), from facts already read (2.10) |
| `scheduler_lease.py` | the rule of the scheduler lease, with no store and no process in it: the `scheduler_lease` block of `store_config.json` read into `LeaseSettings` (`parse_settings` - each of `lease_seconds`, `renew_seconds`, `handover_wait_seconds` required, refused by name; `require` - the refusal a daemon gives when its node states no block), `OwnView` (what a node may believe of its own lease by a clock that does not step: `lease - renew` seconds from the reading taken before the renewal was sent), `LeaseToken` and the `DBABRAIN_SCHEDULER_LEASE` variable a child is handed it in, `node_is_live` (the one age a node's last report may have: `lease_seconds`, on the store's clock), and what `init` and `upgrade-config` write into a node's files - `SHIPPED_SETTINGS` (the block), `shipped_placement` (each shipped command's placement, read from the shipped `app_commands.json`, no table of it in the code), `OWN_COMMAND_PLACEMENT` (a command the node made) - never read as a default. `run_claim` (`another_node`: another node's run is never judged by host, pid or age), `time_window.due_from_row(this_node=...)` and `app_schedule` (`on_standby`, `beside_another_node`, `placement_unstated`) read by it |
| `app_schedule.py` | one app command of `app_commands.json` (`AppCommand`, `parse_app_command`) and whether it runs now: `runs_on_node`, `window_open`, `due` - the daemon's defaults (retry 60 s, timeout 300 s) stated once - and where it runs on two nodes: `on_standby` and `beside_another_node` as the record states them, `None` where it does not (`placement_unstated`; the daemon then refuses to schedule it, naming the field), and `due(..., other_nodes_run=True)`, which does not wait for an open run of a node that no longer holds the command. `command_id_from_env` is the command the daemon started this process for (`DBABRAIN_APP_COMMAND_ID`), empty for one a person started. In `lib` so `jobs.daemon` and `db.node_status` read by the same rules (R42) |
| `dbabrain_key.py` | (1.0.0; **2.3: the key decides only the link** to dbabrain.dev - `LINK_FEATURE`, `link_gate_here`; a premium feature asked of it is refused naming the node's registration certificate, see `node_registration.py`) a dbabrain key read **offline** and, until 2.3, the one answer to "may this feature run": `parse_key` (the `dbbk1.<payload>.<Ed25519 signature>` token dbabrain.dev signs, held to `tests/fixtures/dbabrain_key_vector.json` - checked against `SIGNING_PUBLIC_KEYS`, the public halves this release ships), `standing` (`none`, `invalid`, `active`, `ended`, `revoked` - the last online answer for this key; **no grace since 2.3**), `warning_due` (14 / 7 / 3 / 1 - only the steps shorter than the key's own term: a 14-day key's first is 7), `may_run(standing, feature)` (`FEATURES`; no asked-for exception since 2.3), `node_standing` (the key from the store, offline - since 2.3 no online answer is kept beside it: the link asks dbabrain.dev itself; never raising), `https_origin` (an https origin, strictly: a host, an optional port, nothing else) and `link_server` (the key's signed `srv` - dbabrain.dev's address the key links to; a key without one raises, naming `key-request`, and `may_run(LINK_FEATURE)` refuses it), `link_gate_here` (2.3; `gate_here` until then - it moved to `db.node_certificate.gate_here`) / `said_at_the_door` (a gated CLI's door: refused is `EXIT_NEEDS_KEY`, 3, on a node never registered too), `feature_of_command` for the scheduler |
| `node_registration.py` | (2.3 A8) a node's registration certificate (`dbbr1.<payload>.<Ed25519>`) read **offline** - `signed_payload`, `verify_certificate` / `check_certificate` (signature, node_id, admin, the node token's SHA-256, term, the contact window N) - and **the one answer to "may this premium feature run"** since 2.3: `certificate_standing` (`none`, `invalid`, `another_node`, `expired`, `admin`, `revoked`, `superseded`, `contact`, `no_data_key`, `active` - `unreadable` when the node's facts could not be read refuses as `invalid`; `data_key_ids`, the dkids the node's keyring holds, is required: a certificate carrying no data key, or one the keyring does not hold, is `no_data_key`, judged after the contact, `data_key_why` saying which; the `build` it states decides nothing), `admin_why` (the certificate's admin an active admin user of the store's rows), `may_run(standing, feature)` (only `active` opens; no grace; an asked-for restore neither), `warning_due` (inside `certificate_warn_days`). **The contact with dbabrain.dev** (2.3, 0b.12): `signed_status` reads a `dbbs1.<payload>.<Ed25519>` signed `GET /node/status` answer (`v`, `skid`, `node_id`, `node` - the node token's SHA-256, `cert_id`, `state` in `STATUS_STATES` = active / expired / revoked / none, `checked_at`; dbabrain.dev's key, as `dbbr1`), `status_verdict` is `active` only for this node_id, this token, this `cert_id`, `active`, and `now - checked_at <= N`, every other answer a refusal naming why (an unknown state never reads as active); `contact_seconds_of` reads N from the verified certificate's payload - `contact_seconds`, dbabrain.dev's policy signed into it (a JSON integer, at least 1; none, 0, negative, a fraction or a string makes the certificate `invalid`, naming `dbabrain mcp register` - no default, no other source; until then the node's admin stated N with the `mcp contact-set` command, removed - a new N comes only in a new certificate, `dbabrain mcp register`); `check_registration` is the whole check - certificate, admin, contact - a node's relay and register ask. **dbabrain.dev's address** (2.3): `verify_server_record` reads a `dbbu1.<payload>.<Ed25519>` server record (`v`, `skid`, `server`, `node` - the node token's SHA-256, `issued_at`) - the exact prefix, a key this release ships, this token, an https origin and, when given, the address just called - and `server_of` answers its origin; every refusal names `RELINK` (`dbabrain mcp connect --relink`), never a default address. What the node holds (token, account, record, certificate, status) is kept by `db.node_certificate` in one row of the store, never in the secret file. The store's facts are read by `db.node_certificate` ([03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23)) |
| `build_digest.py` | (layer 3) which build of dbabrain this is: `measure(package_dir)` - every file of the package, `__pycache__` left out, as `dbabrain/<path>`, its size and sha256, in the `dbabrain-build/1` text sorted by UTF-8 path bytes (`canonical_text`), and the SHA-256 of it (`digest_of`); the version read from the tree's own `lib/version.py` with `ast`; a symbolic link or an entry that is neither file nor folder refused by name (`BuildDigestError`). `running()` measures this process's package once. Held with the Worker's `builds.ts` to `tests/fixtures/build_digest_vector.json`; `common.cli build-digest` runs it by hand ([13](./13_common.md#which-build-this-is-build-digest)) |
| `data_signature.py` | (layer 2) a signature over one catalog fact with the node's data key, pure: `sign(kind, node_id, fields, dkid=, key=)` -> `dbbd1.<dkid>.<base64url HMAC-SHA256>` over `"dbbd1\n" + kind + "\n" + node_id + "\n" + JSON(fields)` (sorted, no spaces, UTF-8, every value text or null - the writer renders); `verify(...)` -> a `Verdict` of `VERDICTS`: `ok`, `unsigned`, `mis_signed`, `unknown_key`, `refused_at_migration` (said first, whatever the row carries now). `KINDS` the seven facts of the plan's 2.4; a kind, node, field or key that is not one is `SignatureRefused`. Nothing signs with it yet: the catalog's writers and readers are phases 2.3-2.5 |
| `frame_pass.py` | (2.2) the node's own check of each request dbabrain.dev hands it, after dbabrain.dev's own: `check_pass` answers the pass of a frame only when it is signed by **the one key this node is linked by** (`public_keys`, the caller's to state from the node's server record; a `dbbf1.` pass is never read as a key), names the address this node is linked at (`server`), is for this frame's id and body, names this node's token (SHA-256) and node_id, an asker who is the one the frame's header names, the account the node was linked for, and the dbabrain.dev request it was made for (`request_id`, a uuid), is in its term (its own, plus the node's stated `clock_slack_seconds` - `pass_clock_slack_seconds` of `mcp_tools.json`, 300 as shipped) and new (`SeenIds`); else `PassRefused` saying which. A node that does not know its token, account, node_id or address relays nothing. `refusal_body` is the JSON-RPC answer the person reads |
| `secret_temp.py` | where a secret that must be a file for a moment is written (2.0.0): `DBABRAIN_SECRET_TMPDIR`, else `/dev/shm`, else the default temp folder (a Windows master) - memory, never the disk ([03](./03_app_command_daemon.md#the-secret-broker-no-child-holds-the-passphrase-200)) |
| `secret_broker.py` | the secret broker's protocol and client (2.0.0): `DBABRAIN_SECRET_SOCKET` names the worker's daemon's socket, `BROKER_KEY` is the stand-in `secret_text.resolve_key()` answers a child there, and `encrypt` / `decrypt` hand an envelope to the daemon - a child never holds the passphrase. The server is `dbabrain/jobs/secret_broker.py` ([03](./03_app_command_daemon.md#the-secret-broker-no-child-holds-the-passphrase-200)) |
| `secret_text.py` | encrypted secret-text storage, and `set_secret_everywhere` — the one writer that updates **both** the encrypted store and the plaintext source the deploy regenerates it from. `write_secret_file` is how any secret file is written: atomic, `0600` on create (`atomic_write_text(private=True)`), mode and owner kept on replace; `init`'s `secrets/secret_text.json` and `instance-add`'s store are written the same way |
| `store_reads.py` | (2.1.0) what a `store` collector (`metrics/collectors/store/`, run by the node's own interpreter) and its readers share: `handover` (the reads in `DBABRAIN_STORE_READS`; missing or broken is `store_error`, never empty), `answer` (the rows it prints), `graded` (what a grader of the backup catalog prints and its exit code: its rows and 0, or why its reading cannot be read and 2 - a broken reading is never graded as an empty one), `set_pair` / `set_pairs` (a `key=value` of a message written or replaced), `setting` (a number from its environment, else the file's own, which the catalog states too), `epoch`, and the units an inventory's rows are written in (`UNREADABLE_UNIT`, `SUMMARY_UNIT`, `CHANGE_UNIT`) that `reports.protection` reads back; `FILE_IO_TOTALS` (the file-statistics totals every engine's `PERFORMANCE_IO_LATENCY` row carries, in SQL Server's names) and `MS_PER_READ_UNIT`, which the read-latency store metrics share ([04](./04_metrics_engine.md#store-reads-a-metric-that-reads-earlier-results-210)) |
| `store_reads_upgrade.py` | (2.1.0) `upgrade-config`'s `store-reads` step: a metric's `change_alert`, read by nothing since 2.1.0, becomes its `<CODE>_CHANGE` store metric - the node's levels into its `collector_env` (`change_levels`; `NONE` for a kind not stated), switched off where the source stated none - and `collection.store_reads_max_reads` stated once a metric reads the store (`state_store_reads`; `state_cap`, which `metric-inputs` calls too). The comparison itself is the collector file `metrics/collectors/store/inventory_change.py` ([04](./04_metrics_engine.md#store-reads-a-metric-that-reads-earlier-results-210)) |
| `metric_inputs_upgrade.py` | (2.1.0) `upgrade-config`'s `metric-inputs` step: what the metrics engine graded by until 2.1.0 (rules R58), moved to the metrics that grade now - a metric's `report_policy.clock` into its `collector_env` (`CLOCK_WARNING_SECONDS` / `CLOCK_CRITICAL_SECONDS`) and the shipped `grader` (its `reference_timeout_seconds`), the shipped `store_reads` beside them and the store-reads cap (`state_metric_inputs`); `POSTGRES_REPLICATION`'s variants stating `expected_replica_count`, and a target's `metrics.expected_replica_count` moved to `metrics.metric_overrides.POSTGRES_REPLICATION.sql_settings` (`state_replica_counts`). A node's own numbers move as they are. The clock grading itself is the grader file `metrics/collectors/graders/clock.py` ([04](./04_metrics_engine.md#graders-a-metric-graded-on-the-node-after-its-collector-210)) |
| `verified_cleanup.py` | (0.38.0) which backup files a cleanup may delete, and with what facts: `items_with_facts` (a path the catalog knows -> one `delete-verified-files` item; a path it does not -> kept, with the reason), `past_retention` (the regular files of a `list-files` answer written before the window; never the marker, a link or a file of unknown age), `husk_folders` (an emptied backup set's folders, deepest first - a folder empty by design inside a live set stays), `read_answer`. Pure: `backup_restore.verified_cleanup` makes the calls (docs/08) |
| `rights_gaps.py` | (2.1) `rights_gap`: the right a login lacks, read off a metric's error in its engine's own words - SQL Server's 229 / 916 / 297 / VIEW ... STATE, PostgreSQL's *permission denied for* and *must be superuser or have privileges of pg_...*, Oracle's ORA-01031 / ORA-00942, MySQL's *Access denied; you need* and *command denied*; `""` for any error not about rights (a refused connection, a timeout), so nothing is granted that changes nothing. What `collect --test-run` ends with |
| `read_only_sql.py` | the checks one plain read passes, asked of a statement `sql_reading` has read as its engine does. `read_only_sql`: one statement that starts with SELECT, WITH, VALUES or a bracket (`run-select` narrows that to SELECT, in `sql_reading.one_select`), no write word (`WRITE_WORDS`; a word counts only outside a name - `v$lock`, `#lock`, `@lock` are names), no lock hint (`LOCK_HINTS`: `UPDLOCK` / `XLOCK` / `TABLOCK(X)` / `HOLDLOCK` / `SERIALIZABLE` / `REPEATABLEREAD`, and `FOR [KEY] SHARE`), no function that acts though called from a SELECT (`WRITE_FUNCTIONS`, read with a quoted name's quotes off), none that runs a statement handed over as text (`TEXT_RUNNERS`), no Oracle package or URI type that acts (`ACTING_PACKAGES`; the reading ones - `dbms_metadata`, `dbms_lob`, `dbms_xplan`, `utl_raw` - pass), no blocked table, no MySQL `/*! */` - else `ReadOnlyRefusal` naming why. `refuse_files_elsewhere`: a SQL Server function that opens a file of the server (`SERVER_FILE_READERS`) takes its path as one plain literal, and never a path to another machine. `refuse_unseen_reads`: on the runtime store, a function that reads a table without naming it (`UNSEEN_READS`: `table_to_xml` ...) is refused for every reader. The Telegram assistant and the MCP server run SQL a model wrote; one rule for both |
| `store_reading.py` | who reads the runtime store for one call: `StoreReading` (an admin, or below it with the open tables and the rows held back), `parse_open_tables` / `parse_held_back` (`mcp_tools.json`'s `store_open_tables` / `store_rows_held_back`, held to their shape), `refusal` (a statement naming a closed table, a catalog, a `U&` name or a schema-qualified held-back table - read over the whole text, literals too) and `view_sql` (the SELECT a held-back table is answered through). Used by `db.read_only_query` |
| `redaction.py` | `mask_sensitive_text` takes out the SHAPES a secret is printed in (`password=x`, `"password":"x"` at any depth of JSON inside JSON, `PASSWORD 'x'`, `scheme://user:x@host`, `-P x`, `--key x`, `sys/x@tns`, `IDENTIFIED BY x`, an environment's `DBABRAIN_SECRET_KEY=x` or the same as a table, a private key's block); `Redactor` takes out every VALUE of the secret store, and the passphrase the process holds, as itself, in base64 and hex, and however a JSON writer escapes it (`\u0026`, `\/`, `\"`; the text's escapes are read, three times over at most) - what an answer to a model passes through; `json_text` redacts each string of an answer and the value of a field named as a secret's, so that it is still JSON - never pass its answer through the redactor again as one text. Every pattern reads a long run of characters once. No ref is let through by name |
| `pg_one_statement.py` | one statement to PostgreSQL by the protocol that takes one, so the server itself refuses a second (`execute_one_statement`) |
| `sql_reading.py` | one statement as the engine that runs it reads it - code, strings, quoted names, comments (`statement`, `plain_lines`; `ENGINES`) - whether it holds a COMMIT of its own (`commits`), which a run that is to be rolled back may not, and whether it is one SELECT (`one_select`), what `run-select` is held to: SELECT is its first word, no WITH query anywhere in it. What could be read two ways is refused, never guessed: where a server's setting decides whether a backslash escapes a quote (PostgreSQL, MySQL) the text has to pass both readings |
| `signed_intent.py` | an MCP call signed by its person's own ed25519 key: `new_key_pair`, `sign_call`, `check_call`, `opened` ([16](./16_mcp_app.md#calls-signed-by-their-person)) |
| `sql_target_logins.py` | which login a SQL target ran with before it had to name one (`state_target_logins`), for `upgrade-config` |
| `restart_events.py` | a host's or an instance's restart told as one event, for Telegram and for a page |
| `run_clock.py` | a run's end as its start plus its length on the monotonic clock, so a clock that steps back never ends a run before it began |
| `script_receipt.py` | what a backup, stop or restore script answers: one JSON object a line, each held to its declaration |
| `sla_tiers.py` | the service tiers of the SLA, and the rule that makes an unreachable minute downtime ([09](./09_sla_slo_compliance_app.md)) |
| `data_sources/ssh_auth.py` | where an SSH key lives and where an SSH password comes from |
| `data_sources/target_resolve.py` | a target named by its `server_id`, or by engine, address and port |
| `restore/onto_source.py` | a restore onto its own source instance, under new names: stated, and held |
| `restore/sql_runs_as.py` | who a SQL Server restore's SQL runs as, stated on the entry |
| `web_auth.py` | the web console's accounts: a username and a password held to their rules, password hashing, session and CSRF tokens, a level (1 - 100, refused outside it, never clamped) and the role it reaches - a name for a level, not a second permission |
| `web_proxy.py` | what the console and the reverse proxy in front of two nodes agree on - pure: `HEALTH_PATH` and its three words (`holder`, `standby`, `unknown`), `parse_proxy_address` (`web.proxy_address`: one IP address, never a name or a network) and `client_address` (the forwarded address, believed from the proxy alone and its last value only). [`12_webhost_app.md`](./12_webhost_app.md), [`11_control_app.md`](./11_control_app.md) |
| `data_files.py` | what is in `data/`, and how each file moves between the master and the worker — the list every transfer consults first. See below |
| `config_bundle.py` | what a portable configuration bundle *is* — one JSON file that carries a whole estate to a machine that has never seen this project. See below |
| `deploy_selection.py` | which files a *partial* deploy ships — the rules for `deploy --type/--file-name`, with no transport in them. See below |
| `workflow_steps.py` | one step of a Telegram conversation: what may be answered, what may be skipped, where Back goes, and the keyboard the operator sees. See below |
| `distribution.py` | what the public distribution contains and what stays behind (`is_public`, `public_package_globs`); `PUBLIC_BINARIES`, the pictures that ship although the export's text rule cannot read them, each named with where it came from; `PUBLIC_VERSION`, the released number, edited by hand |
| `packaging.py` | what to tell a reader to `pip install` when an optional driver is missing (`install_hint`) - built from the installed distribution, never spelled out; the repository and the public package were named apart until 0.29.0 |
| `version.py` | (0.24.0) `__version__`, the internal version's one source - `dbabrain/__init__.py` re-exports it; the released number is `distribution.PUBLIC_VERSION` |
| `mcp_tools.py` | (0.38.0) what the MCP server offers, and on what terms: `data/mcp_tools.json` (`parse_mcp_tools`, `state_mcp_tools`), the tools, one per object (`TOOLS`: each a choosing field and its operations - `Operation`, the command it runs, the fields it states, the names it had), the commands' request entries (`command_entries`) and each operation's own (`tool_entries`, by `operation_key` / `operation_key_of`: `<tool>` or `<tool> <value>`), an operation's hint and key (`operation_read_only`, `operation_needs_key`, from the command - `is_read_only`, `needs_key`), a field's purpose as an agent reads it (`said_to_an_agent`), the operation a call asks for (`choose`, refusing a former field, a field of another operation and `entry-remove` on a file an object tool owns), what is not offered and why (`COVERED_TOOLS`, `TERMINAL_TOOLS`, `NODE_ONLY_TOOLS`, `OFF_MCP_TOOLS`, `takes_a_secret_only`, `not_an_mcp_tool`, which answers every old name), switching off per operation (`McpSettings.offers_operation`), what a request may not state (`SECRET_KEYS`, `PASSPHRASE_FIELDS`, `ROUTE_FILLED`, `routes_stated`), and the fields of `mcp_tools.json` this version no longer reads (`RETIRED_FIELDS`: `tool_set`, refused by `parse_mcp_tools`, removed by `upgrade-config`). Also what a request names of the node's own machine (the reference's `ON_NODE` mark: a file, a program, the secret store - `node_files_named`; below the admin level a file only under `OUTPUT_FOLDERS`, `in_output_folder`, and never another server's bundle, `anothers_bundle`), and the secret files nobody moves, lists or reads (`is_secret_file`, `is_secret_folder`, `secret_files_moved`, `without_secret_files`, `holds_a_private_key`). [`16_mcp_app.md`](./16_mcp_app.md) |
| `mcp_rights.py` | (2.3) the level each MCP tool needs: the shipped `dbabrain/mcp/catalogue/mcp_tool_levels.json` held to the by-object catalogue (`parse_tool_levels` - every tool and operation exactly one level, `admin_level` stated), a node's own file, which states what it raises and nothing else (`raised_by_node`), `load_tool_levels`, and `ToolLevels.level`, which reads a former name through the tool holding its operation. [`16_mcp_app.md`](./16_mcp_app.md) |
| `node_record.py` | (2.3) this node's own record, the `dbabrain_node` block of `db_instances.json` beside the list (`parse_node_record`): its declared model, the store's and the host's records it names, its id on no record of the list. The list's readers never see it, so nothing collects it. [`16_mcp_app.md`](./16_mcp_app.md) |
| `mcp_users.py` | (2.3) the users of a node's MCP relay, held whole: the set of users and roles the node assembles from its store (`parse_mcp_users` - the reference's `mcp_users_settings` model, then every rule of the set: one user per email after `normalise_account`, a level within `admin_level`, grants naming tools and servers that exist, a grant never above its user's level, an admin tied to its account with no role or grant, `added_by` an admin; the node's record, its host and its store reached only by `server_id` and below admin only to read), the relay's fields of `mcp_tools.json` (`parse_relay_settings` - every one stated: `security_level`, the lifetimes, `local_user_id` an admin of the set or null, `unsigned_tools` and `signed_call_seconds`, `redirect_hosts`, `accepted_accounts`, `service_skid`, `notice_level`, `tools_listed` ...), `McpUsers.user_of` / `user_by_id` / `routed_accounts`, and `check_admins` (the node's linked account is the first admin). [`16_mcp_app.md`](./16_mcp_app.md) |
| `mcp_access.py` | (2.3) what a relayed call may reach: the servers a request names, read from the reference's `names_server` marks (`servers_named`, `machines_stated`; a tool naming none is checked on the node's own record, and a store tool - `read-store` - on it by name; a command the reference does not hold is `McpAccessError`, never "names nothing"), and the decision (`decide` - active, the app (stated by the call, never carried in from elsewhere since 2.3), admin, the level of the operation the call runs, a grant on each server, only reads on the node's record, host and store; a refusal names only the call), with `reachable_server_ids` and `tools_reachable` for the lists a user is shown; `on_the_node` (`OnNode`) reads what a request reaches on the node's own machine - the files, programs and secret stores the reference marks `on_node`, at every depth. [`16_mcp_app.md`](./16_mcp_app.md) |
| `mcp_tool_text.py` | `TOOL_TEXT` - each MCP tool's own description: what it does, a verb first, one line per operation, and which sibling to take instead |
| `mcp_calls.py` | (2.1) the pure half of an MCP tool call, shared by the MCP server and the AI assistant (R11, R42 - the assistant may not import the MCP app): the node's catalogue (`load_catalog`), the tools offered with their hints (`offered_tools`), a call's tool, operation and request (`resolve`: a secret, a host login or a route refused as what it is - `refuse_what_it_carries`; a field of another operation by `own_fields`, read off each operation's entry), the call held to its operation's own entry before it runs (`hold`), and a command tool run end to end with the process start handed in (`command_call`: no secret in or out, a read writes only under its output folders, the answer slimmed and the request it ran never handed back), an argument beside a command tool's `request` refused (`refuse_beside_its_request`), below the admin level no secret file hashed and no folder of nothing else listed (`refuse_a_secret_listed`, `secret_file_refusal`), and `engine_of` - the engine a statement is read by. [`16_mcp_app.md`](./16_mcp_app.md), [`07_telegram_app.md`](./07_telegram_app.md) |
| `mcp_held.py` | one MCP call held to its user, in one order, for the MCP server and the AI assistant alike: what it resolves to and names for its row (`resolved`, `resolved_names`, `sent_names`, `stated_by`), then `held_to_its_user` - `mcp_access.decide_request`, a restore entry's own servers (`entry_servers`), the node's configuration files (`node_config_paths`), the servers `check-config` is asked for (`ANSWERED_PER_SERVER`) and the target list is cut to (`targets_of`); `Gate`, the moment before the run. It runs nothing and writes no row. [`16_mcp_app.md`](./16_mcp_app.md) |
| `mcp_requests.py` | each MCP tool operation's own request, held before anything runs - pure: `request_object` / `request_fields` (its entry in `lib.models.MCP_REQUESTS`, by `lib.mcp_tools.operation_key`; one without is a `KeyError`, never a call run unchecked), `checked` (the request as the agent sent it held to that model: a field it does not declare, a wrong type, a required field left out - `McpRequestRefused`, each field by name, no value echoed, the fields it takes listed, *Nothing ran*; `findings_of`: at every depth, a key inside an object with those the object takes), and `for_its_command` (the completed request without a field the agent sent that the command's entry does not declare - the login it chose, which only the node reads). [`16_mcp_app.md`](./16_mcp_app.md) |
| `mcp_schema.py` | what an MCP tool is listed with - pure: `request_model` (a tool's request, one class made of its operations' own models - each field once, any of the types they take it as, a timeout no longer than the node's limit), `arguments_model` / `input_model` (the class a call's arguments are), and `AgentSchema`, pydantic's generator as an agent reads it: objects written where they are used, no `$ref`, title or `null`. The one builder of an `inputSchema`. [`16_mcp_app.md`](./16_mcp_app.md) |
| `mcp_answers.py` | each MCP tool operation's own answers, held before they are sent - pure: `answer_objects` (its entries in `lib.models.MCP_ANSWERS`), `tool_answers` (a tool's, once each - its `outputSchema`), `succeeded` (a `success` not false: read-store's rows carry none), `holds`, and `held` (a succeeded answer one of its own, unchanged - else a failure saying the operation ran and its answer broke, never sent unchecked). [`16_mcp_app.md`](./16_mcp_app.md) |
| `mcp_select.py` | what is run-select's alone beside its own entry: `checked_request` (its request held before the statement is checked - `RunSelectRefused`, pointing at run-sql-write), and `answer` / `answer_object` - run-sql's envelope as run-select or run-sql-write answers it (`operation` the tool, an xlsx answered as the file it wrote), the rows as data or rendered as `format` chooses, held through `lib.mcp_answers.held`. [`16_mcp_app.md`](./16_mcp_app.md) |
| `backup_scope.py` | (0.34.0) which databases a backup job takes, stated on every job: `databases` (a list) or `all_databases` - `parse_backup_databases`, `require_backup_databases`, `script_env` (the script's `MSSQL_DATABASES`), `state_backup_databases` |
| `offload.py` | (0.34.0) where a backup goes after it is written - the repository - and where a restore reads it from (`RESTORE_FROM`: `server`, `repository`): `parse_backup_offload`, `OFFLOAD_FIELDS`, `SCANNERS` |
| `repository_keys.py` | (0.37.0) the repository's age keys, one ring per `server_id`: a key encrypts only before its `encrypt_until` (`DEFAULT_KEY_DAYS` 90, `may_encrypt`, `key_for_encryption`) and decrypts after it |
| `sealed_tree.py` | (2.0.0) a worker's files sealed at rest, one `age` file for one file: `sealed/<path>.age`, a JSON header (path, SHA-256, size, mode) then the bytes, for the tree's identity and the recovery keys of `sealed/sealed_tree.json`; which paths are sealed (`in_scope`) and the refusals - a file under another name, changed bytes, a path out of the root. The command is `common.cli sealed-file` ([13](./13_common.md)). On a node naming `DBABRAIN_SEALED_TREE`: `reseal` - the write-through `json_io.atomic_write_text` calls after every write, public keys only - `reseal_folder`, `open_tree` (every file to its place, `config.json` as a link into `runtime/`) `not_in_memory` (a clear folder that is not a `tmpfs`), and `sealed_compose` - the worker's compose file rewritten to the sealed layout once, or refused ([03](./03_app_command_daemon.md#a-sealed-worker-its-files-in-memory-sealed-on-disk-200)) |
| `sla_scope.py` | (2.1.0) which databases an SLA policy that counts items counts - its `database_scope`, `user` or `all`, required on every `current_state` / `finding_inventory` policy (`parse_scope`, `needs_scope`); each engine's system databases (`SYSTEM_DATABASES`, `is_system_database` on a metric item or its last `|` part), which `user` leaves out of the count and names on a line of its own; and `state_database_scope`, `upgrade-config`'s `sla-database-scope` step writing `all` into a policy that states none ([09](./09_sla_slo_compliance_app.md)) |
| `vault_file.py` | (0.37.0) a certificate vault row as one `.vault.age` file, sealed for dbabrain and an offline recovery key - the `certificate_vault` block (`parse_settings`) |
| `html_json.py` | `json_for_html` - JSON safe inside an HTML `<script>` block, because a collected name holding `</script>` ended the block |
| `config_exec_fields.py` | which console-editable fields decide what runs, who may run it or where a stored secret goes, and which files are open and why (`EXEC_FIELDS`, `PRIVILEGE_FILES`, `OPEN_FILES`, `sensitive_changes`); `is_permission_file` - a file that says who may do what or where a secret goes, the admin's to change and to read - and `retiring_needs_admin`, whether retiring a record of a file asks for the password |

#### `data_files.py` — the list every transfer reads first

Four places in this tree answered "which files are configuration", and none of them was the whole
answer: `config_catalog.json` (what syncs into the store), `NOT_SYNCED` in a *test file* (what
deliberately does not), `REQUIRED_IN_BUNDLE` in `control.deploy` (what a bundle must carry), and —
the one that cost something — `sftp.listdir` in `control.worker_data`, which is not a list at all.

`data/data_files.json` is now the one that decides, and the rule it states is: **a file that is not
in the manifest does not travel, in either direction.** The full table of `transfer` values, and
the defect that made it necessary, are in
[`docs/11_control_app.md`](./11_control_app.md#datadata_filesjson--the-list-every-transfer-reads-first).

What belongs here rather than in `control`: the parsing and the queries — `pushed_names`,
`pullable_names`, `local_only_names`, `required_in_bundle` — because they are a function of the
manifest and nothing else. What stays in `control.worker_data`: the merge *rules*, which key
identifies a record and which leaves the worker owns, beside the code that applies them. The
manifest holds only the decision that a file merges at all, and `tests/control/test_data_files_manifest.py`
fails if the two ever describe different sets.

Refused, never defaulted. The default anybody reaches for on a malformed manifest is "do not move
it", and that reads as a working deploy that quietly ships less — which is the failure this module
exists to make impossible.

#### `workflow_steps.py` — Back is a transition, not a string comparison

The Telegram bot walks a command's steps one reply at a time. Which step comes next, whether this
one may be skipped, and what the operator is shown are decided here, over the step definition and
the answers so far — no store, no network, and nothing of Telegram beyond the shape of a keyboard
object.

The alternative was `if message.text == "back"` inside each command's handler, which is how a
workflow acquires as many meanings of Back as it has commands. Three rules are worth reading in
the module itself, because each of them was a bug waiting in the obvious implementation:

- **Back walks the ask history, never `position - 1`.** With `ask_when` branching some positions
  are never asked; counting backwards re-asks a question the run excluded and then treats its
  answer as meaningful.
- **`clear_unreachable_answers`** blanks the answers of steps the current branch no longer
  reaches. Answer `password`, type one, go Back, choose `key_file` — without this the abandoned
  password still reaches the CLI, while the visible flow says it was discarded.
- **An optional step is asked only when it says `allow_skip: true`.** Optional parameters have
  never been prompted for, which is exactly why a Skip button could not exist; making them all
  prompt would have started interrogating people about arguments they left out on purpose.

`dbabrain/telegram/command_conversation.py` supplies what this cannot: the store writes, the queued
prompt, and the trail row in `telegram_workflow_steps`.

#### `deploy_selection.py` — what a partial deploy is allowed to carry

`control.deploy` grew a fast path: `deploy --type config --file-name sql_targets.json` uploads
that one file and stops. It is not a smaller deploy — it builds no image and restarts nothing —
because on the worker `data/` and `assets/` are bind mounts, the scheduler re-reads
`app_commands.json` on every scan, and every app command is a fresh process. The file is live on
its next run.

The rules for *which* files may be named live here, apart from the SFTP that moves them, so they
can be read and tested without a worker:

- `--type` is either `config` (the catalogued `data/*.json`, read from the manifest above) or a
  directory under `PUSHABLE_DIRS` — `assets`, `assets/tasks`, `data/ssh_keys`. Backslashes are
  normalised, so the PowerShell spelling `assets\tasks` is the same type.
- `--file-name` is a filename, a path under the type, or a glob; it may be repeated.
- A `transfer: local` file is refused **by name**, saying it is master-only — not reported as
  missing, because the operator spelled it correctly.
- **A name that matches nothing is an error.** Pushing the empty set and printing success is the
  failure `config_sync` grew `unknown_files` to prevent; a typo must not read as a completed
  deploy.
- `database-inventory.json` lands at `data/` **and** `runtime/reports/`, exactly as a bundle
  writes it — half of it would leave the worker rendering the other copy with nothing missing.

Nothing is pruned. `control.deploy.superseded_dirs` can retire a directory only because a bundle
is the whole picture; a push is a statement about the files it names and about nothing else.

#### `config_bundle.py` — one estate, one file

The sentence it exists for is the acceptance test: on a machine that has never seen this project,
`pip install dbabrain` then `dbabrain import-data <bundle>` leaves the tool running **identically**
to the machine the bundle came from. `dbabrain export-data` writes the file.

**The file list is derived, never enumerated here.** `data/config_catalog.json` is already the
allow-list that decides what counts as configuration — `dbabrain.db.config_sync` reads the same file
to decide what may enter the runtime store — so this module walks it. A config file added next
month and catalogued crosses with no edit here, and one the catalog does not name does not cross.
That is what keeps `database-inventory.json` (generated output, rebuilt on the new host against
its own estate) and `sre_test_config.json` (a fixture) out of a bundle that "copy the data folder"
would have taken.

Five roles cross, and the role is what `--no-secrets` / `--no-assets` filter on:

| Role | What |
| --- | --- |
| `tool_config` | `config.json`. Every path in it is relative to the tool root by design, so a copied root stays self-consistent and nothing is rewritten on arrival |
| `config_catalog` | `data/config_catalog.json` itself — it is not listed among its own `config_sources`, so walking the catalog cannot pick it up |
| `config_source` | the catalogued `data/*.json` |
| `secret_store` | `data/encrypted_secret_text.json`, as **ciphertext**. The passphrase is not in the file and there is no field for it to hide in: the importing machine sets `DBABRAIN_SECRET_KEY` |
| `estate_asset` | `assets/**` and `data/ssh_keys/**` — config names these by path, so config without them points at nothing |

Two rules the format exists to enforce, both of them about a file that arrived from somewhere
else:

1. **Every entry carries a checksum and the whole bundle is verified before anything is
   written.** A truncated transfer leaves the target untouched. Half-applying one produces a tree
   that is neither the old estate nor the new one, which is worse than either.
2. **A path inside a bundle is data, not an instruction.** `_safe_relative` refuses absolutes,
   drive letters, UNC roots and `..`. Writing wherever a received file asks to be written is the
   archive-extraction defect, and a bundle is an archive.

Import also refuses, whole-bundle, to replace a file that already exists with different content
unless `--force`: the machine being imported into may already be somebody's working install, and
its `db_instances.json` may be the only copy. A file that already matches is *identical*, not a
conflict — which is what lets an interrupted import be finished by running it again.

A `json` entry carries the **parsed document** rather than the source bytes, so a bundle stays
readable and two estates can be diffed by a person. Byte fidelity is then bought back - re-emitting the
canonical form would put a whole-file diff of every file in the next commit anybody made. Two things
restore it:

- `layout` records how the source file was written — indent, line ending, trailing newline, BOM,
  and whether it was escaped to ASCII — and the entry is re-emitted through it. It is validated
  like every other field on the way in: an indent of a million is a way to turn a four-line config
  into gigabytes on the importing machine, and a `newline` of arbitrary text rewrites the
  document's own separators.
- `verbatim` carries the source text for a file no layout describes (one hand-formatted, with each
  collection on a single line inside an indented array, which `json.dumps` emits at no setting).
  `verbatim` is what lands, and it is required to parse to the same document as `content`, so the
  readable half stays a faithful summary of the written half rather than a claim about it.

**A bundle is a credential.** It names hosts, accounts and chat ids and carries ciphertext. It
must never be committed; `.gitignore` refuses the names `export-data` suggests.

#### `inventory_render.py` — `EXCLUDE_IP_PREFIXES` is empty on purpose

A prefix written into the rendering library drops every server in that range from every inventory
page, and nothing on the page says so — a reader counting servers gets a wrong number with no way
to notice.

Hiding a machine is a statement about *an* estate, which makes it configuration. The library's
default is to hide nothing, the list arrives as an argument (`exclude_ip_prefixes`), and the
apps read it from `reports_config.json` through
`dbabrain.lib.data_sources.inventory_exclude_ip_prefixes()`. The reader lives in `data_sources`,
the one reader of `data/`, rather than here for the usual reason: `inventory_render` is only ever a
function of its arguments.

`tests/lib/test_inventory_exclude_ip_prefixes.py` pins both halves — the library shows everything
unless told, and an absent config key stays an empty filter rather than becoming an accidental
one.

### `paths.py`

`TOOL_ROOT`, `REPO_ROOT` and `DEFAULT_DATA_DIR`, stated once instead of `parents[2]` written out
file by file at four different depths.

**The package's own location is not the answer.** It used to be:

```python
TOOL_ROOT = Path(__file__).resolve().parents[2]
```

which is right in a dev checkout and right in the container, because the package sits beside
`data/` in both. It is wrong for an installed copy: a wheel built from this tree and installed
into a clean virtualenv resolved its data directory to `site-packages/data`, a path that does not
exist and never will. The tool imported cleanly and could not have found one config file.

So the answer has an order, and the package's location is the last entry in it:

| | Source | |
| :---: | --- | --- |
| 1 | `DBABRAIN_HOME` | what the operator stated. A value pointing at a directory that does not exist **raises** — falling through would swallow a typo and then read a different estate's configuration |
| 2 | the working directory | only if it carries a `ROOT_MARKERS` entry (`data/` or `config.json`). Any directory would otherwise be accepted, inventing an answer for a user who said nothing |
| 3 | `PACKAGE_ROOT` | the fallback that keeps the checkout and the container working unchanged |

`DBABRAIN_DATA_DIR` points the data folder somewhere of its own, because once the tool is installed
the two move independently: the code goes where pip puts it, the configuration stays where the
operator keeps configuration.

**Shipped assets follow a different rule, because two owners share one vocabulary.** Metric
collectors and the backup, restore and host scripts implement shipped capabilities — the same for
everyone, and an install that cannot find them is not an install. `tasks/` and
`sql_telegram_commands/` are written per operator and per server, and the deploy mirrors the
worker's copy of `tasks/` back to the master. So `asset_candidates()` asks twice in a stated order
— **the operator's `assets/<kind>/`, then the package directory that owns that kind** — and
`asset_dir()` returns the first that exists. That order is what lets an operator fix a query for
their own environment without forking, and when neither exists the *operator's* path is reported,
so "not found" names a directory they can create.

`BUILTIN_ASSET_ROOTS` is where the two vocabularies meet, and it is the reason no configuration
file changes when the shipped files live inside the package:

| Configuration says | The files live in |
| --- | --- |
| `assets/metrics/...` | `dbabrain/metrics/collectors/` |
| `assets/backup/...` | `dbabrain/common/backup_scripts/` |
| `assets/restore/...` | `dbabrain/common/restore_scripts/` |
| `assets/host/...` | `dbabrain/sre/host_config/` |

The right-hand column is derived from this module's own location, and legitimately: a built-in
asset follows the code, the way configuration follows the operator. `OPERATOR_ASSET_KINDS` names
the kinds with no built-in half at all — `tasks`, `sql_telegram_commands` — so a miss there returns
only the operator's path rather than offering one inside `site-packages` that can never exist.

Until that move the shipped half sat in a second directory *also* called `assets`, inside the
package. One name for two owners cost three defects in two days, so the shipped files now live
with the component that runs them and `BUILTIN_ASSET_ROOTS` carries the translation. The lookup
that reads it is unchanged; only the right-hand column moved.

`resolve_tool_path()` is the same rule for a path *a config gave*: configuration names a shipped
script the way an operator sees the tree (`"assets/backup/sqlserver/mssql_backup_database.sh"`),
and it should not have to know where the installer put it. Operator tree first, package second, so
a local override of a shipped script still wins.

**It resolves per file, and `asset_dir()` per directory — the difference is not cosmetic.** A
directory-granular answer means an operator who creates `assets/metrics/` to add one query hides
every shipped one, which is exactly what happened: the metric catalogue joined all 189 variants
onto a single chosen root and refused to start. Anything that names individual files goes through
`resolve_tool_path()`; `asset_dir()` is for the callers that genuinely want a directory.

`tests/lib/test_asset_lookup.py` holds the order down, and its last test refuses any module that
spells an `assets/` path out for itself.

`resolve_tool_root()` and `resolve_data_dir()` take the environment, the working directory and the
package location as **arguments**, defaulting to the real ones. That is what lets
`tests/lib/test_tool_root_resolution.py` describe the rule without building a wheel — the original
failure was found by building one, and finding the next should not require it.

`TOOL_ROOT` and `DEFAULT_DATA_DIR` remain module-level values, resolved once at import. They
deliberately do not raise when nothing is stated and nothing is found: an unimportable package is
a worse failure than a missing config file, and the config loader is where a missing file gets an
error naming it.

#### `record_form.py`

`flatten(record)` -> the rows the web console draws; `rebuild(submitted)` -> the record again. It
is here rather than in `webhost/` because it is a pure function of its argument and because the
property it exists for has to be testable without a browser:

```
rebuild(flatten(record)) == record
```

Every leaf of the record becomes a field carrying the JSON type it came from, so nothing is
dropped and nothing changes type — the two ways a generated form quietly corrupts config. See
`docs/12_webhost_app.md` for what it looks like and `tests/db/test_record_form.py` for the check
against every record in `data/`.

#### `web_auth.py`

Password encoding, verification and session-token generation for the web console
(`docs/12_webhost_app.md`). It belongs here and not in `webhost/` for the usual reason: it is a
pure function of its arguments, it opens nothing, and there must be exactly one answer to "is this
the right password" no matter who is asking — the HTTP layer, the store, or a CLI creating an
account.

It imports `PBKDF2_ITERATIONS` and the salt length **from `secret_text.py`** rather than spelling
them again. dbabrain has one KDF setting; two copies would agree today and diverge the first time
one of them is raised, leaving passwords hashed at the old cost with nothing to say so.

The cost is read from the module attribute at call time, which makes that constant a single
switch — and lets a test run the KDF at its floor instead of spending its whole runtime proving
arithmetic.

### `lib/restore/`

One of the two subpackages (the other is `data_sources/`, the data-folder reader): `moment.py` - a point in time read into the server's clock, for the restore
steps, the backup listings and the workflow alike - and `copy_mode.py`, the three words
for how a backup's files cross between two hosts (`auto`, `cat`, `sftp` - `copy-files`' transfer;
`tar` is refused by name, its stream is gone), read by the restore entry;
`TRANSFERS` there is the one list of `copy-files`' two transfers, read by `common.filecopy` and by the
offload's `offload_transfer` (a step down in how is reported, and can be pinned).
`kind.py` is which of the two kinds a restore entry is - `is_script_restore`,
`SCRIPT_RESTORE_DB_TYPES`: script-driven, or the share-driven SQL Server flow;
`backup_restore.config` still exports the names. `windows.py` is a restore onto SQL Server running natively on
Windows: a staging drive path in its three forms (stated with forward slashes, as SFTP names it -
`/C:/...` - and as SQL Server does, with backslashes), and what such a target refuses by name -
another engine, a container, a host reached by neither SSH nor WinRM, a copy from the server over WinRM
(WinRM restores from the repository only), a staging that is not a drive path - read by the
app before anything is copied and by `common` before a host is reached. `oracle_chain.py` is which
RMAN pieces an Oracle restore from the repository copies, chosen from the chains recorded at backup time
(`runs_from_rows`, `choose`; `ChainNotRecorded` when none is - never the whole folder), and the one dump an
`imp` restore copies (`choose_export`).

`position_chain.py` is the choice of a restore's files **by position** - LSN or SCN, never a name or a
time - for PostgreSQL, Oracle and SQL Server, from the catalog's chain coordinates:

- **PostgreSQL**: the newest full by its start LSN that had ended by the moment, its incrementals joined by
  `INCREMENTAL FROM LSN`, the WAL walked segment by segment from the last base's start, with every timeline
  history file.
- **Oracle**: the newest level 0 by checkpoint SCN, its level 1s joined by incremental SCN, the archivelog sets
  walked from the last checkpoint, and the controlfile / spfile pieces of one run - the newest of the chain that
  had ended by the point; a run whose pieces are not all held is refused by name.
- **SQL Server**: per database the full with the newest checkpoint LSN ended by the moment, the differential
  naming it, the logs walked by LSN to the first that ended at or after the moment; each path is the file's
  recorded host path under the entry's backup folder. `chain_coordinates.holds` does not take a log whose last
  LSN is the point, and `walk` passes over a log that begins and ends at one LSN: SQL Server refuses both as
  too early.

The logs stop at the first one copied by a sweep whose previous sweep had begun after the moment - an end that
errs later, never earlier. **Only a backup with its position counts**: one without is left out of the chain and
named in what the plan says (`catalog-chain-coordinates` fills it), a log with no range is never walked by its
time, and none placed at all is `ChainNotPlaced`. A hole, a log that is not valid or nothing to start from is
`ChainRefused`; so is a moment outside the range the valid backups restore to (`Chosen.window`, said in every
plan). A file the scrub found damaged is never taken, and the plan or the refusal names it.

**One choice, one line per database**: `Chosen.lines` holds a `Line` per database - one for a PostgreSQL cluster
or an Oracle database, one per SQL Server database - its `files` (`LineFile`: path, name, kind, first / last /
checkpoint / differential-base position, UTC end) in the order they apply, `stop` (whether the last carries
STOPAT / the recovery target / UNTIL TIME: only when it ends past the moment), `still` (logs ending at the
chain's end), `beside` (timeline history files; the RMAN run's controlfile and spfile), `left_out` (what the
choice passed over and why) and `after(file)` - the rest of the line after one of its files, where a resumed run
goes on. `Chosen.line_of(database)` reads one. The copy takes these files and every planner applies the line
(`backup_restore.restore_by_id._chosen`); none chooses again. `damage(file_ids, rows, runs)` is what the loss of
a damaged file breaks (`Damage`: the window no restore reaches, or why its chain is whole without it) - the one
reading the restore's plan and the server and fleet pages take. `choose`, `choose_postgresql`, `choose_oracle`,
`choose_sqlserver`, `missing`; `Chosen`, `Line`, `LineFile`.

Held to the same purity rule as the flat modules.

---

## `response.py` — the shape everything answers in

Every command in the `common` and `db` CLIs returns the same envelope, built here:

```json
{
  "success":   true,
  "operation": "run-sql",
  "message":   "2 row(s) from ACME-192-0-2-111.master",
  "error":     null,
  "error_kind": null,
  "data":      { },
  "metrics":   { }
}
```

`ok()` and `fail()` build it; `emit()` prints it and returns the exit code, which is a **summary of
the response**, not a second channel. Every command answers this way.

Two details that look like bugs and are not:

* `emit()` prints with `indent=1`. Compact JSON turned Telegram emergency replies — which forward
  a command's stdout verbatim — into one unreadable line.
* Commands still emit `txt` / `csv` / `xml` / `xlsx` / `raw` **when the request asks for it**. The
  renderer is chosen inside the request object, so this is the JSON-object contract working, not an
  exception to it.

## `common_cli.py` — two readers, and only two

The readers are `dbabrain.transport.common_cli`'s ([`15_transport.md`](./15_transport.md)), built on this
module's `build_command` and `read_answer`:

```python
common_cli.run(command, request, *, timeout_seconds=None, stream_stderr=False)                 # raises on failure
common_cli.run_allowing_failure(command, request, *, timeout_seconds=None, stream_stderr=False) # -> (success, data, error)
common_cli.spawn(command, request, *, module=DEFAULT_MODULE, timeout_seconds=None, stream_stderr=False)
```

`stream_stderr=True` (0.23.0) lets the child's stderr through as it is written instead of capturing
it: `create-db-docker` runs for minutes - an Oracle first start creates the database - and the
person watching `sre.cli`, or the Telegram chat relaying it, saw nothing until the end once that
work moved into `common`. stdout is still the answer, and still captured.

`spawn` carries a `module` parameter so a caller can reach the `db` CLI through the same transport
instead of keeping its own subprocess copy. (`db/queue_message.py` did until 0.25.0; it writes the
row in-process now, because `db` does not import `transport` - R39.)

There was briefly a third reader, `run_ok`, for the old `{"ok": …}` shape. It was **deleted** when
the last command moved to the envelope — one response shape means one pair of readers, and a third
would immediately start growing its own answer for a command that printed nothing. The deadline
`run_ok` carried moved onto both survivors, so a caller states the wait it is actually doing (the
instance-metadata replay asks for 1,800 s).

---

## `target_profile.py` — which tool, and who decided

It closes a gap: every entry point in `common` knew the engine and the OS *family*, and none of them knew
a **version**, on an estate holding Oracle 8.1.7 next to Oracle 23 and Windows Server 2003 next to
2025. `run-sql` handed an 8i target to python-oracledb, which speaks 12.1 and newer, and failed
with `DPY-3010` — a driver code naming neither the cause nor the fix.

Meanwhile the rule that answers it already existed, in production and tested, inside
`metrics/collector.py`: pick the variant whose `min_major_version`/`max_major_version` window
contains this target. One app could select by version and nothing else
could — the definition of a rule in the wrong layer. It now lives here and `metrics` imports it.

### The three vocabularies, kept apart

| Field | Question | Values |
| --- | --- | --- |
| `platform` | which OS family, so which shell | `windows` / `linux` |
| `os_major` / `os_minor` | how old, so which cmdlets exist | NT version — `5.2` = Server 2003, `6.2` = 2012, `10.0` = 2016+ |
| `runtime` | what the command runs *inside* | `host` / `docker` / `k8s` |

`hostcmd.Host.runtime` collapses the first and the third into one field, which is why `run-cmd`
cannot target a container while `backup-database` can. `hostcmd_runtime()` translates at the
boundary so the profile stays precise and the existing callers keep the string they parse.

### Precedence, in one place

> explicit request → per-target config → profile rule → engine default

`TargetProfile.merge()` applies it for facts and every `select_*` reports it as `chosen_by` for
tools. The caller is looking at the server; `db_instances.json` is a file somebody typed. A merged
profile carries a `sources` map naming which side supplied each field, so an answer can be
attributed without reopening the inventory.

### What it will and will not refuse

**Unknown is never a guess and never a refusal.** Half the inventory has no `major_version`, so a
rule that behaved differently on an unknown version would have changed production behaviour the day
it shipped. Every function here falls back to the behaviour without it when a fact is missing;
what it refuses is what is *known* to be impossible:

* Oracle below 12.1 with thin-mode `oracledb` — raises with both ways out named (the bridge, or
  `oracle_client_mode: "thick"`).
* `select_powershell_dialect` reports `cim` vs `wmi` (PowerShell 3.0 arrived with NT 6.2) and
  `windows_management_transport_available` is False for NT 5.x — the predicate that should
  eventually replace the nine hand-listed `OS_*` codes on `ACME-192-0-2-235` / `-236`.
* SQL Server driver selection is **advisory**: it names the choice and leaves the existing
  ODBC → pymssql fallback alone. That fallback reaches the 2008 R2 servers by catching a TLS error
  string rather than by knowing the target is old — an accident that works, and re-ordering the
  driver chain under live instances needs its own change with its own verification.

---

## `connection_spec.py` — the request that needs no inventory

The SQL counterpart of `common/backup/spec.py` (*"everything a backup run needs, stated in the
request rather than looked up"*).

`run-sql` had one door until 0.24.0: name a `target`, and the resolver read `db_instances.json` for
the host and `users.json` for the login. It made two things impossible — reaching a machine that is
in no inventory, and running without inheriting two file reads the caller may not want.

A request carries a `connection` block, and **nothing is read**. Since 0.24.0 it is the only door
(rules R09): a request naming only a `server_id` is refused (`sql_run.NO_CONNECTION`), and the app
that holds the `server_id` states the login from its own `data/` (`data_sources.request_fill`):

```json
{"connection": {"db_type": "sqlserver", "host": "192.0.2.5", "port": 1433,
                "username": "monitor", "password": "…", "major_version": 16,
                "label": "lab-mssql"},
 "sql_text": "SELECT 1"}
```

Three fields are required because no default can invent them — **which engine, which machine,
which login**. The version rides in the same block, so a request that is self-contained about the
connection is self-contained about the *tool* as well.

The block takes a `password` or a `password_ref`. `common` resolves no ref - it reads no secret store
and no environment (R09: a ref read from the environment sent the node's passphrase, as a
login password, to the host a request named) - so the app that calls resolves the ref from its own
store and sends `password`.

`to_resolved()` returns the resolved dict `connect_target`, the legacy-bridge branch and the answer
builder read - the same shape the inventory lookup returned before it went, so none of them grew a
second code path.

---

## Where this layer does not meet its own bar yet

Recorded here rather than left to be rediscovered. Neither is a rule violation — the guard passes —
but both are gaps against the house style.

* **Five modules have no module docstring:** `config.py`, `data_sources/metric_targets.py`,
  `event_policy.py`, `policy_engine.py`, `target_flags.py`. `policy_engine` (365 lines) is among the
  most load-bearing in the package. The convention is that a module
  docstring says *why the behaviour matters*.
* **`secret_text.py` sits alongside the value modules** and is the only one whose subject is
  material rather than a rule. It is pure by the guard's definition, but a reader scanning the
  index will not expect encryption here.

---

## See also

* [`13_common.md`](./13_common.md) — the operations layer and its CLI contract.
* [`architecture.md`](./architecture.md) — the sixteen components and how a request crosses them.
