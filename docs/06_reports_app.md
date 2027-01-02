# Reports App

## Purpose

> **Needs the node's registration certificate.** Reports - scheduled, by hand and by the bot - start only on a node holding its registration certificate, whatever dbabrain key the node holds; its admin runs `dbabrain mcp register` once the node is linked, and again before each certificate's term ends, 14 days at most ([16](./16_mcp_app.md#the-certificate-opens-the-premium-features)). Without one the scheduler does not start them and a run by hand says how to get one and exits 0 -
the instant alerts (`rp_metric_hourly_warning`, `rp_metric_hourly_critical`) included: they are reports, and wait for the certificate with the rest. Once the certificate expires, is revoked or superseded, or dbabrain.dev has not confirmed it within the contact window the certificate carries (dbabrain.dev's, signed into it), new work stops (exit 3, no grace) - the pages already published stay. [03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23) has the gate.

The Reports App builds manual or scheduled reports from collected metric data and queues report messages for delivery through Telegram.

## Package / Files

- `dbabrain/reports/` - `server-metrics.html` is built by `server_report.py` (the payload, the page, the publish) over four layers: `server_series.py` (the catalog, the servers' series, freshness - imports nothing else of the page), `server_health.py` (areas, problems, timeline, health), `server_sections.py` (linked servers, volumes, capacity, Query Store, databases, jobs, access), `server_files.py` (the physical files), `server_tables.py` (the lists `reports_config.json` names) and `server_oracle.py` (tablespaces and the Oracle sections). `server_report` re-exports every name, so `server_report.build_volumes` and the other names below resolve; the catalog's caches are `server_series`'s. `restores_table.py` draws the *Restores* table that `restore.html` and each server's page both show. In the verdict's card, a *Clock* fact beside Critical / Warning / Series (`server_report.build_clock`): the newest INSTANCE_CLOCK offset (SQL) and OS_CLOCK offset (the host's OS) against the reference, each
with its uncertainty, the zone, and OS_TIME_SYNC, coloured by the worst of their statuses; the reference, NTP, read time and each collector's words on hover
- `data/reports_config.json`
- the runtime store declared in `data/store_config.json` (PostgreSQL or SQLite, whichever it names)

## Index usage report (`rp_index_usage_by_server`) — one per server_id

`MAINTENANCE_INDEX_USAGE` emits one row per index, around 29,000 for a single large database. That
volume fits nowhere else, so it gets its own report:

| Destination | What it carries | Why |
| --- | --- | --- |
| hourly warning/critical | **nothing** | `report_policy.collect_only` — maintenance work is not an alert |
| per-server chart series | the aggregate, and its alerts as findings | `report_policy.chart_summary_only` — there is no time series in "never read" |
| inventory summary | the counts | *how much* dead weight exists |
| **this report** | the indexes themselves | *which* indexes, and what to do about each |

**The menu opens `index-usage.html`, the list of these pages** (`write_index_list`), written by a whole pass before
them: each server with when it was read, how far its counters reach, its drop candidates, disabled and fragmented indexes -
and, apart, the pages the pass did not write, with when they were last written. Until then it opened one server's page, the
first by name, and that server's index metric had stopped twelve days before. Each page says how long ago it was read by its
reader's clock, since nobody writes the page of a server that is not collected.

**On a short sample there is no count of what to drop.** The collector says when its counters do not reach back far enough
(`SHORT SAMPLE ... until 7 days of uptime`; how far is `sql_settings` `trusted_min_hours` of `MAINTENANCE_INDEX_USAGE` in
`metric_definitions.json`, 168 where it states none - a system with a month-end close states 840) and the page repeats it: *unused*, *cold*
and *droppable* print `-` with the sample's length, and an index nobody read says *wait*. The page had a limit of its own.

**What is not read is named, and heaps have a table** (2.11). *Not read* stands before the lists: each database, or heap, that a metric could not read, what was asked of it and
why. *Heaps to rebuild* lists the tables without a clustered index whose forwarded records are over 10 % or whose pages, over 100 MB of them, are less than 70 % full: size, rows,
forwarded, how full (`MAINTENANCE_HEAP_FRAGMENTATION`). Neither of the other lists can have them.

**The server page's file list shows the fulls beside the logs** (`backup_catalog_sections.load_server_files`, 2.11): `table_rows.catalog_files` rows, the fulls and
differentials first and the logs in the room they leave, a fifth of it at least, with how many of how many of each. It was the newest 500 of all, which were logs alone. *Capacity
forecast* reads `OS_DISK_USAGE` on a host without SQL Server; the verdict's clock says by how much it was set in the last day.

**One stored report a reading**: the pages are rebuilt every pass and the metric runs once a night, so a row of
`reports` is written when the server's index, fragmentation or heap reading is a new one.

**On Oracle the same page is an inventory, not a usage report, and it says so in its own title.**
Oracle records no per-index seek/scan counters unless every index is individually placed into
`ALTER INDEX ... MONITORING USAGE` — a change to the database, not to the monitor. So Oracle has
its own metric (`INDEX_INVENTORY`) and its own renderer
(`index_report._format_oracle_index_report`), and the page carries no usage columns and **no drop
candidates**: filing Oracle rows under the usage metric would render several hundred zero-seek
indexes that look unused and are not, which is the reading that gets an index dropped and a report
query broken the following month. What it does carry is what Oracle states on its own — what
exists, its size, whether it is still UNUSABLE, and how old its statistics are, with "never
analyzed" listed separately from "stale" because on 8i the first means the optimizer is costing
that object from defaults.

**PostgreSQL shares the SQL Server page rather than getting its own.** It is the one engine whose
catalog answers the question properly: `pg_stat_user_indexes.idx_scan` is a real per-index read
counter, and from PG 16 `last_idx_scan` says *when* it was last read — which SQL Server cannot
tell you at all. Its SQL (`dbabrain/metrics/collectors/postgresql/072_postgresql_index_usage.sql`) emits the
same field names, so the parser and renderer are shared; only the engine-specific words differ,
and each of those is a way to print an instruction that does not work:

| | SQL Server | PostgreSQL |
| --- | --- | --- |
| Drop rule excludes | `type_desc <> NONCLUSTERED` (the clustered index *is* the table) | nothing for that reason — there is no clustered index |
| `type_desc` | `CLUSTERED` / `NONCLUSTERED` | the access method: `btree`, `gin`, `brin` |
| `is_disabled` carries | a disabled index | an **INVALID** one: the planner ignores it, every write still maintains it |
| Fix for that | `ALTER INDEX … REBUILD` | **DROP and re-create** — PostgreSQL has no REBUILD |
| Constraint-backed index | `DROP INDEX` works | `DROP INDEX` **fails**; the constraint owns it, so `DROP CONSTRAINT` |
| Counters reset on restart | **yes** — hence the short-sample warnings | **no**; they run to `pg_stat_reset()`, and `stats_reset` says when |

Keying the drop rule on the literal `NONCLUSTERED` is what made this worth a test rather than a
line of code: on PostgreSQL it matches nothing, so the page reported `droppable: 22` in its totals
and listed none of them.

**Scope is every database on the target.** PostgreSQL cannot read another database's catalog from
one connection, so the variant is declared `per_database` and the collector runs the SQL once per
database (see [`04_metrics_engine.md`](04_metrics_engine.md)). Every summary row still names the
database it covered, because the rows arrive interleaved from several connections.

The SQL therefore emits **no cluster-wide summary row** — running per database, it would be
written once per database under the same `metric_item`, and this parser keeps whichever arrived
last. `_fill_totals_from_databases` builds the server totals
by adding the per-database summaries instead, and only where the engine emitted none of its own —
SQL Server's is authoritative and must not be doubled by adding its per-database rows on top.

Published by **`inventory-workflow --beauty 1`**, the same step that writes
`database-inventory.html` and `server-metrics.html`. All three are pages that land in the directory
the webhost serves, so they share one schedule: the report **`rp_inventory_health`** in
`reports_config.json`, built by `run-scheduled` like the metrics and backup reports. It briefly had a
scheduled command of its own; that meant two commands reading the same store on two clocks to write
into the same directory, which can only disagree about how fresh "the reports" are. The inventory
itself was one too - the app command `APP-REPORTS-INVENTORY-WORKFLOW` - until 0.22.0, for the same
reason moved into the reports app. It builds files and sends nothing, so its run is recorded as
`built` (or `failed`, with the reason) and `repeat_interval` counts from it; a failure never stops
the other reports of the pass. `metric_max_age_seconds` is the workflow's `--days`, in seconds,
rounded up to whole days. `APP-REPORTS-CREATE`'s timeout is the budget for the whole pass, the
inventory included.

The standalone command remains for ad-hoc use — one server, or a different window:

```bash
python -m dbabrain.reports.cli --config config.json index-usage-report [--days 3] [--limit 25] [--server-id ...]
```

Rendered as tables, one recommended action **per row** — the right action differs inside a section,
so a section-level heading cannot carry it.

Two rules decide what is listed:

- **Never recommend dropping something that enforces a rule.** A primary key, a unique constraint
  and the clustered index can show zero seeks for years and still be doing their job. They are
  counted, and alerted on when disabled, but never offered as drop candidates. `droppable` is
  therefore much smaller than `cold` — on one instance, 67 against 511.
- **A disabled CLUSTERED index is an incident.** The table is unreadable until it is rebuilt, so the
  whole report is raised to `critical` for that server and the finding is listed first.

**The published page lists every index, uncapped**, including the healthy ones — a reader asking
"is THIS index used?" needs the index they came to look up, not only the problems. Each row carries
its own recommended action, `KEEP — primary key` as readily as `review, then DROP`.

The **stored** copy of the report keeps `--limit`, because that one is a database row that also
feeds Telegram, where a 29k-row body is neither storable nor sendable. Two renderings, one source.

### Running it by hand

The reports CLI accepts `--key` / `--key-base64`, like every other dbabrain CLI. Without them a
manual run could not open the encrypted store: the daemon forwards `DBABRAIN_SECRET_KEY` to the
children it starts, but `docker exec` does not inherit it, so forcing a report by hand was
impossible.

```bash
python -m dbabrain.reports.cli --key-base64 "<b64>" --config config.json index-usage-report
python -m dbabrain.reports.cli --key-base64 "<b64>" --config config.json inventory-workflow --days 7 --beauty 1
```

### Where to read it

Each run publishes an HTML copy into `<runtime>/reports`, which is the directory the webhost already
serves, so the report has a URL rather than only a store row. A signed-in account below the console's `min_level_view` is
refused ([12](./12_webhost_app.md)):

```
http://192.0.2.249:8080/report_dba/index-usage_<slug>.html
```

Every report carries two links at the top — the server's metrics dashboard, and the fleet inventory:

```
Server dashboard: http://192.0.2.249:8080/report_dba/server-metrics.html?server=acme-192-0-2-248
Fleet inventory:  http://192.0.2.249:8080/report_dba/database-inventory.html
```

Both point away from the page, sideways and up. A "This report:" line used to sit here pointing at
the page the reader already had open; what was actually missing was the way back to the fleet.

The dashboard link is built with `server_report.page_href`, the same helper that publishes the page,
so the slug cannot drift from the one the page was published under. The inventory link uses the
stable `database-inventory.html` name the webhost serves (`--latest`), not the run's stamped file.
The base URL lives in `data/reports_config.json` as `report_base_url` — host, port and mount are
deployment facts, and a moved webhost would otherwise publish dead links. **There is no built-in
default. Unset is the ordinary case**, because the base URL is derived from `config.json`'s worker host rather than typed; with nothing derivable
either, the HTML pages carry relative hrefs — correct, because they are served from that same
webhost — and the Telegram messages leave the link out entirely, because a chat client cannot
follow a relative href and a link that 404s is worse than no link.

**`reports use-base-url` sets it**, and it is the third command of its shape after
`db use-store` and `telegram use-bot`. All three exist because the file they write is *catalogued
configuration*: it travels inside a config bundle, so `import-data` hands a machine the source's
identity, and a node built from a copy publishes links to the machine it was cloned from
(`self-status` says so).

```bash
dbabrain reports use-base-url http://192.0.2.10:8080/report_dba/   # what to publish
dbabrain reports use-base-url --this-node                          # this node's own ip, port, mount
dbabrain reports use-base-url --clear                              # back to the derived answer
```

A URL without a scheme is refused: a browser reads `192.0.2.10:8080/report_dba/` as a relative path
and every published link 404s. `--this-node` is refused inside a container, where the address the
node can see is on the private pool and nobody outside reaches it — v0.4.0 shipped one of those as
a clickable link.

`--this-node` learns the address by running `python -m dbabrain.common.cli self-status`, whose `data`
carries this installation's `host.ip` and `runtime` — not by importing `dbabrain.common.self_status`,
which is the rule `tests/tree/test_app_common_imports.py` holds every app to. Only that one form pays for
the subprocess: a URL and `--clear` need no address and do not spawn it. When `self-status` cannot
answer, the command **refuses** rather than guessing — writing `report_base_url` against an
unconfirmed address publishes every page under a URL nobody can reach.

A bare sibling page name (`database-inventory.html`, `server-metrics.html?server=...`) is linkified as an
`http(s)://` link is — only when the line carries no absolute
URL, so the two rules cannot nest an anchor inside an anchor.

**Set, the HTML pages are relative too.** The report *text* keeps the
absolute URL, because half its audience reads it in Telegram; the renderer rewrites the `href` of
any URL under `report_base_url` to the page name alone (`dbabrain.lib.report_links`), so it resolves
against whatever host served the page. A link to another host is left exactly as it is — rewriting
that one would silently retarget a genuine external link at us. Nothing re-renders a page already on disk,
so an absolute link would go on pointing at a retired worker after a move. The setting itself still has to be
corrected when the estate moves — `common.cli self-status` compares it against the serving node and warns when
the two disagree.

### A long table is laid out where it is read

A table of more than 250 rows (`reports/long_table.py`, `PART_ROWS`) is written as parts of 250, each a table in a box with
`content-visibility: auto`: the browser reads every row of the page but lays a part out only when it nears the window. The largest page
(87,000 rows, 22 MB) answered its first click after 28 seconds and took 8 GB of the browser's memory; it answers in one second and takes
0.3 GB. Every row is still in the page - the browser's own search, a copy and a printout find what they found - and nothing is drawn by a
script.

The parts read as one table: each carries one hidden row (`tr.widths`) holding the headings and each column's widest values, so every part
comes to the same column widths. A new table of these pages needs nothing for it: `_markdown_tables_to_html` hands every table to `long_table.render`.

### When the pages are built again

The metric is read once a night and the scheduled pass comes every half hour, so a pass asks first whether there is anything new
(`create_index_reports(when_changed=True)`). `index-usage.made-of`, in the report folder, holds one word for what the pages were made of
(`_made_of`) - the newest collection of each index metric on each server and how many rows it holds, the menu with its version, links and a
lockdown's notice, the servers' order, the day - and the pages' names. The same word, and every page and its copy of the day still there: nothing
is read and nothing written. Anything else builds them all, and the word is written after the last page, so a build that stopped half way is not
left standing. The first pass of each day builds, for that day's copies; `index-usage-report` run by hand always builds.

### The fragmented table names the partition, and the size

A partitioned index is one row per partition - `sys.dm_db_index_physical_stats` returns one per partition - so
fourteen rows of one name at fourteen percentages are fourteen partitions, and which of them a maintenance job
never touches is the finding.

The row carries `db\schema.table.index`, the partition as `n/total`, index type, fragmentation,
`page_count`, size in MB, and `STATS_DATE`. The **partition suffix (`#p7`) appears only on an index
that has more than one**, so an unpartitioned index keeps its identity and its collected history.

- The heading says both counts (`157 partitions across 22 indexes`), and the summary row carries
  `distinct_indexes` and `total_mb`: 99% fragmented is a different problem on 30 MB than on 53 GB, and the size is
  what decides whether the rebuild fits the window.
- The action is the collector's own `action=` (`>= 60%` REBUILD, the rest REORGANIZE); the page recomputes it, with the
  collector's threshold, only for rows stored before they carried one.
- The rows sort by the number, never by its text.

**`record_count` and page density are deliberately not collected.** They are NULL in `LIMITED` mode
and need a `SAMPLED` scan, which takes minutes for one large partitioned table and would turn a nightly pass into
an hours-long one. The page says so where the
columns would be, rather than leaving the absence to be guessed at.

**The published page opens with a picker of the whole fleet** — one chip per server that has an
index report, coloured by the worst thing found on it, the current server highlighted and not a link
to itself, in the inventory's order (`server_order`, then server_id - `inventory_report.display_order`,
2.2). This report is one file per server, so unlike `server-metrics.html` it has no JavaScript
to switch servers with; carrying the same list on every page is what makes the set navigable instead
of reachable only by whoever remembers the file naming rule. Only servers whose page is being
written this run, or already on disk, are offered — a link to a 404 looks like it should work. The
picker is HTML only: the stored copy feeds Telegram, where a fleet-sized nav block would eat the
4096-character budget.

**The page is built like the other report pages** (`lib.page_style`, drawn with
Tabler, see [How the pages look](#how-the-pages-look---tabler-vendored)): a masthead with
the server and its engine (*SQL Server · index usage*, *Oracle · index inventory*), the totals as
stat cards - a disabled or unusable index red, drop candidates, fragmented indexes and stale
statistics amber, a zero never coloured - then the picker, the restart caveat as a banner, and every
table in a bordered card. The report text is unchanged (it is the Telegram body too); only its first
line, the title, is not repeated under the masthead.

**Every report page takes the whole window** - the model's *fluid* layout
(`container-fluid`), where each page had capped its content at 1180px and centred it. A table
that still cannot fit scrolls inside its own box (`.tbl-scroll`, the model's `table-responsive`),
and two cells that used to force that were let wrap: an index's name on this page - one unbroken
`database.schema.table.index`, up to 125 characters beside fifteen more columns, which made the
table 1898px wide in a 1134px box - and the *Lowest disk* cell of the inventory's fleet matrix.
Measured in a browser at 1280, 1366 and 1920 pixels on the 0.26 node's pages: no table of the
inventory, index or SLA page scrolls sideways.

**The tables of one index page line up, and name an index one way.** The name column takes the same
share of every table (34%): a table spreads its spare width by what its columns hold, so
*Fragmented* (eight columns) gave its names 780px and *All indexes* (sixteen) 640px on one screen,
and the columns after the name began in two places. On a window too narrow for that share the
sixteen-column table takes what it needs and the name gives way. The name is set in the face and
size of the other cells. And *Fragmented* writes `database.schema.table.index` as every other table
does - the fragmentation collector's own item is `database\schema.table.index`, so a name copied
from one table was not found by searching the other; only what is shown changes, the stored item is
the series' key.

**Both pickers - this one and `server-metrics.html`'s - show one row per engine** (SQL Server,
Oracle, PostgreSQL, Host only, then anything else), each labelled with its count, in the order
`lib.engine_sections` gives. A flat row of 77 buttons mixed SQL Server
instances, Oracle and PostgreSQL databases and bare hosts, so "the Oracle servers" was a search. On
`server-metrics.html` the section comes from the inventory's `db_type` (`osOnly` is Host only) and a
target with nothing collected sorts to the end of its row; on the index pages an entry is Oracle or
PostgreSQL by the rows it holds, and SQL Server otherwise.


## How the pages look - Tabler, vendored

The pages use **Tabler** (Bootstrap 5 underneath), nothing drawn by hand: every page this tool publishes -
`database-inventory.html`, `server-metrics.html`, `backup.html`, `restore.html`, `sla.html`, `index-usage_<server>.html` and
the hub `index.html` - is drawn with it:
its cards, tables, badges, buttons, alerts, selects, type scale and colour tokens. Until then the
pages took Tabler only as a *vocabulary* (`lib.page_style`) and drew it by hand.

- **Vendored, never fetched.** `dbabrain/lib/vendor/tabler/tabler.min.css` is Tabler **1.6.1**
  (MIT, its `LICENSE` beside it), shipped as package data of `dbabrain.lib`. The worker serving the
  pages has no internet, and a page mailed on, printed or opened from disk must look the same, so
  each page carries its own copy inline, like the rest of its stylesheet. Every copy opens with the
  library's own copyright comment, which the MIT license asks for.
- **dbabrain.dev's site kit around it.** `dbabrain/lib/vendor/site_kit/` is a copy of dbabrain.dev's kit (`kit.css`,
  `kit.js`, `bs/kit-bs.css`, its version in `VERSION`), never edited here: a look a page needs goes into
  the kit first, with its version raised, then is copied. A page carries `kit.css`, then Tabler, then
  `kit-bs.css` - the kit's own order - each filtered as below; `kit-bs.css` sets Tabler's tokens from the
  kit's, so every Tabler component takes the kit's type, colours and corners with no change to its
  markup. The kit's fonts (Manrope, Space Grotesk, JetBrains Mono - SIL OFL 1.1, each family's `LICENSE`
  beside it) are inlined like the rest, their latin subset only (the pages are in English): about 150 KB
  a page once encoded. A kit component a page uses comes with it - `k-cal`, the restore page's calendar.
- **No comment of its source.** A comment in a template, a script or the kit is for whoever edits it: `lib.page_source` takes them out as each
  is read. What stays in a page is the library's licence and the marks a program reads (`page_kit.MARKER`, which `build-showcase` reads;
  `page_frame.SCRIPT_MARK`, which the web host adds the assistant's box by; `<!-- kit:header -->`, which dbabrain.dev's build fills).
- **Only what the page uses.** `lib.page_kit.inline(page)` adds, as the page's first `<style>`, the
  rules of Tabler's that can apply to it: a rule is kept when every class it selects is a word
  somewhere in the page - markup or script, since most of these pages draw themselves in
  JavaScript. The tokens on `:root` and the element base are always kept. About 65-75 KB a page
  instead of 635 KB; what is kept is the library's text, never edited.
- **The pages' own names are Tabler classes.** The pages name things for what they are (`b-crit`,
  `tbl-scroll`, `callout`, `sev`, `kpi`) and much of their markup is built by scripts that tests and
  readers rely on, so the names stay. `page_kit.ALIASES` says which Tabler class each one *is* -
  `.b-crit` is `.bg-red-lt`, `.tbl-scroll` is `.card.table-responsive`, `table.rpt` is
  `.table.table-sm.card-table` - and the kit copies Tabler's rules
  for that class onto the page's selector, what Sass's `@extend` does. Nothing is restated by hand.
- **The menu, the header, the banner and the footer are the same for every report, a new one included** (2.11). A page says which it is, what
  it shows and as of when (`db.report_head.head`); it has no head of its own, and what every page can do - print, save as a picture, the
  theme - is a button of the shared header alone. The pages are one list, `lib/report_pages.py`: a report is added there, and with it to the
  menu, the landing page, the console and `webhost-endpoints`. What one page alone has to say is a block of its own content.
  **No report links to another**: the menu does, on every page, and it keeps the day of a page read by `?date=`. What the menu cannot do stays: a row of
  the fleet opens that server's page. The index report's text for Telegram keeps its two addresses - a chat has no menu.
- **Each page is drawn by the blocks it declares** (2.11): `lib/report_blocks.py` states the first-level blocks of every page - its title line, then each notice,
  picker, set of cards, table, chart or section - in order, with when each is shown. The builder hands them over and the page is put together from the
  declaration; one nobody declared, one that is missing, or a line between two blocks, and the page is not built. In the page each is `data-block="<code>"`. The server page's
  script draws by the same list. Pages and blocks are rows of the store (`report_pages`, `report_blocks`; `dbabrain db report-pages`), and so is how far back a block looks (*How far back a block looks*, below). What stands inside a block is its own.
  **A block states its number and the page is drawn by it**, the lowest first: a float, so that a block put between 1 and 2 is 1.5 and no other block, here or in
  the store, changes. A page is written by its numbers; one that is not, or states a number twice, is not loaded.
  **What a block is called and where it stands is the store's to say**, and the code's only for the empty store of a new node. `dbabrain db report-block --page sla --block filter
  --number 2.5 --title "What to show"` sets both, `--shipped` takes them back, `db report-pages` shows them beside the shipped ones. **The shipped ones and yours are two columns**
  (`number`, `title`; `set_number`, `set_title`): a build or an upgrade writes the first and never the second, and every page is drawn by the second where there is one - the index
  pages too, which are otherwise built only for a new reading. The name stands in the block's heading, in the place of the shipped words. Every block has a name; a block the page prints
  no heading over (a picker, a legend, the verdict) has it in the store alone.
- **The page of one server says what the server is before what it does** (2.11): the server and how it is (title, picker, verdict), then *Server detail* - its build,
  configuration and host, which every block below is read against - then its status, what needs doing and how much is collected; what it does (workload, log, top
  queries, memory, latency, Query Store, diagnostics, Oracle's own); what it holds (databases, tablespaces, redo, volumes, files, capacity); whether that can be
  brought back (backup policy, files, restores); what runs on it and where it reaches (jobs, linked servers); who gets in (access, protection, the host's and the
  instance's lists); what happened (incidents, checks); and the curves last. *Server detail* stood twelve screens down until then, under the top queries.
- **Every page is in dbabrain.dev's app frame, light or dark** (2.1). `lib.page_banner` writes the frame's parts and `lib.page_frame` (through `page_kit.inline`) builds it:
  a side menu - the product's mark and name, *Overview* (`index.html`) by itself, then under *Reports* the reports that exist, each with
  its kit icon, the page shown marked, `dbabrain` and kit versions at its foot - foldable on a wide screen, a drawer
  on a phone; a top bar with the scope, the title, `snapshot <time>`, *Print / Save as PDF*, *Save as picture* and the
  theme switch (printed light, each `<details>` as the reader left it, in the page's own colours, in A4
  landscape with every table's cells wrapping inside the paper (`page_banner.CSS`); the
  picture is the page drawn by the browser, a page past ~32,000 px taken from its top and its file name saying so); the lockdown alert,
  the page, and its footer. `kit.js` and the icons are inline: a page fetches nothing. The theme is the reader's choice, kept in
  this browser under the family's key `theme`, else the system's; Tabler's `data-bs-theme` follows the kit's
  `data-theme`. `<!-- kit:header -->` opens the body: a comment on a node (no family header), the family header on
  dbabrain.dev/reports/. The head carries no contact, repository or author link - only the product.
- **A restart leads the inventory and that server's page, and is its own message** (2.1). The
  rows are `HOST_RESTART` / `INSTANCE_RESTART` events (docs/04), and the period is `reports_config.json`
  `restart_notice_hours` (24; 0 or absent: no block):
  - the fleet inventory's content opens with a red block - *Restarted in the last 24 h - N
    servers*, one line per server: each restart, from when to when, how it went down, who asked; the server
    metrics page shows the block of the server picked, and no other's. The backup, restore, SLA and index pages
    draw none. Only the
    events told at CRITICAL: a lab whose `severity_map` logs its findings has no block. `db.restart_notice` reads the
    store the pages watch (`lockdown_store.watch_for_pages`) once per process; `lib.restart_block`
    draws it, a server's newest restart on its line and the earlier ones folded under it.
  - **not in red: a server whose every restart was clean and asked for** (`restart_events.clean_and_asked`: the host went down
    cleanly and names who asked; its instance came up with it or was stopped cleanly) **and whose `environment` is one of
    `restart_notice_quiet_environments`** (`reports_config.json`, `dev` `test` `lab` as shipped; absent or empty: none is).
    Such servers are one folded line under the block. The chat is told of each, CRITICAL, as before.
  - the critical level report (`create_metric_report_for_level`) takes the restart rows out of its bundle and
    writes one report per server, header `CRITICAL HOST RESTARTED: <server> (<ip>) - N times in the last 24h`
    (`INSTANCE RESTARTED` when no host event is in it): each new restart on its line, the ones of the window told
    before, and the server's reads that were not OK from 5 minutes before the first down to 5 minutes after the last
    up, counted by metric - *Those alerts were this restart.* `push_report_alerts` sends it to the critical chat like
    any report of that level; the event rows are marked reported, so a restart is told once. The collector reads a
    restart on every pass of its look-back and every read is stored; **telling it once is the report's job** (2.1.0): every level report but `logging` leaves out an `event` row whose target, metric and
    item an earlier report marked told (`_events_not_told`, on `MetricStore.reported_event_items`) and marks the
    repeat too, keeps the first of a repeat inside one fetch, and - when the store cannot say what was told - tells
    it: twice beats never. Whether a restart was planned cannot be read, so every one is CRITICAL.
- **A page word Tabler uses for something else keeps its meaning** (`page_kit.SHADOWED`): a stat
  card flagged `alert` is a red number, not Tabler's alert box; `legend`, `empty`, `grid`, `d-grid`,
  `toolbar` and `prose` are the pages' own too.
- **What the pages' stylesheets still hold** is what Tabler has no class for: layout grids, the
  picker's two columns, a column's width, the fill bars, and the state edges (a red left border, a
  red row) - in Tabler's colours, since every token (`--crit`, `--line`, `--mono` ...) is now one of
  Tabler's variables. The hand-drawn SVG charts keep their own colours: an SVG attribute cannot read
  a CSS variable.

Style only: no figure, label, threshold or row changed, and every placeholder, element id and
script the pages run is as it was. One fix rode along: an index page now lists itself in its own
head on the run that first writes it (it used to appear only from the next run). The showcase
leaves the kit's block out of the words it never pseudonymises - Tabler's class names are ordinary
words (`alert`, `card`, `container`), and a customer table called one of them must still be renamed.

Guarded by `tests/sla/test_report_pages_are_drawn_with_tabler.py`.


## Runtime Tables

- Reads `metric_results`.
- Reads/writes `report_types`.
- Writes/updates `reports`.
- Reads/writes `report_send_state`. `last_run_at` is the **start of the run that last sent** — the anchor `repeat_interval` is counted from — and a skipped evaluation does not touch it. A row written by an older build may hold a later `last_run_at` than `last_sent_at`; it is then ignored.
- Writes `telegram_send_messages` when pushing alerts.
- Never collects metrics. `force-hourly-report` reads the latest stored `metric_results` for its target.

## Config Files

`data/reports_config.json` defines scheduled reports, report codes, enabled state, timing/dedupe behavior, target filters, and destination/routing behavior. Report type metadata is seeded into `report_types`.

The reports `run-scheduled` produces, one entry each (`describe-object '{"object": "report_entry"}'`
for every field):

| `report_code` | What it is | Sends |
| --- | --- | --- |
| `rp_metric_daily_logging` | the day's samples: totals, the ten metrics with the most critical ones, what is new and gone since the day before, what is tracked | Telegram |
| `rp_metric_hourly_warning` | metrics at WARNING | Telegram |
| `rp_metric_hourly_critical` | metrics at CRITICAL | Telegram |
| `rp_backup_health_daily` | the state now of every server's backups and restores (below) | Telegram |
| `rp_inventory_health` | the inventory: health overlay, merged `database-inventory.json`, its summary and the styled pages (`database-inventory.html`, `server-metrics.html`, index usage) | nothing - files the webhost serves; its run is recorded `built` / `failed` |

Each entry's `time_window` is its own schedule; `APP-REPORTS-CREATE` is the pass that evaluates
them: every 30 seconds, and its `timeout`, 1800 seconds as shipped, is the budget for the whole pass, the inventory build
included. A `timeout` in a report entry's own `time_window` is read by nothing.

**How often a level report says the same thing again is `repeat_after_seconds` of its entry** (`rp_metric_hourly_critical`
and `rp_metric_hourly_warning`, checked every three minutes). Absent or 0, as shipped: every collection of a finding is told.
Stated: a finding this report told - one target, metric and item, kept in the report's `metadata.told` - is not told again
until that long after, while it stands. It is told at once when a collection in between read the metric and did not hold it
(it went and came back; a collection that failed clears nothing), and one that got worse is the other report's, so it is told
there. A report with something new counts what it leaves out, and says when that is told again; one with nothing new is not
sent.

**The daily backup report says what is true now** (`reports/backup_health_report.py`), from the two judgements the
Backups page is drawn from: the backup jobs whose last run failed, a line for each server outside `backup_policy.json` with
its databases by name (five of a reason, the rest counted), a line for each whose restores are not proven, and the rest as a
count. Every engine. Until then it counted seven days of events, so each line showed the week's worst grade and largest age
as today's and *FULL events: 641/641 OK* stood on any day. A server whose backup alerts are lowered or off is still said,
marked *(alerts lowered)*: what an alert is lowered to is not what is true.

**A page build never holds the alerts.** `APP-REPORTS-CREATE` is `run_mode: async`, `max_parallel: 3` - the inventory build, the
alerts, one spare. Each pass **claims** a report
before it evaluates it - a non-blocking lock on `<runtime_dir>/report_claims/<report_code>.lock`, held by the open
handle, so a pass that dies releases it. A report another pass holds is skipped by this one
(`skipped_reason: claimed by another pass`, `report_send_state` left to the holder) and the next is evaluated; the due
check reads `report_send_state` after the claim is taken, so a report the other pass has just sent is not due again.
`upgrade-config` offers it to a node whose entry is `sync` / 1, and writes it when the step is named
(`{"steps": ["reports-async"], "dry_run": false}`); a node that chose another mode keeps it.
`report_base_url` is the address every page and message links to.

## Data Flow

Metric history + report config -> report text generation -> `reports` row -> scheduled state update -> Telegram queue row in `telegram_send_messages` -> Telegram App sends the message.

## How to Run

```powershell
python -m dbabrain.reports.cli --config config.json create-metrics-reports --summary-limit 150
python -m dbabrain.reports.cli --config config.json create-metrics-reports --target-ip 192.0.2.115 --summary-limit 150
python -m dbabrain.reports.cli --config config.json create-backup-health-report --days 7
python -m dbabrain.reports.cli --config config.json push-report-alerts
python -m dbabrain.reports.cli --config config.json queue-metrics-reports --summary-limit 150
python -m dbabrain.reports.cli --config config.json run-scheduled --summary-limit 150 --backup-days 7
python -m dbabrain.reports.cli --config config.json force-hourly-report --target-ip 192.0.2.115 --summary-limit 150 --dedupe-seconds 0
python -m dbabrain.reports.cli --config config.json metric-history-report --server-id ACME-192-0-2-108 --metric-code SYSTEM_CPU_MEMORY --hours 24 --summary-limit 150 --dedupe-seconds 0
# Disambiguate when several targets share one IP (e.g. HA cluster nodes on different ports):
python -m dbabrain.reports.cli --config config.json force-hourly-report --target-ip 192.0.2.249 --db-type postgresql --port 5433
```

`force-hourly-report` reports **the latest stored results** for one target, then queues its alerts. **It collects nothing** (0.24.0, the operator: *a report does not run metrics*): it used to start `metrics.cli collect --force` for the target first - one app running another's CLI (rules R42), and on-demand work against a production instance at whatever hour someone typed it. So the report is at most one collection cycle old. A target with no stored rows is refused with the reason - collection switched off, or not reached by the schedule yet. `--include-windowed` is refused with the command that replaces it: to collect a night-window metric in the daytime, run `metrics.cli collect --target-id <id> --force --include-windowed` first.

`force-hourly-report` takes `--server-id`, which names one instance, or `--target-ip`. When more than one configured target shares that IP, add `--db-type` and/or `--port` to pick exactly one (otherwise it fails with an "ambiguous target" error). The same-IP case is the norm for SRE lab HA clusters whose primary/standbys publish different ports on one worker.

### What the alert dedupe window covers (0.26.0)

`push_report_alerts(dedupe_seconds=...)` (300 s for the commands a person runs; the scheduled pass uses 0) skips a report whose
`source_id` already went out inside the window. It applies to reports with a stable id - the
latest-metrics report per level and target, a metric's history, the daily backup health - and since
0.26.0 it also finds one that was queued in several parts: a body over Telegram's limit is queued as
`<source_id>:part:<n>`, and the exact match never found those. A level report's
id carries the moment it was generated and is never a duplicate, by design: it renders only rows no
earlier report rendered, and marks them.

### Keeping a machine's metrics out of the alerts (`report_policy.disabled_metric_codes`)

`report_policy.disabled_metric_codes` on a `db_instances.json` record is the one switch for a machine's metric
alerts. The codes it lists stay out of the hourly warning and critical messages and out of the restart notice;
`["*"]` keeps **every** metric of the machine out, a metric added to the catalogue later included. `"*"` must be the
only element: a list mixing it with codes is refused by `check-objects`, naming the field, and the reports reading
such a list keep the machine in and log why - which of the two was meant is not guessed, and a machine silenced by
a typo is the worse failure. The list is read once, by `lib.report_policy.report_policy_codes`, which
`_filter_rows_for_reports` applies - so the daily logging summary and a metric's history report leave the same
rows out. The machine is still collected, still on the server pages, and still graded by the SLA: the SLA does
not read the list (`sla.compliance._policy_is_switched_off_for`).

An instance states no `alerts` field: every alert of a machine is turned off by `["*"]`. `upgrade-config`
(`retired-alerts`) removes the field from a node's records; one that said alerts off on a machine still reported is a
conflict for the operator, since `["*"]` also leaves the machine out of the hourly messages.

### Single-metric history report (store-local)

`metric-history-report` reports one exact `server_id` + `metric_code` pair over the UTC window from `now - hours` through `now`. It reads and formats existing `metric_results` rows only, then queues the report at Telegram's `logging` level; it does not run metric collection.

The rows it shows are the ones it reads; the others of the window are counted by the store.

Required options are `--server-id`, `--metric-code`, and `--hours`. `--summary-limit` defaults to `150`, and `--dedupe-seconds` defaults to `0`, so an operator can re-run the same requested window without scheduled-report dedupe suppressing it.

### Inventory health & report (worker-side, store-local)

These build the architecture inventory health/report **locally on the worker** from the
metrics already in the runtime store — no SSH, no re-collection. This is the supported home for inventory
reporting (the control app's remaining `inventory-health` is legacy — see
[11_control_app.md](11_control_app.md)).

```powershell
# Build only the dated health overlay from collected metrics:
python -m dbabrain.reports.cli build-inventory-health --days 7

# Full workflow: build overlay -> merge into the canonical database-inventory.json -> render summary:
python -m dbabrain.reports.cli inventory-workflow --days 7

# ...same, plus the styled HTML + Markdown report (TEMPLATE.html / TEMPLATE.md layout):
python -m dbabrain.reports.cli inventory-workflow --days 7 --beauty 1
```

One build runs at a time on a node: `inventory-workflow` takes the claim the scheduled build takes, and ends with an error that says so while another runs.

| Command | What it does |
| --- | --- |
| `build-inventory-health [--days N --output-dir --date]` | Build `<stamp>_database-inventory.json` health overlay from `metric_results`. |
| `inventory-workflow [--days N --output-dir --inventory --date --dry-run --beauty 0\|1]` | Overlay → merge into the canonical `database-inventory.json` → render `<stamp>_database-inventory-summary.md`. `--beauty 1` additionally renders `<stamp>_database-inventory-report.{html,md}` from the merged inventory (the page: KPIs, the estate's Priority Attention, one row a server; the Markdown: every finding and every server in full). Default `--beauty 0` = summary only (unchanged behavior). |

**A volume is graded by the collector that read it, from this cycle's figures** (0.36.0). The fleet
page's drives merge three sources (`lib.inventory_render.merged_drives`): the SQL metric
(`STORAGE_DISK_FREE_SPACE`), the OS metric (`OS_DISK_USAGE`), and the canonical file's
`os_resources` - a snapshot, which only lends a label and a filesystem. A free figure with no size
(`xp_fixeddrives` on SQL Server 2008) takes the OS metric's size, never the snapshot's while the OS
metric has one, and never a snapshot size smaller than the free space read now; a drive known only
from the snapshot prints *not collected* and has no verdict. A drive's status is the collector's
(a `severity_map` lowers the alert, never what is stored or shown), and the server's status and
the *Disk critically low* / *Low disk headroom* cards follow it with no percentage of the page's
own beside it.

**With no canonical inventory yet, the default location is seeded from `data/db_instances.json`.**
The canonical file (`<runtime>/reports/database-inventory.json` once a config is loaded) is the
fleet as the operator describes it, and the merge only ever *updates* the servers it lists. Without one:

| Situation | What the run does |
| --- | --- |
| canonical file exists | merges into it, and **adopts every registered server it does not list** (`lib.inventory_render.adopt_new_servers`); the result says `adopted_from_db_instances: [ids]`. It still never re-seeds |
| missing, `db_instances.json` registers instances | writes a seed (`lib.inventory_render.seed_inventory`), merges, renders; the result says `seeded_from_db_instances: N` |
| missing, nothing registered (fresh install) | `status: NOT_CONFIGURED`, exit 0, **nothing written** — an empty file would never be re-seeded, and would list nothing after the first instance was registered |
| `--inventory PATH` given and missing | error: an explicit path is never created, so a typo cannot start a second inventory |

### Adoption: registering an instance puts it on the report

The seed runs **once**, and the health overlay only ever updates servers the canonical file already
lists, so the workflow has to add what is registered afterwards: an instance collected from, alerted on and missing
from the fleet page is a gap nobody sees.

So every run now adopts what is missing. Three properties, and the third is what makes the first two
safe:

* **add-only.** An entry the operator enriched is never touched; only a missing `server_id` is
  appended. Nothing is ever removed from the file — a server dropped from `db_instances.json` keeps
  its row and its history until a person deletes it (`report-server-remove`).
* **idempotent.** A daily workflow does not grow the file.
* **the register decides**, through the flags dbabrain already cascades —
  `enabled` → `metrics` → `reports`, each defaulting to the one before
  (`lib.target_flags`). A plain registration with no flags is collected *and* reported, which is
  what makes "add an instance and it appears" true without a second switch to learn.

So deleting a server from the canonical file does not keep it off the page. The way to do that is on the
register: `reports: {"enabled": false}` on the instance keeps it collected and off the page, and
`enabled: false` stops both. Both are read from the register, where every other part of dbabrain
already looks.

**The pages show what the register reports, not all of the file (2.1).** The workflow passes the `server_id`s of
`reportable_servers(...)` to the renderers, and `lib.inventory_render.on_the_report` narrows the
file to them before anything is drawn (the backfill of past days the same). Switching a server's
`metrics` or `reports` off, or removing it, takes it off the pages at the next run; the file keeps
its row, so what the operator wrote there is back if the server is registered again. The result
names them: `kept_off_the_pages: [ids]`. A page already written for one stays on disk under its
stable name, with nothing linking to it. `common.cli inventory-summary` has no register to ask
(it works from its request alone) and still renders the whole file it is given.

**The SLA app needed no such fix and got none.** Its population comes from
`load_config_metric_targets(require_metrics_enabled=True)` — the register, directly — so a new
instance reaches the SLA page as soon as it is collected, with no canonical file in the path. A
node showing fewer SLA rows than another is showing a difference in *collection coverage*, not a
missing registration: measured the same day, 20 of 43 registered instances had metric rows in the
last 24 hours, and 20 is exactly what its fleet page and its SLA page could ever cover.

The seed keeps identity fields only (`SEED_DATABASE_FIELDS`: engine, service, instance, port,
version, platform, database names) and **no credential reference**, because `<runtime>/reports` is
the webhost root and a file there is a URL. Every health block arrives from the overlay on the same
run. An instance registered *after* the seed is adopted by the next run (above), with the same
identity fields.

The styled report's HTML shell is shipped as package data at
`dbabrain/reports/templates/inventory_report.html`; the renderer (`dbabrain/reports/inventory_report.py`)
injects the computed `SCOPE` / `SERVERS` / `TRIAGE` data the template renders from. Triage
(Priority Attention) items are **auto-derived from thresholds** (violated backup RPO, low disk,
low PLE, config drift, xp_cmdshell, un-collected hosts) plus one card per current metric problem
(see "What 'current' means" below).

**The page is the estate's; what is one server's is on that server's page (2.9).** Of 60 cards 38 were about one to three servers, and
under the matrix stood each server again - its databases, settings, backups, linked servers. `page_rules.fleet_cards` says what is
drawn: a critical finding from `critical_from_servers` servers on (1), a warning from `warning_from_servers` (11), a card whose key is in
`always` (`config_drift`) whatever it is; each names `names_most` servers (8) and counts the others. A line under the cards counts what is
left to the servers' pages, and the row of the matrix, which opens a server's page, says how bad that server is. The page's data is that row
(`inventory_report.fleet_row`) and no longer the whole record: 0.4 MB where it was 2.8. Every database's last backups are on `backup.html`. The Markdown beside the page keeps
every finding and every server.

**What a damaged file breaks is the restore's to say**: `lib.restore.position_chain.damage`, from the catalog
rows a restore is planned from (`position_rows`), for the plan and for both pages - the window no restore reaches, or why
the chain is whole without the file. A row read without its chain columns is refused by name, never read as a file the
catalog holds no LSN of; a read of the damaged files that fails stops the page, never *none damaged*.

**Damaged backups and unwatched OSes** - the server page's two findings, carried as the overlay's
`damaged_backups` / `os_unwatched` blocks (`inventory_health`, both in `inventory_render.HEALTH_BLOCKS`), each item with
its sentence: a server with a damaged file is **crit** before staleness is read, one whose OS is unwatched **warn**
(`inventory_report._status`); two KPIs at the top (*Damaged backup files (N server(s))*, *OS not watched*), a column
each in the Fleet Health Matrix (the sentences on hover), and the first two Priority Attention cards (`damaged_backups`
crit, `os_unwatched` warn; their texts in `reports_config.json` `page_texts.fleet_cards`).

## Backups and restores - the fleet pages (`backup.html`, `restore.html`; 0.34.0, two pages since 2.0.0)

Beside Fleet inventory, Server metrics, SLA and Index usage: every
server's backup files and every restore that used them, from the backup catalog
(`docs/08_backup_restore_app.md`).

**Two pages, grouped by instance** (2.0.0). `backup_restore_report.build_page` writes:

- **`backup.html`** - *Backup repositories*, *Backups by instance*, then the files table and the log backups below;
- **`restore.html`** - *Backup repositories*, *Restore points* (the calendars), *Restore drills*, *Restores*;
- **`backup-restore.html`** - only a pointer to both, forwarding to the first, so a bookmark still
  lands somewhere. Each is written under its stable name and its day.

A grouped table has one row per instance showing its weakest database in each column;
the instance's count of databases (drills) is a button that lists them under it (`GROUPED_JS`, the
`hidden` rows of `tr[data-of]`). The sections' class names are their own (`br-*`, `rp-*`).

**Backups by instance** (`render_backups`, from `backup_catalog_sections.build_instances`). **Every server a backup is read or held of, whoever takes it**, and no verdict made by this page: until then it judged dbabrain's own entries by a rule of its own, and read *complete* over twelve databases of
a server whose other eight nobody backs up, while that server's page was CRITICAL.

- **Backups** is `lib.backup_policy`'s answer - the server page's tile, the fleet page, the SLA - in the fleet page's words
  (*compliant*, *aging*, *policy violated*, *not required*), with its count (*12 of 20 databases within policy*) and who
  takes them: dbabrain, the server's own jobs, or nobody (`backup_policy.taken_by`: no backup in the catalog, and none of
  its own within the critical limit). A server no metric is read of is *not judged* - its databases and recovery models are
  not known - and what the catalog holds of it is still listed. A database server neither read nor backed up is named
  under the table.
- **What is missing**, each database by name (`backup_policy.missing_said`, the fleet page's card too): the ones nobody backs
  up, never or since when; the ones outside the policy, with its reason; the ones whose restore is not proven.
- **Restore proof** is `db.restore_drill`'s answer, the SLA's own (below, *Restore drills*). *Not drilled yet* is azure
  and no warning: every backup may be there and nothing failed. A database whose drills all failed is *never restored - drills failed*, red, with the newest one's
  error.
- **The newest full, differential (or incremental) and log**: an instance's row shows the oldest among the databases
  somebody backs up, and which it is. The catalog's moments are in the page's clock; one of the server's own history is
  in that server's, and says so.
- A PostgreSQL cluster is one row, whatever its collector calls it. A database backed up by an export, or in SIMPLE
  recovery, says beside its name why no log is asked of it. A server switched off or out of the register is folded
  under the table.

**Restore points** (`render_calendars`, `reports/restore_calendar.py`, 2.0.0). Up to a year of days - from the instance's oldest day with a backup, the last 30
days at least (`restore_calendar.weeks_for`, one width for all of an instance's databases; the instances'
cards and the databases in one sit side by side and wrap) - a column a week, Mon / Wed / Fri and the months named, the site
kit's `k-cal`; each day coloured by **what a point-in-time restore covers of it** *today* (2.2). Each valid base gives a span from the moment it ended to the last log its chain reaches without a gap or a
log that is not valid - a log the base's own run wrote (an RMAN level 0 or 1 archives the redo of its own run)
ends where the base ends and adds nothing past it. A day is covered when the spans hold every moment of it, from
its midnight in the page's clock to the next - **today** to now less the unit's configured RPO (the longest gap its
schedules allow, `unit_rpo_seconds`). That moment judges only whether today is covered: today's own backups and the
span they reach are read to now, so a diff of last night is today's even where the RPO is two days. A file its server could not read (`damaged`) is not valid unless a
verified repository copy carries it: its reason is *damaged on its server (<the host's words>)*. Covered: green with a valid **full** of its own, blue with a **diff**,
violet (`LOG_LEVEL`) with neither - a log chain from an earlier base carries it. Not covered: rust with a valid
full, gold with a diff, otherwise not coloured. The colours are the site kit's (`--k-c1` .. `--k-c7`, kit 1.22.0): any
two of those stay apart for normal and colour-blind sight, in light and dark. Pointing at a day names it, says the span a restore reaches
(`point in time: 01:00-24:00`) and lists its bases (time, logs up to when) and why any is not usable - placed inside the window,
measured where the day is on the screen, as a bar along the
screen's foot below 992 px, and clear of every part of the page that lies over it: the side menu, the top bar, anything fixed or
sticky, on each side. A SQL Server's card says **`N / M databases`**: those
dbabrain backs up over those a backup is asked of - the policy's count, the one of every other page; `N / ?` when no backup
metric is read of it. **Beside that count, in the card's header, it names the ones dbabrain does not back up**: *Nobody backs up (2): Archive2019, Staging*, and apart from them *Backed up by its server's own
jobs (3): ...* (`not_backed_up`). An instance none of whose databases is in the catalog gets a card of its own, its
header only. The list follows the instance by itself, from the newest collection of `BACKUP_LAST_RESULT`. Which databases
need no backup is `backup_policy.json`'s to say, for every page: its overrides let one off, `exclude_databases` leaves one
out (`reports_config.json`'s `backup_exempt_databases` is gone, `upgrade-config` step `backup-evidence` takes it out);
no database name is in the code. Valid: the file's verdict is
`ok`, it was never found changed, and it can still be had - on its server or verified on the
repository (a file pruned by retention is not, so its day is uncoloured); a diff also needs the base its own
numbers name (a SQL Server differential its full; a PostgreSQL or RMAN incremental the backup it names, itself held
to its own base the same way). A chain is the logs the engine's numbers roll the base forward with; one not valid
breaks it there. **Read by the engine's own numbers only** (2.1.0): a
backup file's chain coordinates ([`01_runtime_store.md`](./01_runtime_store.md), schema 17;
`lib.chain_coordinates`). A log then belongs to **every** valid base whose roll-forward point it holds - a SQL
Server full's or diff's last LSN (`first_lsn <= base.last_lsn <= last_lsn`), a PostgreSQL base backup's start
LSN on its timeline (the WAL segment holding it, its range from its name and size), an RMAN backup's checkpoint
SCN in its incarnation - and the chain goes on through each log beginning where the one before ends (an Oracle
archivelog: its thread's next sequence), up to a gap or a log that is not valid - through every later full
and diff, which break nothing. **A RAC chain reaches what every redo thread reaches**: the calendar, the RPO
and the backup page's file chains take a chain's reach from `chain_coordinates.thread_ends` / `least_reach`, as the
restore planner does. A missing log is named by its thread and sequence. A thread a run read `CLOSED`
(`backup_runs.redo_threads_json`) and walked to its last log holds back no moment up to when it was read
(`closed_until`): a node that is off stops no later point. **An RMAN level 0 or 1 is every piece its run wrote**
(`chain_coordinates.backup_of`): its end its last piece's, its checkpoint the smallest any piece gives (the seed's
carries no SCN); every piece must be had for the chain. A
diff restores onto the base its numbers name: a SQL Server differential onto the full whose `checkpoint_lsn` is
its `differential_base_lsn` (a copy-only or pruned full between them does not matter), a PostgreSQL incremental
onto the backup whose start its `INCREMENTAL FROM LSN` is, an RMAN level 1 onto the newest level 0/1 at or before
its incremental SCN (the newest by SCN); a diff whose base is not in the catalog is not a restore point (*the base it
names (LSN ...) is not in the catalog*). **Never by the order the files ended in, on any engine**: a file with no numbers is never placed by its time. A base with no
roll-forward point reaches only its own moment (*full 01:00 alone - it carries no LSN to roll forward from in the
catalog*); a diff naming no base is no restore point (*it carries no base LSN in the catalog*); a log with no range is
in no walk - the chain stops where the numbers stop and names the file (*log chain stops after 01 Dec 02:19 - X.trn has
no LSN in the catalog*; `catalog-chain-coordinates` fills them). A broken chain says where (*no log holds its LSN
...*, *no log begins at LSN ...*, *the log of ... no longer kept*). **A SQL Server database idle after its base is
whole, not broken** (2.3): a log that begins at or before the point the chain stands at - the base's, or the last walked
log's - and ends AT it is never applied (*too early*), but a log backup's last LSN is the next record to be written,
so it shows nothing was written there until it was taken (`chain_coordinates.still`). The base then reaches the
newest such log, its line saying so (*diff 20:28 + 14 log(s) to 17 Dec 23:58 - no change after the diff until then:
each ends at its LSN ...*; after walked logs *..., then N log(s) to ... - no change after LSN ...*); the RPO is
measured to it and it is no log to apply in `most_logs`. A later log that goes past the point while none holds it
is still a break (*broken after ... (no change after the diff until then) - no log holds its LSN ...*). PostgreSQL
and Oracle never stand still: a segment or an archivelog ends where the next begins. The RPO's points and the most logs after one
base (`recovery_point`) follow the same chains; the WAL segments one run archived are one point. A timeline switch
(PostgreSQL) or a RESETLOGS (Oracle) ends a chain read this way: the `.history` file is not read. The backup page's file chains and the SQL Server restore planner read by the same rule - one place,
`lib.chain_coordinates` (`named_parent`, `walk`, `restore_set`). A base backup of several files is one backup, valid
when every file is. A day with several takes the best - full + log chain, diff + log chain, full, diff -
and its text lists them all. **Each engine in its own words**: SQL Server's full / diff / log, PostgreSQL's full / incremental base backup and its WAL,
Oracle's RMAN level 0 / level 1 and its archivelogs - in the legend (a table: a colour a row, an engine of the page a column) and in
each day's text; the colours mean the same on all three. **A day with no base of its own that a chain
reaches a part of** has a colour too (`data-k-level="7"`, *WAL chain only, not covering 24h*, 2.11): it was grey, over the text of its hours. **A WAL chain
ends when its last segment was written**, not when a run listed it (`backup_files.mtime_utc`): after a host that hung, half an hour lies between the two;
a segment whose hour is not known ends the day's text *at the latest*. **An Oracle logical full** - Data Pump `expdp`
(`EXPDP_DUMP`), `exp` on 8i (`EXP_DUMP`) - is a fifth colour (magenta, `data-k-level="5"`, *Expdp full only*),
drawn only on a day no valid level 0 or level 1 colours; such a day keeps the RMAN colour and its text names the
dump. A dump is imported, not restored: no level 1 builds on it and no archivelog chains from it. Days and times are the configured clock's, as every moment on every report
page (README, *Which clock a
time is in*); the section's line, the legend and each day's text name the offset.

**RPO and RTO**, under each
database's name and in the instance's card header, every number in seconds and read when the page is built - a
changed config or a new drill shows on the next build:

- **RPO** is the configured one: the longest gap the schedules of the active backup jobs covering the unit allow
  between two restore points (`lib.data_sources.backup_schedules` from `restore_config.json`,
  `lib.time_window.longest_gap_seconds` running each window as the scheduler does) - 900s under a 15-minute log
  job. A database without logs (SIMPLE recovery) is not given an all-databases log job's; the instance groups its
  databases by value (`RPO 900s: the other 12 · 93,600s: SALESDB`). Past `backup_policy.json`'s warning
  limit the badge adds the newest restorable point's age (`now ...s`); the gaps the catalog measured are in the title.
- **RTO** is the newest successful restore's (`BackupCatalogStore.restore_online_times`): from the job's START line, its
  copy and decryption included, to the last step applied. The job's lines (`restore_job_starts`, `job_runs` and
  `job_runs_history`) are read under both commands that restore an entry and under both names a step's line has had. A database's own is
  its share of the copy, by its files' bytes, and its own steps, **each timed from the step before it in the run, whichever
  database that was of**: a restore applies every full, then every differential, then the logs, and a step timed from its
  own database's step before also counted the others'. Its range is of the same restore: copy + full + diff (a failure
  right after a base) up to that plus the measured average log times the most logs after one base - in the catalog
  (`restore_calendar.recovery_point`) or in that restore, whichever is more - so what it took lies within it; a restore with
  no log has none. Only an instance that has been restored shows an RTO, and one of whose databases only some came back says
  *RTO not measured whole*, in no colour. Beside it, outside it, the check and the clearing of the plain files after the
  restore and the whole job (`check 1,371s · clear files 306s · job 7,263s`).
- **The objectives apart**: a grey badge, RPO
  `backup_policy.json`'s critical limit (the LOG rule, or the data backup rule for a database without logs) and RTO
  that of the server's tier in `sla_policies.json` (`DrillRule.rto_seconds`, the restore proof's own rule). The badges are coloured against them: red past the objective, yellow
  where only the range's top passes it, none for a server in no tier.

**Not backed up by dbabrain** (`_not_ours`): one table under the calendars, a row for each server dbabrain takes no
backup of - the databases its own jobs back up with the age of their newest full or differential and log, and the ones nobody
does. Fourteen cards of a header and nothing under it stood there.

**Restore drills** (`render_drills`), from the catalog and the configured restore entries read
through `lib.data_sources.load_restore_entries`, grouped by the instance each restores from:

- **One rule says whether a restore is proven** (`db.restore_drill`), for this table, the backup page, the SLA's
  `RESTORE_DRILL_RTO_30D` and `db.cli restore-drill-status` ([09](./09_sla_slo_compliance_app.md), *Restore drill*). Every
  instance dbabrain holds a backup of is a row, with a restore entry or without one, showing its worst database and why. A
  proof does not end with the file it was made from: retention may have removed it since.
- **What ran**, folded under it: one row per restore entry - last run and its phase, last success, the successes of 7 and 30
  days, `tier` as how often it is meant to run. An entry judges nothing.
- **What is history** (0.41.0): a drill no longer configured is folded under the
  table (*N ... - history, not counted above*), never among the live rows.
- **Retention**, a column of *Backups by instance*: its entries' retention per file type and
  point-in-time reach (the shorter of the base and the log window) in days, each distinct pair once, and
  every entry in full on hover - as the entry's newest run recorded them (`backup_runs.retention_json`, `pitr_reach_seconds`), or the oldest log that is
  left where the repository's own retention is the shorter, and *not known* for an entry that states none (2.11). Each server page prints
  its own entries' in one line above its backup files (`backup_files.js`, `retentionLine`).
- **the backup steps left open** (2.5.0): under it, an `OPEN` line naming each backup step that failed
  and waits for the next backup of its kind to carry it on - its run, entry, step and why
  (`BackupCatalogStore.open_backup_steps` -> `backup_catalog_sections.build_open_steps`, `openSteps` in the table's
  payload; `backup_files.js`, `openStepsLine`); the server page lists its own, the fleet page every server's. A step a
  later backup carried on is no longer listed.

**Restores** (0.39.0), last on `restore.html` (`backup_restore_report.render_restores`, from
`BackupCatalogStore.restore_history` through `backup_catalog_sections.build_restores`, drawn by
`restores_table.restores_table` - the same table a server page folds under its backup files): the full
chain of files each restore used, and where each database stopped. The newest 60 restores, newest first,
one row each. **Its steps** (2.5.0): a failed run says under its end the step it failed at, by its
`run_steps` row's number and name, and how it is recovered (`restores_table.RECOVERS`: *recoverable - run the same
restore again*, or *not recoverable - fix its cause, then run it again*; *recovered by run N* once one did), and
folds *the steps of its list, as they ran* - each step's state with its error, recoverable, started, ended. A run
from before 2.5.0 holds no steps: none are shown, none invented.

- the entry and its run, from where onto where, when it started, **how it ended** (*done*,
  *failed* with the reason, or the phase a run that never closed its row was left in) and the
  moment it was asked to restore to;
- **where each database stopped**, in the target's own word (`restore_runs.landed_json`): *stopped
  at <moment>* for a STOPAT, else *last backup applied ended <moment>*, with the verdict the restore
  reached (*stopped at the moment asked*, *restored to the end of its chain*, *NOT ...*). These
  moments are the SOURCE server's clock - the clock of the backups' own headers - and are printed
  as recorded, not moved to the page's zone;
- **the files it applied**: how many, by step and by result, and - in a row of its own that opens -
  each file in the order it went in: its step, the database it holds and the name it was restored
  as, when its backup finished, its result - *applied*, *skipped* with the engine's reason (a log the
  restore passed over and still reached its end, Msg 4326 / 4305), *failed* with the step's error, or
  *planned* (never reached) - when it was applied (`-` for a file that was not), and the STOPAT or
  the recovery the last one carried. A file the backup catalog does not know is marked.

**Where the databases stopped, one line per outcome** (0.41.0): the databases of a run that
reached the same place are one line - how many, a STOPAT's moment or the span of their last backups'
ends, the verdict - with their names folded under it (*which*); a verdict that is NOT what was asked
keeps its names in sight; one database is its own line. A failed run's reason is cut at 160 characters
in the row, whole on hover. A drill of 13 databases had stood half a screen high.

What a run did not record reads *not recorded* - a restore from before 0.39.0, one that failed
before its first file, an engine that lays down a whole instance, a file whose backup's end the run
did not read - never a blank that reads as none. A copy-only run restored nothing and is not listed.
The section's class names are its own (`rs-*`): the page shares the server page's stylesheet, where
`verdict` is the big verdict block. Its rules are in that stylesheet,
`server_report.html`, in the page's colour tokens so they read in the dark theme too - the fleet page
reads them from there. A long file name wraps inside its cell (never letter by letter, `min-width`)
and the section scrolls sideways only as a last resort: at 1366 px a chain kept on one line pushed
the table past the screen (looked at in a browser).

- **One table.** Each row is what a backup wrote and where it is now (0.37.0). The row: when, server, database, type,
  the file (with "N files" for a base backup directory), its size, its verdict, **Repository** -
  verified there and when, encrypted n of n with which age key and until when that key encrypts,
  or not copied / copy failed and why - **On the server** - still there, deleted once its copy was
  verified (when), only the manifest the next incremental reads, MISSING, or **DAMAGED** - there and its
  bytes unreadable on its server, with when and the host's words (`damaged_at` / `damaged_why`) -
  and its restores. A damaged file is a problem row and is counted in the summary line (*N damaged*).
  `backup_catalog_sections._on_server` decides the state once; the chains and the restore calendar read it
  from there, through `_can_be_had`, so a damaged file can be had only by a verified repository copy.
  **A row opens** (click) to the rest: its path, exact bytes, full SHA-256, engine verify, the
  engine's own encryption, the last check, the virus scan, the repository folder, and **each file of
  the backup** from the server (bytes, SHA-256) to the repository (bytes, SHA-256, "= server") to
  its `.age` (bytes, SHA-256, key, decrypted back to the server's bytes, the plain copy removed) -
  `backup_catalog_sections.load_repository` / `repository_facts`, from the offload's proofs and the
  encryption store, read in a few queries for the page. Drawn with Tabler's own datagrid, card table
  and badges. A file deleted as meant (released, pruned, manifest only) is not "missing" and not a
  problem row. A drill whose entry is no longer configured reads *no longer configured*, not a
  failing one.
  **The opened row also says where the backup has been and what it needs**:
  *On the server now* as a fact and as a column of the file table; a numbered **Timeline** - written
  on its server, copied (first tried), verified, encrypted, proven, no plain copy left on the
  repository, expired there, deleted on its server - each with the catalog's moment or the words that
  the step has not happened (a backup of several files reaches a step when its last file does:
  `repository_facts` `copiedAt` / `encryptedAt` / `provenAt` / `plainGoneAt`); the repository copy
  under the name it has there (`<file>.age`); and, on a differential's or a log's row, its **Restore
  chain**: the newest full of the same database on the same server that ended before it, the
  differential after that full (SQL Server: the newest - it holds all since the full; another engine:
  every incremental since), each log after that up to the file - where each is (repository verified /
  on the server) - and a verdict: *complete*, *INCOMPLETE* naming the files that are neither on the
  repository nor on the server, or *no longer restorable* when the file itself was swept by its
  retention (history, not an alarm). `backup_catalog_sections.load_chains` / `build_chains` over
  `BackupCatalogStore.chain_rows` - **never by the row's recorded `chain_parent_file_id`**, which may name an
  older full (docs/01). **Read by the engine's numbers only -
  never by the order the files ended in**; time only picks the full a log's chain is read from (the newest before it) and
  the candidate files. The reading is `lib.chain_coordinates.restore_set`, the
  restore page's and the planner's rule - a diff onto the base it names (a SQL Server differential onto the
  full whose checkpoint LSN is its base, wherever it lies in time; one naming another full is *passed over*,
  said in the chain's note; one whose base is not in the catalog, or that names none, has no chain, *read by LSN: no
  base for X - the base it names (LSN ...) is not in the catalog* / *- it carries no base LSN in the catalog*), the
  logs walked from the base's point while each begins where the one before ended, a `.history` / `.backup` WAL file
  read past (one on the page has no chain of its own). A gap is **BROKEN** with where (*read by LSN: a
  log is missing after X: none begins at LSN ...*) and the chain is not complete. A chain needing a damaged
  file that no verified repository copy carries is **BROKEN at** that file, *damaged on its server <when>
  (<the host's words>)* (`damaged`). A SQL Server log that ends where
  its chain ends (a database idle since, 2.3) is never applied: its chain is the files before it, complete, and
  its note says *X ends at the LSN Y ends at (...): nothing was written after it until this log was taken - never
  applied*. A file the chain needs that carries none of the numbers its place needs (a full with no roll-forward
  point, a log with no range) ends it there: **BROKEN**, *read by LSN: the chain stops after X at LSN n: Y has no LSN
  in the catalog* (or *Y has no LSN in the catalog - no log can be placed after X*), and the chain is not complete.
  The heading always says *read by LSN* (*WAL position*, *SCN*) - `readBy`.
  There is a **Server** column, and filters by server,
  database, file type, "used for a restore" and problems only. The **Database** choices are the
  databases on the page - only the picked server's once a server is picked.
- **The same table as a server page's section**, built one way and drawn one way:
  - `backup_catalog_sections.build_fleet` is each server's `build_files`, tagged with the server
    (`host`) and counted by the same `summarize`;
  - the page draws it with the server page's own `templates/backup_files.js`, injected into both; what an opened row says is drawn
    from the page's own data when it is opened (`bindFileFilters(files)`, `bfDetailCell`), and the table of a closed fold is not laid out;
  - its stylesheet is the server page's own, read from that template at render time.
- **A copy is one row.** It sits on the source file's row (its mark and last restore), so a
  restore onto another server is not listed a second time as "restored here". A copy read from the
  repository names the repository as its source; it is still its backup's (0.41.0):
  `server_restore_files` reads the backup's own server (`backup_server_id`) and such a copy is never a
  row of its own under the repository.
- **The logs apart** (0.41.0). The page embeds each server's newest 500 files
  that are **not** of the log stream (`server_backup_files(..., logs=False)`: FULL, DIFF, base backups,
  RMAN pieces, control files ...), so every full a restore needs is on it. Each server's newest 1,000 logs (`page_rules.table_rows.catalog_logs`; `LOG` / `WAL` /
  `ARCHIVELOG`, `is_log`) are a file of their own beside the page, `backup-restore-logs_<slug>.json`,
  written under its day too: **Log backups**, a closed fold under the files table, lists the servers
  that have logs and fetches the chosen one's file (with the page's `?date=`), drawn by the same
  `backupFilesBlock` with ids of its own (`idp: "lg"`, `inner`: no Server column, its own filters). A
  page opened from disk cannot fetch it and says so. `for_the_page` leaves out what the script never
  reads (the repository members' paths, a last restore's paths and hashes before the copy) - a field the
  script comes to read is taken off that list, held by a test.
- **Narrow screens**: a server id breaks at its hyphens, never inside a word (`.brk`, two lines
  at least wide) - in the Server column, the repository's host and a restore's target - so the table
  fits 1366 px.
- **Built first.** `inventory_report` writes them before the server pages and the inventory, so every
  banner built in that run finds them on disk. The menu, the console and `webhost-endpoints` offer them
  (`lib/report_pages.py`), each only once the file exists. A catalog that cannot be opened writes no page, so nothing links to one.
- **Today's only.** Each page is written under its stable name and its day (`?date=`). The catalog
  holds no history of itself, so a past day's page is never rebuilt from today's rows.

**On a server page** the header carries `backup & restore files (N) ↓` once that server has files.
It opens the folded section and goes to it.

### Backup repositories - how full, and whether it will still fit (both pages, 2.1)

One line per **repository**
- an `offload_server_id` and the mount its entries' `offload_folder` is on (two folders on one mount are one
repository: they fill one disk) - with the database servers whose entries offload there. Built by
`lib.repository_capacity` (pure) from three readings, nothing measured by the page:

- **size**: the repository host's newest `OS_DISK_USAGE` row of that mount (`total_gb`, `used_gb`, `free_gb`) and
  its time; **level** `WARNING` / `CRITICAL` from `reports_config.json` **`repository_capacity`**
  (`warn_used_percent`, `critical_used_percent`); a host never read says *size not read*;
- **flow**: `BackupCatalogStore.repository_flows` - per entry and file type, the bytes on the repository now
  (`offload_state` verified), the bytes that reached it in the last `growth_window_days` (by
  `offload_verified_at`, those already expired included) and the bytes its retention removed in them
  (`expired`, `offload_expired_at`). An expired copy is only *what went out*, never room used;
- **forecast**: a type's rate is what came in over the window divided by its days; kept `W` seconds by the
  entry's `offload_retention`, it settles at `rate x W` - what is there now grows to that and then stays (*steady*:
  as much leaves as comes in); kept for good, it grows without end. The repository's used space after
  `forecast_days` days is the size now plus each type's growth, capped at where it settles: *enough* or *NOT
  enough* for those days (below the critical level), where it settles, the day it passes the critical level and
  the day it is full. Beside it, the filesystem's own growth over the window (the metric's first and last
  reading) as a check on the catalog's figures. A folded table gives each entry and type: on the repository, GB a
  day, kept days, settles at, state.

**Nothing guessed.** A type whose first copy is younger than the window is **young**: a weekly full read over its
first two days would be three times its rate, so it is named with what it holds and the day its rate is read, and
left out of the forecast until then. No reading, no settings, an entry whose offload block does not parse, a copy of
an entry no longer configured: each is printed under *Not computed*, with why.

## Linked servers (on `server-metrics.html`)

Its own table, not a chart and not a status chip. A linked server is not a time series — it either
answers or it does not — and the question about one is never "what was it doing on Tuesday" but
**"should this still exist"**. That needs two facts on the same row, which is exactly what
`LINKED_SERVER_STATUS` reports:

| Reachable? | Referenced by code? | Verdict | Why |
| --- | --- | --- | --- |
| no | yes | **FIX** | Fails the next time that code runs |
| no | no | **DROP** | Dead configuration, safe to remove |
| yes | no | **REVIEW** | Remove it, or find out who uses it from outside the database |
| yes | yes | **KEEP** | Answers, and something depends on it |

Neither half decides anything alone — an unreachable linked server nothing calls is cleanup; the
same one with a procedure behind it is the next outage. "Referenced" counts **every** object kind,
not only procedures: the metric's own severity uses the procedure count, so a linked server reached
only through a view read as droppable, and a view over a four-part name breaks just as loudly.

Unreachable rows also name **which machine the fix belongs on**, from the metric's `failure=`
field — `CREDENTIAL_UNREADABLE` is a local problem (this instance cannot decrypt the stored remote
login; the remote host is usually fine), `LOGIN_REJECTED` is a credential to renew on the remote
side, `UNREACHABLE` is a host/network problem. One service-master-key failure otherwise fans out
into an alert per linked server, all blaming innocent hosts.

Built in `build_linked_servers()` from the **raw store rows**, like `backup` and `freshness` and
for the same reason: the chart pipeline drops anything with fewer than `page_rules.charts.min_points` samples, which
is right for a session id and wrong here. Feeding it the charted `series` showed 1 linked server
across an estate that has 50. The metric is also kept out of the generic status chips, so a
`REACHABLE` chip does not sit beside a table row that already says REACHABLE / KEEP / 14 procedures.

**`CREDENTIAL_UNREADABLE` is never a DROP.** It means the test could not be *run* — this instance
cannot decrypt the stored remote login — not that the target is dead. One service-master-key
problem on 192.0.2.111 made all 8 of its linked servers unusable at once, and five of them read
as "safe to remove" on evidence that did not exist. They are reported as FIX, with the row saying
so.

## Workload — how much this instance actually did (both pages)

*How much did this instance do in the last hour*: every DMV that counts work
(`sys.dm_os_performance_counters`, `sys.dm_io_virtual_file_stats`, `sys.dm_exec_query_stats`,
`sys.dm_os_wait_stats`) reports a total since the engine started, so read once it answers "since it booted".

Three collectors now record those totals raw and grade nothing
(`PERFORMANCE_WORKLOAD_COUNTERS`, `PERFORMANCE_QUERY_STATS_TOTALS`, `PERFORMANCE_WAIT_TOTALS` —
see `docs/04_metrics_engine.md`), and `dbabrain/reports/workload.py` subtracts two collections.
Both pages render from that one builder, so they cannot describe the same hour differently.

**On `server-metrics.html`** — a folded section, open by default, under the coverage block:

| Table | What it answers |
| --- | --- |
| Measure | CPU (the database's, as a percentage of the CPUs it may use and as ms; the host's, of all its CPUs), requests, logical work, physical I/O with bytes and interval latency, log generated, contention |
| Wait type | what it waited on over the same intervals, as seconds and as a share of every non-benign wait |
| Plan cache | what `sys.dm_exec_query_stats` attributes the same work to, and the share of instance CPU that accounts for |

Three columns — **latest interval**, **last hour**, **last 24 hours** — because "busy right now"
and "busy last night" are different questions and one column invites the reader to confuse them.
Each header states the span that was **measured**, not the one that was asked for: a 24-hour column
built from 14 hours of samples says 14h. The small grey line under a value is the rate per second;
for a millisecond row it is an average concurrency instead (8,277 ms/s of CPU is 8.28 cores busy
the whole time; 174 ms/s of lock wait is 0.17 sessions blocked at any instant).

**On `database-inventory.html`** — a chip strip inside each server's detail block, the hour where
there is one and the newest pair where there is not, headed by the span it measured. It is the
fleet question ("which of these is doing the work") answered without opening a server page, with
the top wait beside it because *busy* and *busy waiting on WRITELOG* are different findings.

### CPU: from the source each engine has

"CPU used 0.0%" and "CPU time 0 ms" sat on a busy 2019 Standard ERP instance over every window
while its host read 26% busy. The rows were differenced from the resource pools, and Resource
Governor is an Enterprise feature: on Standard and Express the DMV lists the internal pool alone and
its total never moves (0, 0, 0, 1 and 3 ms since startup on the five such instances of the estate).
So the CPU group no longer comes from one counter. Each row takes the best source the target has,
and names it in the grey line under its label (`workload._build_cpu`):

| Row | Sources, in order |
| --- | --- |
| **Database CPU** (`cpu_pct`) - % of the CPUs the engine may use | the engine's own total (SQL Server resource pools on Enterprise/Developer; Oracle `v$sys_time_model` DB CPU + background, `v$sysstat` on 8i/9i) → the host's account of the database process (`OS_CPU_COUNTERS`: `sqlservr.exe` on Windows, the `sqlservr` / postmaster process tree on Linux) → the scheduler monitor's per-minute samples (`sys.dm_os_ring_buffers`, every SQL Server edition) |
| **Database CPU time** (`cpu_usage_ms`) - ms, and concurrency | the same source as the row above |
| **Host CPU** (`host_cpu_pct`) - % of all the host's CPUs, every process | the host's own totals (`OS_CPU_COUNTERS`) → Oracle `v$osstat` BUSY/IDLE → the scheduler monitor (not on Linux, where its idle figure reads 0) |

The first two sources are exact over the window. The scheduler monitor is a sample of every minute
in it: those cells are prefixed **≈** and say how many minutes they sampled, and the plan cache's
"share of instance CPU" is left blank against one - a ratio of two approximations quoted to 0.1%
would be a precision nobody has. A row with no source is absent and the section says why in a
sentence (`cpuNote`): which edition keeps no CPU total, or what the host could not tell
(`db_process`, e.g. *three postgres root processes and none names port 5433*).

**The percentage is of the CPUs the engine may use, not the host's.** The same instance runs on 48
of its host's 60 logical CPUs (Standard stops at the lesser of 4 sockets or 24 cores; Express 1 / 4;
Oracle SE2 16 threads, Free and Express 2). Taken of 60, the engine saturated read 80%. The
collectors carry `schedulers_online` beside `cpu_count`, `workload.cpu_facts` turns them into
`{total, online, label, limit}`, and the header reads **48 of 60 CPUs online** - or **60 CPUs** where
the engine may use them all - with the reason in the paragraph under it.

Oracle and PostgreSQL fill the same table: transactions, logical and physical reads,
log generated, logins and deadlocks under the rows SQL Server uses, and rows of their own where the
meaning differs - Oracle's **User calls** and **Executions**, PostgreSQL's **Rows read / written**,
**Temp files created** and **Temp written**. PostgreSQL keeps no CPU total, so its CPU rows are the
host's count of the postmaster's tree. A server where nothing is
collected says *not collected for this server*, never *no interval yet*.

### What the section refuses to say

- **No pair, no column.** Counters that went backwards mean a restart, and a delta across one is
  the new absolute value — work that never happened. The column is absent; the cumulative average
  is never offered as a substitute, since replacing it is the entire point.
- **A window that cannot be half filled is not that window.** Two samples 20 minutes apart do not
  describe an hour, and reporting them as one understates every figure by two thirds while looking
  exactly like a full reading.
- **Under two collections there is nothing at all.** A freshly onboarded instance says so, in
  those words. It is not a failure and must not read as one.
- **The plan cache is the one place a single counter may be dropped.**
  `sys.dm_exec_query_stats` loses a plan's totals the moment that plan is evicted — measured on
  one production instance, physical reads fell by 209 while logical reads rose by 220 million in the same
  six minutes. Refusing that pair blanked all six plan-cache figures because one of them lost a
  plan, so the field that fell is dropped, named on the page, and the rest are shown as what they
  always are: an undercount of unknown size.

## The words a page shows are data (0.39.0)

The pages' words are data, in two files, said per operating system and engine where they differ;
`reports/` only fills in the numbers.

**A metric's own words** - `metric_definitions.json`, on each metric:

```json
"report_policy": {
  "label": "System log errors",
  "action": "Read the errors in the system's own log - they usually name the cause.",
  "action_by_platform": {
    "windows": "Read the errors in the Windows event log (Event Viewer, or Get-WinEvent) - they usually name the cause.",
    "linux":   "Read the errors in the journal (journalctl -p err --since -24h) - they usually name the cause."
  }
}
```

`label` is what a page calls the metric (the code in words when a metric states none).
`action` is the *What to do* sentence that is right wherever the metric is collected;
`action_by_platform` (`windows`, `linux`) and `action_by_db_type` (`sqlserver`, `postgresql`,
`oracle`, `mysql`) hold the words that differ (*max server memory*, *TempDB*, *the alert log*). A
page takes, for the server in front of it, the engine's sentence, then the operating system's, then
`action`, then its area's note (`server_health.metric_action_for`). The operating system is what
the `OS_INFO` collector read on the host, else the inventory's stated `platform`; a server whose
platform nobody read gets `action`, which names no operating system. A sentence is written only for
a platform or engine that collects the metric, and never names the other platform's tools
(`tests/reports/test_the_advice_is_worded_for_the_platform_it_is_shown_on.py`).

**A page's own words** - `reports_config.json`, `page_texts` (`reports/page_texts.py` reads it):

```json
"page_texts": {
  "areas": {
    "tempdb": {"label": "Temporary space", "threshold": "WARN ...", "note": "Temporary space filling up fails sorts and hashes ...",
               "by_db_type": {"sqlserver": {"label": "TempDB", "note": "TempDB filling up fails sorts, hashes and version store ..."}}}
  },
  "fleet_cards": {
    "metrics_failing": {"title": "Metrics currently failing on {count} server(s)",
                        "body": "The newest run of these metrics did not return a usable result ...: {detail}.",
                        "action": "Read the collector error on the server page ..."}
  }
}
```

- `areas`: each health area's `label`, the rule its tile prints (`threshold`) and its `note`. A text
  can be said differently for an engine (`by_db_type`) or an operating system (`by_platform`); the
  engine's wins, then the operating system's, then the general one. A SQL Server page reads every
  word it read before; the areas every engine shares (Memory, Disk space, the temporary space, HA,
  Availability) have a general wording that names no engine. Which items answer each area's
  question is `health_areas` in the same file (2.5).
- `fleet_cards`: the title, body and action of each of the fleet page's cards, with the
  `{placeholders}` the page fills (`{count}`, `{detail}`, ...). The card built from one metric
  across servers takes its action from the metric's own sentences: when its servers' sentences
  differ it says each, named by whom it is for - *Windows: ... Linux: ...* - where it used to print
  the first server's for all. A placeholder the page did not fill is printed as written, so a typo
  in the data shows on the page instead of failing it.

**A node installed before 0.39.0** has files of its own that state none of this. `upgrade-config`
(`report-texts`, `lib/report_texts.py`) writes the shipped texts where the node states none - a
metric's sentences and its label, each area and each card - and leaves what it states exactly as it
is. Until it has run: an area or a card the node's `reports_config.json` does not state is read
from the file as it ships inside the package (`reports/catalogue/reports_config.json`) - whole
entries, the same rule the upgrade writes by, so a card is never drawn with no words - and a metric
whose label or sentence the node's `metric_definitions.json` does not state is called by its code
in words and given its area's note.

**The operating system is first on the server page's host line**: *Ubuntu 26.04.1 LTS ·
192.0.2.118 · host · last 7 days · snapshot ...* - what `OS_INFO` read on the host; marked
*(inventory - not read from the host)* when it is the inventory's word; *OS not read* when neither
says.

Still tables in the code: the row labels of the Workload section (SQL Server's own counters, named
as SQL Server names them - one that said *Windows* for the operating system's low-memory signal was
reworded) and the metrics that state no `report_policy.action` yet.

## Transaction log and Top queries — who did the work (on `server-metrics.html`)

Directly under Workload: the WRITELOG row and the plan-cache table there say *how
much*, these two blocks say *which database* and *which statement*. Built by
`dbabrain/reports/workload_attribution.py` from `PERFORMANCE_LOG_BY_DATABASE` and
`PERFORMANCE_TOP_QUERIES` — `metric_results` only, never a live query — over the same three windows.
Each entity is differenced against **its own** earlier sample.

**Transaction log — which database wrote it.** One table per window (the newest open), headed with
the log volume and the WRITELOG wait for that window. Per database: log generated and its share,
flushes and average flush size, commits that waited, write transactions and **log per write
transaction**, **log write latency** (the log file's write stall over this window's writes) and the
stall's share. It separates WRITELOG's two causes: a database with modest volume and high latency
is storage; one cutting its log into a few KB per commit is a commit pattern. A database whose
counters went backwards (restored, taken offline, `AUTO_CLOSE`) loses its interval alone.

**Top queries — which statements did the work.** Per window, six rankings of 20 (CPU, duration,
logical reads, physical reads, logical writes, executions), each row giving the statement's work
during the window, per-execution averages, an approximate share of instance CPU (a ratio of *rates*,
because these samples and the counter samples are 30 and 15 minutes apart) and the elapsed spread
since cached. The rules:

| Situation | What the page does |
| --- | --- |
| statement in both samples | ranked by the difference |
| every plan cached inside the window | ranked by its whole total — all of it happened there (`cached inside this window`) |
| not in the earlier sample, cached before it | **not ranked**, counted in the window's header — its since-cached total is history, not the window |
| a plan evicted so the total fell | not ranked — unknowable, not negative |
| no executions in the window | not listed |

**Not on the page, on purpose:** P50/P95/P99 (no DMV keeps a distribution — the spread column is
min/max per execution since cached, labelled so) and log bytes per procedure (the engine does not
attribute log to statements — logical writes is the proxy, named as one). These codes are fetched by
the per-server page only; the fleet overlay loads `WORKLOAD_CODES`, which does not contain them.

## Memory — what the pool looked like (on `server-metrics.html`)

Immediately under Workload and never inside it. The section above answers *how
much did this instance do*; this one answers *why did it cost that*, and it is built from a
different kind of number — `PERFORMANCE_MEMORY_GAUGES`, summarised by
`interval_rates.window_gauge` over the same three windows.

It exists because the page had CPU, I/O, waits and workload and nothing about memory, so every
memory question about this estate was answered by running a DMV by hand. The conclusion reached
that way did not survive reading the same counter again: page life expectancy read **54 seconds**,
the instance was called short of memory, and shortly afterwards the same counter read **447**, with
its five NUMA nodes spread over 378 to 721.

**Every cell is a range, not a reading**, and that is the whole design. The headline is the latest
value; the grey line under it names the end of the range that is the finding — the *lowest* page
life expectancy, the *highest* number of pending grants — and then the full spread. A cell that can
only show one instant makes the mistake above available; one that shows the spread does not. The
"latest interval" column is one reading and claims no range, because inventing one from a single
sample would read as a measured spread that happened to be flat.

**The table is ordered to be read downwards**, which is the second half of the same argument:

| Group | What it answers |
| --- | --- |
| Did anything wait for memory | memory grants pending and outstanding, and how many memory brokers are being told to shrink. Pending zero means nothing was made to wait, **however low page life expectancy looks** |
| Buffer pool | total vs target server memory — equal means nothing outside SQL Server is taking memory away from it — then the data / stolen / free split |
| Page life expectancy | the instance figure, and the worst NUMA node beneath it |
| Host memory | what the process holds, what the host has left, and the two low-memory flags |

Page life expectancy is the number everyone reaches for and the weakest evidence in the section, so
it sits **below** the rows that settle it rather than at the top. On a NUMA instance the Buffer
Manager figure is a combination of the nodes rather than the worst of them, which is how a node at
60 seconds reads as an instance at 141 — the node row is what shows it.

- **A pool at its target is not a pool that is well spent** (2.11). One object of a SQL Server took 38 GB of 64 and nothing here moved: the pool was full on the
  first day. The section says so where it explains a low page life expectancy, and names the table that has who holds the memory.
- **Seconds, not minutes.** "PLE 54" is the sentence every DBA and every article uses; rounding it
  to "1 min" would make the page disagree with the conversation it is meant to settle.
- **A window spanning a restart is marked, not dropped.** A gauge survives a restart — it still
  reads the current state — but page life expectancy starts near zero after one and climbs, so a
  minimum drawn across it is the restart rather than memory pressure.
- **It appears before the Workload rates do.** A gauge needs one collection to say something and an
  interval needs two, so a freshly onboarded instance has its memory profile about half an hour
  before it has a workload rate.
- **Lazy writes, physical reads and PAGEIOLATCH waits stay in Workload.** They are cumulative
  counters and belong with the interval arithmetic; a second copy here would be the same counter
  with two baselines. Buffer cache hit ratio is in neither — it counts a read-ahead page as a hit
  and reads 99.99% on exactly the scan-heavy workload these two sections exist to describe.

### What it does not show, and what would be needed

**Which partitions are holding the buffer pool.** Only a scan of `sys.dm_os_buffer_descriptors` says. Nothing in
dbabrain reads that DMV, and this section cannot answer it: it reports the pool's **size and pressure**, never its
**contents**.

That is a per-page scan of the whole pool joined to `sys.allocation_units` and `sys.partitions` —
on a 95 GB pool, roughly 12 million rows — so it cannot become a 15-minute collector. Measured
composition belongs in a deliberately-run command or a low-frequency job during a quiet window,
which is a decision about production load rather than a reporting change, and is open.

## Query Store findings — what ran badly in the last day (on `server-metrics.html`)

Above the coverage section: `QUERY_STORE_QUERY_ISSUES` over the last day
(the period of the block `query_store_findings`), **one row per query plan** - *NOW* when the newest collection still reports it, *cleared*
otherwise - with its first and last report, how many runs reported it, its worst severity, and the
peaks over the day (CPU per run, the ratio to the cheapest other plan, duration, reads), plus the
average CPU now beside what the other plan averaged (`build_query_store_findings`).

It is a table because the charts could not carry it (the plan flip of 03:00-13:28 on
one production database, simulated through the page builders): the metric's `metric_item` is the
*kind* of finding, so three regressed queries in one run were one series showing one query's
message; a kind seen for the first time had fewer than `charts.min_points` samples and was not drawn while
the fleet page already showed a WARNING card; and a regression that cleared left nothing on the
page. A day is kept at the operator's word, so the morning after shows what happened overnight.
Nothing about alerting changes - the alert path reads the same rows as before.

## Query Store — where a slowdown can still be investigated (on `server-metrics.html`)

One folded section per server, one row per database, built from `QUERY_STORE_COVERAGE`. Its own
section rather than a chip for the same reason Access has one: the question is per database and
the answer has settings attached.

| Column | What it says |
| --- | --- |
| State | **CAPTURING** (`READ_WRITE`), `OFF`, `READ_ONLY`, `ERROR`, `NOT_ONLINE`, `SECONDARY` |
| Storage used | percent of `max_storage_size`, with the absolute figures — this is what predicts the next database to stop capturing |
| Capture / Cleanup / Wait stats | `query_capture_mode`, `size_based_cleanup_mode`, `wait_stats_capture_mode` |
| Retention | stale-query threshold in days / aggregation interval in minutes |

**The state is the actual one, never the configured flag.** A Query Store that reaches its storage
limit switches itself to READ_ONLY and stops recording while `sys.databases.is_query_store_on`
still reads 1 — the summary counts that as `on but not capturing`, and the row says
`storage size limit reached` in place of the raw `readonly_reason=65536`.

The Databases table carries the same fact as one badge a database. Databases on engines with no Query Store (Oracle, PostgreSQL) show `—`, which is
deliberately distinct from `off`.

## Latency percentiles — execution distributions across collectors (on `server-metrics.html`)

One folded section per server displaying performance distributions from the three non-grading
latency collectors (`QUERY_LATENCY_PERCENTILES` on SQL Server, `ORACLE_WAIT_LATENCY_HISTOGRAM` on
Oracle, and `POSTGRES_STATEMENT_TOTALS` on PostgreSQL), evaluated on demand via
`dbabrain.lib.latency_percentiles`. The section reports what each engine actually captures: SQL Server
Query Store shows completed intervals per database with execution-weighted p50/p95/p99 of per-plan
duration means; Oracle wait event histograms show interval deltas across the five watched I/O and sync
events with discrete bucket upper bounds (`<= N ms`); PostgreSQL shows the latest interval of
calls-weighted statement means from `pg_stat_statements`. No colour grading or thresholds are
applied, and unconfigured extensions (`NOT_INSTALLED`), single collections, or intervening restarts
render cleanly as operational states rather than failures.

PostgreSQL's percentiles cover only the statements present in both collections' top lists: a
statement seen for the first time carries counters back to the last reset, so counting it from
zero could credit weeks of calls to one interval. **Calls covered** says how many of the interval's
calls the percentiles describe; the mean is over all of them - a mean far above p99 with low
coverage is a new statement worth reading. Only the newest collection decides `NOT_INSTALLED`, so
a cluster enabled during the day shows its intervals at once. The rows are fetched for at most two
days whatever the page's window (the period of the block `latency`, 172800 as shipped): an interval needs only the newest two
collections.

**Connection probe** (0.30.0), first in the section and the same on every engine: the p50 / p95 /
p99 and maximum of `INSTANCE_STATUS`'s own time over the last day, per instance - the connect, a
one-row status query and the close, every 30 s, as `metric-batch` timed it
(`server_latency.build_probe_latency`). It is the one real latency distribution every engine gives
at no cost: each sample is one connect and one query, nothing averaged first. Successful probes only; a failed one is counted beside them - a minute the availability SLO
reads as down. Recorded, never graded: no threshold has been agreed. The rows are read narrow
(`MetricStore.fetch_execution_times`: five columns, no message - ~2,900 a target a day). Rows from
before 0.30.0 hold no time, and the block says so.

## Diagnostics — incidents, error logs, dumps and corruption (on `server-metrics.html`)

One folded section per server presenting the newest operational diagnostic findings across all
engines without requiring the reader to know which engine records incidents where:
SQL Server error log / Oracle alert log (`LOG_RECENT_CRITICAL`), Oracle ADR incidents and Health
Monitor findings (`ORACLE_ADR_INCIDENTS`), memory dumps and `sp_server_diagnostics`
(`SERVER_DIAGNOSTICS`), the PostgreSQL server log (`POSTGRES_SERVER_LOG`: a container's
`docker logs`, a host install's log files through the host login), and
page corruption or checksum failures (`DATABASE_SUSPECT_PAGES`).

Only the **newest collection** per metric code is kept: these are current operational states rather
than cumulative trends, so an incident or error that cleared in a subsequent collection must not
linger and page the reader for a resolved problem. Itemless "no rows" collection rows are dropped
when findings exist, but preserved for clean sources so an intact engine confirms that no findings
were present in the latest reading. Rows are fetched for at most one day as shipped (the period of the block `diagnostics`).
The section folds open automatically when any source reports a WARNING or CRITICAL finding, with
findings ordered worst-first and capped at twenty rows per source.

## Backup & restore files — every file, and every restore that used it (on `server-metrics.html`, 0.34.0)

**The ask**:
- backup and restore on the server page, as one report, not two;
- every file's information, newest first, filterable by file type;
- the size in bytes, the checksum, the verification, the virus scan;
- a field saying whether the file was restored OK;
- a filter for the files a restore has used.

`backup_catalog_sections.build_files` reads the backup catalog's own rows
(`BackupCatalogStore.server_backup_files`, `server_restore_files`, at most 500 of each) into one
table, `backupFiles` in the payload. There are three kinds of row:

| Kind | What it is |
| --- | --- |
| `backup` | a file a backup of this server wrote, with its restore mark, its last restore or copy (target, copy verdict, SHA-256 after the copy, the target still on disk and unchanged), and how many times it was used and restored OK |
| `restored here` | a file a restore or copy carried ONTO this server from another one |
| `copied out` | a file carried from this server that no catalogued backup matches (a copy made before its backup was catalogued), kept so no copy is missing from its page |

**A row this node's data key does not verify is said first** (rule R61):
`backup_catalog_sections.load_signatures` reads each backup row as a restore reads it (`file_verdicts`, its repository
copy's place where it has one); the table carries each such file's `signature` (`{state, reason}`, null when it
verifies), the summary its `unsigned` count, and `backup_files.js` draws a line above the table - *N catalog row(s)
are not signed by this node's data key - restore refuses them* - a `NOT SIGNED` mark on each (why on hover), the count
in the summary, and opens the section. A node without its data key says *Signatures not read: ...* once
(`signaturesUnread`) and marks nothing. The server page and the fleet page (`backup.html`, its log tables too) alike.

Columns:
- when, database, type, the file and its path on the server;
- **size in bytes** (exact, `61,203,447,808 B`; the human size is in the tooltip);
- SHA-256 as first recorded;
- the verdict and the engine's verification;
- **encrypted**: `yes` / `no` as the backup script wrote the file (its receipt line's `encrypted`),
  `not recorded` for a file written before the scripts said, or catalogued by `catalog-backfill` -
  unknown is never shown as `no`; a copy row has none of its own;
- on disk, and "= catalog";
- the virus scan;
- **used for restore**: what happened to THIS file in the last restore that APPLIED it, and `copied N× ·
  restore done D · fail F` - **each restore or copy that copies the file adds one to copied** (one
  `restore_run_files` row per run and file, counted by the store over every run; the retries of one
  copy are that run's attempts, not more copies); done and fail count the restores that applied it and ended
  `done` and `error` / `refused` (a run that copied it and never applied it counts in neither). A file copied and never applied reads **copied, not
  restored**, with why: the restore stopped before it, its own restore failed, it was passed over, or no line of the
  chain carried it. The word is the file's, never the run's bare phase:
  `restore done`; `restore fail` with its reason, read from the file's line of that run's chain
  (`restore_chain_files`) and the run's error - the file failed itself (its own error), *this file
  went in; the restore failed after it*, or *the restore stopped before this file*; `skipped` with
  the engine's reason (a log passed over in a restore that reached its end, on a mark from before 2.7);
  `copied, not restored` for a mark whose run did not apply the file (written before 2.7); `copy done` /
  `copy fail` for a copy-only run; `restore running`.

Three selects filter the rows already drawn:
- **database**;
- **file type**;
- **used for a restore**: used / restore done / used, no restore done / never used.

The section opens by itself when a file is not ok, changed, missing, infected, or its last copy was
not proven. A page rebuilt for a past day (`as_of`) shows no files rather than today's. A store
without the catalog yet shows nothing, and the page is still built.

### How the files, their copies and their chains are read

One statement per call (`BackupCatalogStore.server_backup_files`): the page's files once (the server's newest
`limit`), every run file that carried one of them once - by `file_id`, or by source server and file name for a copy
made before its file was catalogued, never both - and the counts (`used_count`, `restored_ok_count`,
`restore_done_count`, `restore_fail_count`, `last_restored_ok_at`) from that one join.

A log's chain (`backup_catalog_sections.build_chains`) picks its candidates - the diffs and logs between its full
and itself - as one cut of the database's lists, which are sorted by the moment each file ended; the lists'
moments and each log's numbers are worked out once per database (`_candidates`), not once per row. Only the
candidates are picked this way: the chain is read by the engine's numbers (`lib.chain_coordinates.restore_set`),
as before. Two logs that begin at the same number after a gap are named in the order the catalog lists them - the
tie was the row's address in memory, so two builds of one catalog could name different files.

### How the servers' history is read

**Once for every server of the build, not once per server.** `server_series.load_fleet_series` asks
`MetricStore.fetch_fleet_series`: the store groups the window's rows by server, metric and item and answers one JSON
text a series - `[epoch, value, status]` per row, oldest first - and `load_server_series` opens only the series a page
draws. Each page therefore describes the moment the pass began to read. The rows a page never draws stay in the store:
of a `report_policy.chart_summary_only` metric only the `summary` rows are read, and the rows that are an alert. Such an alert
is in *Problems*, the verdict and *Recent incidents* as any other is, from its first read, and in no chart: the rest of the list is
its table's. Without them the fleet page counted a warning and the server's own page had none.

**The messages are read apart.** Named in the grouped statement, every row's message went through the store's sort of
nine million rows. The newest collection's unit and message come from index probes; every row's message only for the
metrics whose figures are in it (the file sizes, and the counters of `page_rules.judged_metrics`).

`fetch_metric_freshness` probes the index twice per server and metric - the newest attempt and the newest that
succeeded - where it scanned the table.

**What a build reads, it reads once.** The fleet's overlay is answered the aggregate rows of the index usage metric and a count of the rest
(`fetch_newest_collections(summary_only=)`, `fetch_newest_readings`), not a quarter of a million rows of single indexes; the two backup pages
take a server's catalog rows from one read (`backup_catalog_sections.ChainRowsOnce`); a metric judged across its items is judged once for them
all; and the statements of the backup pages, and those of the server pages, go over one connection each (`db.backend.one_connection`).

**A page is put in place whole** (`lib.json_io.atomic_write_text`): while it is written, and when a build is stopped
midway, the page of the run before is served - also from a folder two nodes share.

### Restores - what each restore of or onto this server applied (0.39.0)

The files table says which restores used a file; this fold, right under it, says what each restore
did. **Which restores:** those that read this server's backups or restored onto it - by the run's
own source and target, `BackupCatalogStore.restore_history(server_id=...)`, the newest 60
(`page_rules.table_rows.restores`), newest first, a copy-only run left out. Not
`server_restore_chains`: that lists chain files by their source only, so a restore onto this server
(a lab's page) and one that failed or was refused before its first file would be missing.

**The table is the fleet page's** *Restores* (above): the run - entry, from where onto where,
started, how it ended and why, the moment asked, where the target says each database stopped - and,
opened, each file in the order it went in with its step, database and restored name, its backup's
end, its result (a skipped or failed file with the engine's reason), when it was applied, and the
STOPAT or recovery of the last. `restores_table.for_server` puts it in the payload as `restores`
(`shown`, `failed`, `refused`, `limit`, `html`): **escaped HTML drawn by the same Python as the fleet
page**, not a second drawing in the page's script, which would drift from it. `restoresBlock` in
`server_report.html` only folds it: *Restores - N restore(s) of or onto this server · k failed · m
refused*, open by itself when one failed or was refused, nothing when the catalog holds none. A run's
own times are in the configured clock with its offset, as the rest of the page (2.0.0; UTC until then);
a backup's end, a STOPAT and a stop point are the source server's clock, as recorded. A page rebuilt for a past day shows none, as for the files.

## Server detail — everything the inventory says about this server, and more (on `server-metrics.html`, 0.34.0)

**A server not collected says so first** (2.1). `server_report.collection_state` reads the
server's record in `db_instances.json` and the page opens with a note: the server is switched off
(`active: false`), or its metrics are (`metrics.enabled: false`), or a collector class is
(`disabled_collector_types`) - each with since when and why from `metrics.off_notes`, which
`metric-toggle` writes, or *date / no reason recorded* for a switch made by hand. A collecting
server's page is unchanged, and a page rebuilt for a past day (`as_of`) carries no note.
`collection_state` lives in `server_health` (re-exported by `server_report`): the fleet page reads it too.

**The Event log chips take their row's own status**: a `signal:` row of `OS_EVENTLOG_CRITICAL` is graded and shows its
whole message - what it found, where, what to do (`inventory_health.build_os_health`, `signal` true); a per-log row
is context with its top ids. Until then every chip was amber *N error events* and a signal row's detail read `top=`,
which it has none of - the bad blocks were never named.

**A volume on a failing disk says so**: the Volumes section and the fleet page's Disks graded a volume by how
full it is and nothing else, so one 14 % used over a disk with hundreds of bad blocks a day was green and last. Both read
the collector's own `signal:storage` row through one reader (`server_series.failing_disk`), which names the volumes each
disk holds: such a volume has that signal's severity, its room graded beside it (`spaceStatus`, the fleet's `room`), and is
listed first; the section's note and the fleet's *A disk is failing* card carry the whole finding. A disk the collector
could not place on a volume is said all the same.

**The verdict counts what no metric carries.** `server_health.build_findings` adds three facts to `build_health`'s counts, each
said under the verdict (`health.findings`), and the fleet page takes the same list from the overlay
(`findings_beside_metrics`):

- **a damaged backup file inside its restore window - CRITICAL**, even on a stale page (the catalog's fact, not a
  sample). `BackupCatalogStore.damaged_files` (state `damaged`, still on its server) read once for the fleet;
  `backup_catalog_sections.damaged_breaks` keeps those no verified repository copy carries whose broken window is
  still inside the entry's restore window (Q1): a lost log breaks its chain from the end of the log it follows to the next full
  or differential that needs nothing of it, by LSN (`lib.integrity.chain_gap`; one that held no change breaks nothing) - inside while that base began within the entry's recorded
  `pitr_reach_seconds`, or none has yet; a damaged full or differential by its own moment; an entry that states no
  reach keeps its file, *its entry states no point-in-time reach*. The **Backup** tile is CRITICAL over them, *N
  damaged*, naming the first file, the host's words and the window in the backup message's own sentence, with the
  policy's count after it. Past the window the file is history - the backup page still says DAMAGED;
- **an OS nobody watches - WARNING**, no state of its own (Q2): `server_health.os_unwatched` - metrics off for the server,
  or the collector type that reads the host (`lib.target_flags.OS_COLLECTOR_TYPE`) in `disabled_collector_types`; a
  server switched off altogether is retired, not unwatched. Each tile with a selector of that collector's metrics says
  *OS not watched - ..., since ..., reason: ...*; its value stays what was read. A stale page stays UNKNOWN over it;
- **the databases outside `backup_policy.json` - by the policy's own status** (`backup_policy.verdict`): a line
  for each severity, its databases by name, counted one each. A server read WARNING, no critical, over a Backup tile that
  was CRITICAL. The rows of `BACKUP_AGE` and `BACKUP_LAST_RESULT` are then the policy's to grade, on the card, the
  timeline and the fleet alike (`backup_policy.rule_of_row`: the state and the two limits of that row's own type), and
  leave the problem list: their SQL warns at 24 hours where the policy warns at 30, so a nightly backup was amber for an
  hour a night, and a database in `exclude_databases` was red in the list and in no tile. With no policy to judge by, or a
  reading that failed, a row keeps its own grade.

**A standing debt does not hold a verdict.** A finding that is true and the same every day - the age of a server's
patches - hides the one that broke this morning. Which finding is such a debt is the operator's to say, in `page_rules.standing_debt`: its `metrics` are listed at their grade and cost the
score what they did, their items are counted apart (*Standing debt*, `health.standingDebt`, the overlay's `debt_rows`) and in
one card of the fleet page, and a server's verdict takes at most `verdict_at_most` from them (`WARNING`, or `OK` for nothing).
It names no metric as shipped, so no level changes until one is stated. Alerts are not touched.

**Disk space takes the disk's own storage signal**, and so does Disk latency: `OS_EVENTLOG_CRITICAL`'s
`signal:storage` (a bad block, a reset, a timeout) is an `only_not_ok` selector - it joins the area when it is not OK and is
never its value otherwise, never stands in for missing volume rows, and its lateness does not make the tile UNKNOWN. With
`show_message` its whole finding is on the tile, naming the volumes the disk holds. Evidence, not ownership:
`health_areas.area_codes` leaves it out, so its advice is its own.

**A tile names every metric that is not OK** (2.5). It has one value, and *(+3 more not OK)* said nothing of the rest: a C:
drive 96 % full would have hidden the failing disk under F:. Each other metric has a line (`notOk`): its worst item, its
value, how many more. No metric outranks another: CRITICAL before WARNING, then by name - and the Problems list and the
fleet page's cards built from it are in the same order, where a metric with many items used to come before one with a
single item.

**The rule**: *the server metrics page is the page of one instance; it
carries more than the inventory, never less.* It carried less: no version, patch or edition on any
engine, no configuration, no security counts, no host facts - the inventory's Server Detail and
Config tab had them all, one page away.

The section comes before Databases and is built from the inventory's own record for the server
(`server_sections.build_server_detail(model)`, the model `inventory_report.build_models` made), so
the two pages read one set of values and no query is added:

| Block | What it holds |
| --- | --- |
| the first table | the fleet row and the Server Detail grid - company, platform, OS, endpoint, databases online, host RAM, HA / DR, the backup verdict, PLE, sessions, disks - then every Server Detail row: the instance's build and patch, edition, host, endpoint, collation, start, each engine's own facts (an Oracle's banner, open mode, log mode, pools, tablespaces; a PostgreSQL's role and WAL), server name, deployment, FCI cluster, governance, Oracle parameters, backup jobs, notes; a row from the canonical file is marked *static* |
| - *Host name*, *Machine*, *Database runs* (2.10) | where the server runs (`lib/server_place.py`), for every engine, and first of the Server Detail on the fleet page. *Physical server* with its maker and model, or *Virtual machine* with its hypervisor and, where it can be read from inside, its name on the physical host and that host's name. The engine *in the container X* (`SECURITY_HOST_LISTENERS`: Docker publishes the port for it; or SQL Server's own word), or *installed on the operating system* (who holds the port). A host that several entries share is read under one of them. What only the inventory states is marked *static*, and what nobody could read says why |
| Configuration | the inventory's Config tab: CPUs and schedulers (live or stored, and when asked), MAXDOP, cost threshold, max and committed memory, TempDB, backup compression, remote DAC, ad hoc, blocked process threshold, CLR, xp_cmdshell, and the inventory's advice lines |
| Host | every OS field the inventory keeps, not only the five it prints - hostname, OS, architecture, timezone, uptime, last boot, CPU model / cores / logical / usage, load, memory, swap, pending reboot - then services, top processes by CPU and memory, network interfaces, the event log |
| Security | failed logins in 24 h and by login, passwords past their age, certificates expired and expiring |
| Findings | the inventory's findings and configuration warnings |

The engine build, patch and edition also join the header line, beside the address. A page rebuilt
for a past day (`as_of`) has no section: the model is today's.
`tests/reports/test_the_server_page_carries_everything_the_inventory_says_about_a_server.py` reads the
inventory's template and fails on a per-server field it shows that this page has no place for.

## Databases — what is on this instance (on `server-metrics.html`)

The size of a log is that of its newest reading (2.11): `LOG_FILE_SPACE` has it every few minutes, `DATABASE_LOG_SIZE` once a day.

One row per database: state, recovery model, data size, log size **and** how much of it is in use,
compatibility level, page verify, last known-good CHECKDB, user count, Query Store, and the age of
the newest FULL / DIFF / LOG backup. Every one of these facts was already on the page before this
section existed, spread across six other sections — so "what is on this server and how is each one
doing" meant reading all six and joining them by eye.

Rows are ordered by **`database_id`** — master, tempdb, model, msdb, then user databases in
creation order — not alphabetically, which put `SALESDB` above `master` and scattered the system four
through the middle. The id is carried on `DATABASE_CONFIG` (the only per-database metric with no
`database_id > 4` filter, so the only one that has an id for the system four) and on
`DATABASE_STATUS`; PostgreSQL's `DATABASE_STATUS` reports `pg_database.oid` under the same key so
every engine orders the same way. A database whose id has not been collected yet sorts **after**
those that have, by name — folding a missing id to 0 would sort a whole target's databases ahead
of `master`.

The rows come from `inventory_health.build_database_rows`, **the same builder the fleet page's
Server Detail uses**, so the two tables cannot disagree about a database — including the order. The per-server page
passes no `static_sizes`: the canonical-inventory fallback belongs to the fleet report, which is
the only one with that file.

**System databases are listed, and fixing that was the point.** `DATABASE_STATUS` is
the authority on which databases still exist — without it, a database dropped this morning keeps a
row until yesterday's daily size sample ages out of the window. But its SQL Server variant selects
`WHERE d.database_id > 4`, so it never names `master`, `tempdb`, `model` or `msdb`. Letting it
decide the whole list *deleted* those four from every database table on every page, while
`DATABASE_CHECKDB` went on raising warnings against them: on 192.0.2.115, three databases each
carried "no CHECKDB has ever been recorded" with no row anywhere to attach it to. The rule is now
scoped — a name in `inventory_health.SYSTEM_DATABASE_NAMES` is exempt from drop-detection, because
nobody drops `master` — and the general principle is worth keeping: **a metric's own scope must not
decide what the page is allowed to show.**

## Tablespaces & datafiles — Oracle storage (on `server-metrics.html`)

One row per tablespace, its datafile paths listed underneath, built by
`server_report.build_tablespaces()` from `TABLESPACE_FREE_SPACE`, `STORAGE_DATA_FILE_SPACE` and
`STORAGE_TEMP_SPACE`. The first thing an Oracle DBA looks up was the one thing the page could not
answer: every number was already in the store and rendered as ten sparklines all titled
"Tablespace free space" with the name only in a chart tooltip, plus the datafiles as more cards
saying `15000 MB` with nothing saying which tablespace they extend.

**The section is Oracle's without being told which engine it is looking at.** `TABLESPACE_FREE_SPACE`
has an Oracle variant only, and the datafile rows are keyed on the `tablespace=` field that only
Oracle's variant of `STORAGE_DATA_FILE_SPACE` writes — SQL Server's states `database=`/`file=`/
`used_pct=`, PostgreSQL's states a database *size*. An empty section renders nothing, so every
other engine gets the right page for free. Same rule for temp: SQL Server's `STORAGE_TEMP_SPACE`
names no tablespace, so tempdb cannot become a row here.

| Column | What it says |
| --- | --- |
| Used | Against the **maximum** the tablespace can reach, not against what is allocated today. The collector's own `(99.8% of max)` figure is preferred over recomputing, so the page and the alert cannot round one sample to two numbers |
| Free | `effective_free_mb` — free space **plus** autoextend headroom, which is what a growing segment actually has before ORA-01653 |
| Free now | Free inside the currently allocated files, the first half of the above |
| Autoextend headroom | With the count of files that can actually grow beneath it |
| Allocated / max | What exists on disk against the ceiling |
| Largest extent | What a single allocation has to fit inside |
| Temp peak | `max_used_mb` for a temporary tablespace |

Four rules decide what the row means, and each exists because one of the numbers alone reads wrong:

- **Free-right-now is not what is available.** RBS on 192.0.2.236 holds 2.3 GB free inside 65 GB
  of headroom. Reported alone it reads as nearly full, and the datafile added on that reading was
  never needed. The row therefore leads with the effective figure.
- **Headroom from files that cannot autoextend is not headroom**, so the count of autoextending
  files travels beside it and a tablespace where that count is zero is called out in the header.
- **The largest free extent is what an allocation must fit in.** Free space held in fragments too
  small still raises ORA-01653, which no percentage on the row predicts.
- **A temp tablespace reports its high-water mark**, not its idle usage. Current temp use is near
  zero between sorts, so the peak is what ORA-01652 is measured against.

Built from the raw store rows like `jobs` and `access`, reduced to the newest collection: this is
an inventory of what exists, so a datafile added this morning must appear and one dropped last week
must not linger. A datafile whose tablespace produced no free-space row this run is still listed,
separately — a tablespace missing from `TABLESPACE_FREE_SPACE` is itself the finding.

## The four Oracle sections (on `server-metrics.html`)

Eleven Oracle metrics were collecting with no table anywhere to read one in — they rendered as
chart cards whose item name lives in a tooltip, which is how `SHARED_POOL_FREE` at 9 MB free, the
instance's *only* CRITICAL finding, sat on the page as an unlabelled sparkline among thirty.

All four builders read the **raw store rows**, like `jobs` and `access`: the chart pipeline caps a
metric at `page_rules.charts.max_items` (it dropped 18 of the 28 top-SQL statements) and drops whole
metrics for having too few samples, which is right for a trend and wrong for an inventory. And
none of them is told which engine it is looking at — an empty section renders nothing, so a SQL
Server or PostgreSQL page is unchanged.

### Oracle instance health — `build_oracle_instance`

`SHARED_POOL_FREE`, `LIBRARY_CACHE`, `BUFFER_CACHE_HIT`, `PROCESS_LIMIT`. Two of the numbers are
ratios the collector does not compute, and each is the point of its metric: the library cache
**hit ratio** (`gethits/gets`) says whether SQL is being re-parsed, and **percent of limit** says
how much headroom is left before ORA-00020. Reporting reloads and a raw session count leaves the
reader to divide.

- A namespace nothing asked for has **no** hit ratio, not 0% — folding it would rank the untouched
  namespaces as the worst on the instance.
- The **peak** is what reaches the process ceiling, never the count the collector happened to
  sample, so both are on the row.
- Oracle's `TO_CHAR` writes a sub-one value without its leading zero (`free_mb=.59`). A parser
  requiring a digit first read the smallest pool on the instance as "not collected" — which is the
  one closest to failing. `_leading_float` accepts both.

### Segments & objects — `build_oracle_objects`

Four failures, none of them visible in the tablespace numbers:

| Table | Metric | Why it cannot be inferred from anything else |
| --- | --- | --- |
| Unusable indexes | `INDEX_UNUSABLE` | Not a slow index, an **absent** one: queries silently full-scan and DML raises ORA-01502. `OWNER.INDEX:PARTITION` keys a partition, which is a different piece of work from a whole index |
| Segments near MAX_EXTENTS | `SEGMENT_EXTENT_LIMIT` | Fails with ORA-01631 **while the tablespace still shows gigabytes free** — the one 8i failure a capacity percentage cannot predict |
| Invalid objects | `INVALID_OBJECTS` | ORA-04068 fires at *call* time, not when the object broke: a list of things that will fail on next use |
| Largest segments | `TOP_SEGMENT_SIZE` | The tablespace table answers "is there room left"; this answers **what used the room** |
| Rollback segments | `ROLLBACK_SEGMENT_CONTENTION` | The 8i write-throughput ceiling. **Shrinks and extends count even at a zero wait ratio**: the ratio only counts transactions that had to queue for a slot, so a segment regrowing on every long transaction reports zero throughout |

### Redo & archiving — `build_oracle_redo`

`log_mode=NOARCHIVELOG` means **no point-in-time recovery exists for this instance** — the only
restore possible is to the moment of the last full backup. That is the most consequential fact
about 192.0.2.236 and no page stated it: the value sat inside a `LOG_FILE_SPACE` card titled
"Log file space", a name that on every other server means per-database log usage. The section is
therefore placed **above Backup**, because it is the question the backup verdict is read against.

`summary.pointInTimeRecovery` is its own field so the page does not re-derive the verdict from the
mode string. The unarchived-log count is never shown without the mode: a backlog under ARCHIVELOG
is archiving falling behind and heading for a frozen instance, while under NOARCHIVELOG no group
is ever archived and the same number is normal.

**Selected by item, not by engine** (`_ORACLE_REDO_ITEMS`): SQL Server writes per-database log
usage under the same metric code, and the databases table already renders it.

### Top SQL — `build_oracle_top_sql`

`TOP_DISK_READ_SQL` and `TOP_BUFFER_GETS_SQL`, two lists because they name different problems —
disk reads is the statement making storage the bottleneck, buffer gets is the one burning CPU on
logical I/O, and a statement can top one while being absent from the other. Ranked by **total**,
which is what the instance pays; **per execution** is on the row too, because that is what says
whether the fix is a plan or a caller — 378k reads over 3 executions is one bad plan, the same
total over 4 million executions is a statement doing its job.

The statement text is read with `_tail_field`, not the shared `key=value` parser: a statement is
full of commas and that parser ends a value at the first one, so every multi-column SELECT
rendered as its first column. Both variants write `sql=` **last** for exactly this reason.

## An engine in its own metrics - Oracle and PostgreSQL on both pages (0.28.0)

An Oracle, a PostgreSQL or a MySQL server collects metrics under names of its engine's own. Three rules decide what
such a server shows.

**1. The fleet page quotes each engine's own metrics** - `inventory_health.build_engine_facts`,
carried as the `engine_facts` block and printed in the server's detail, one row per metric:

| Engine | Rows |
| --- | --- |
| Oracle | Sessions and processes · Dead sessions and threads · Tablespace free space · Segments near their extent limit · Pool free memory · Buffer cache hit ratio · Library cache reloads · Rollback segment contention · Invalid objects · Unusable indexes · Indexes · Largest segments |
| PostgreSQL | Role and identity · Transaction ID wraparound · Dead tuples awaiting vacuum · Table bloat · Long transactions · Database activity · Replication · Replication slots · WAL archive · Invalid indexes |

A row is the collector's own words - its item, its value, then the message it wrote, which already
carries the numbers that decided its status. Nothing is re-derived here: a second copy of each
collector's logic would drift the first time one changes. Which rows speak for a metric is stated
per metric in `ENGINE_FACTS`, because "the largest number" is the wrong row as often as the right
one: free space is spoken for by the tablespace with the **least**, an XID age by the **oldest**
database, a ranking by its three largest, an index inventory by its summary row and never its
detail rows. Three states are kept apart:

- **no row at all** for this server - not collected here, and no line is written;
- the collector **ran and returned nothing** - *none found*, which for invalid objects or long
  transactions is the good answer;
- the collector **failed** - the line is the head of its error, with its status.

Every code in `ENGINE_FACTS` is exclusive to one engine, so a SQL Server record gains no row - held
by `tests/reports/test_an_engine_is_reported_in_its_own_metrics.py`, which also holds the three lists that
have to agree (`ENGINE_FACTS`, `HEALTH_CODES`, `inventory_render.HEALTH_BLOCKS`).

On the database row an Oracle database now has a **size** (the sum of its data files - Oracle has
no `DATABASE_DATA_SIZE`) and a **recovery model** (its log mode, `ARCHIVELOG` / `NOARCHIVELOG`),
and a PostgreSQL database has **no compatibility level** where it had `0`.

**2. The per-server page has a tile for each of those questions** (`server_health.AREAS`):

| Tile | Metrics | Shown |
| --- | --- | --- |
| Sessions and processes | `PROCESS_LIMIT`, `PROCESS_DEAD_WEIGHT` | Oracle |
| Tablespaces | `TABLESPACE_FREE_SPACE`, `SEGMENT_EXTENT_LIMIT` - the tablespace with the least free | Oracle |
| SGA memory | `SHARED_POOL_FREE` (the shared pool only), `BUFFER_CACHE_HIT` | Oracle |
| Rollback segments | `ROLLBACK_SEGMENT_CONTENTION` | Oracle |
| Invalid objects | `INVALID_OBJECTS`, `INDEX_UNUSABLE` | Oracle |
| Transaction ID wraparound | `POSTGRES_XID_WRAPAROUND` | PostgreSQL |
| Vacuum and bloat | `POSTGRES_VACUUM_HEALTH`, `POSTGRES_TABLE_BLOAT` | PostgreSQL |
| Long transactions | `POSTGRES_LONG_TRANSACTIONS` | PostgreSQL |
| Invalid indexes | `POSTGRES_INVALID_INDEXES` | PostgreSQL |

They are marked `only_when_collected`: the tile exists where the metric does, which is how the
Oracle sections lower on the page already stay off a SQL Server page - the builder is never told
which engine it is looking at. `lowest_is_worst` turns the last tie-break round for an area that
counts what is *left*.

**3. "Not collected" is said only where something could have been collected.** The thirteen
original tiles stay on every page, and now read one of three things when they have no row:

| Tile says | When |
| --- | --- |
| `OK` · *none found* | the area's collectors report only trouble (`empty_is_ok`: Blocking, Long-running queries, and the engine tiles for invalid objects, long transactions, invalid indexes) and the metric's own freshness says it ran clean. Oracle's and PostgreSQL's blocking collectors write a row only when something is blocked; SQL Server's write a zero row |
| *no such metric* | every metric of the area is a SQL metric and none of them fits this target - TempDB on PostgreSQL, the Agent's jobs on Oracle. There is no collector to go looking for |
| *not collected* | anything else: a metric fits the target and produced nothing, or the area is fed by the operating system (CPU exists on every server; with no host login it is simply not collected) |

Read on the real store, one server per engine: an Oracle 8i server's 13 tiles, 8 of them without
a reading, became 18 with 6; a PostgreSQL server's 13 with 6 became 17 with 4; a SQL Server's 13
stayed 13, with the same values (Backup, which is decided by policy, is left out of the count).

**Not done:** an Oracle from 9i on has no `TABLESPACE_FREE_SPACE` collector at all (an 8i file;
`PROCESS_LIMIT` has a 9i-and-later variant since 0.30.0), so its page gains what it collects and
no more; MySQL is untouched; the
index and SLA pages are as they were.

## Which rows a level report is allowed to mark as reported

The warning and critical reports both read **unreported** rows only (`daily_report_created = 0`),
which is what stops the same finding being sent every three minutes. What a report may then mark
is narrower than what it fetched, and getting that wrong loses alerts silently.

The sweep after it - the rows of its scope that fell out of the window, marked so they are not fetched back - reads
**one window below the cutoff**, not all of history. A row older than the
cutoff is never fetched again by a pass with the same window, marked or not.

`create_metric_report_for_level` fetches **every** status in its freshness window, then renders
only the statuses belonging to its level (`_rows_for_level`). It marks only what it rendered: a head blocker goes
CRITICAL just before the warning report runs, and a warning run that marked its whole fetch would leave the critical
report a minute later with the milder rows collected since. Two rules:

- **Mark what you reported, by `result_id`** — `level_rows`, not the fetch. `health_rows` is
  excluded too: it carries every row of an unhealthy target, including its OK ones.
- **Sweep the backlog older than the freshness window**, still by scope. A row that has aged out
  can never be reported by any level again, so clearing it is what stops `unreported_only`
  dragging ancient rows back in. The bound is the
  window start, not the newest row fetched; everything *inside* the window still belongs to
  whichever level's report has not run yet.

`create_metrics_reports` - the all-levels report a person asks for, `/spbot_report_hourly_metrics` in a chat - marks by the
first rule alone: the rows its reports told. It reads the newest collection of each metric, so a finding that ended before
that is in none of its texts and stays unmarked, for the scheduled report of its level to tell.

## What "this database is online" means

`DATABASE_STATUS` is collected for every engine and each words the answer differently: SQL Server
reports `sys.databases.state_desc` (`ONLINE`) and PostgreSQL follows it, while Oracle reports
`v$database.open_mode`, whose healthy values are `READ WRITE` and `READ ONLY`.

The rule is `dbabrain.lib.inventory_render.is_database_online()`, in `lib` because the fleet page's
`online/total` count, the per-server database table and the summary's "Databases not ONLINE" line
all decide it, and two pages disagreeing about one database is worse than either being wrong
alone. The page's own JavaScript carries the same list as `ONLINE_STATES`; a test asserts the two
match rather than trusting them to stay in step.

## How far back a block looks (2.11)

A first-level block that looks back says how far: a setting of the block, declared with it (`lib/report_blocks.py`), written to the store by a
build (`report_block_settings`) and read from there. The page puts it into the block's head - *last 30 days* - and no template and no builder
states one.

| Page and block | As shipped |
| --- | --- |
| `inventory` `came_and_went` | 24 h, an `event` 3 days |
| `inventory` `refused` | 30 days; from `least_servers` 2 on |
| `server_metrics` `workload`, `latency` | 2 days; the connection probe (`INSTANCE_STATUS`) 24 h |
| `server_metrics` `query_store_findings`, `diagnostics` | 24 h |
| `server_metrics` `refused` | 30 days |
| `server_metrics` `incidents` | 7 days, no more than the page's own window: a longer one is told in the head |

`dbabrain db report-pages` lists them; `dbabrain db report-setting --page server_metrics --block refused --value 1209600` sets one, `--for` a
metric or a kind of alert gives that one its own, `--shipped` takes yours back. **The shipped value and yours are two columns**: a build or an
upgrade writes the first and never the second. Until 2.11 the periods stood in `reports_config.json` (`page_rules.read_back_seconds`,
`alert_history.shown_seconds`); `upgrade-config` takes them out, and names the command for each that was not the shipped one.

How far back a *collector* reads is a setting of the metric and never shorter than the time between two reads.

## Refused — who tried to get in (2.11)

On `server-metrics.html`, the block `refused`: a row an address, way (the engine, SSH, Windows) and kind (*failed login*, *refused connection*:
a packet that is no login, a handshake that failed, an instance that is starting; *failed logon* of the host), with how often, the accounts that
exist, how many names no account has - never the names -, why, first and last. On `database-inventory.html`, the block of the same name: the
addresses that at least `least_servers` servers refused, with which servers, which is what tells a scan from one program with an old password. An
instance and its host are one server. Shown on both, alerting nobody.

**One attempt counts once.** A host is read every hour over the last 24, so the stored rows cannot be added up: seven reads that each said 12
were the same twelve. `SECURITY_FAILED_LOGINS` and `SECURITY_HOST_LOGONS` say how many there were in each hour (`by_hour=2026-12-30T09x12`, UTC),
and an hour counts as the most that any read saw of it (`lib/refusals.py`). Rows stored before that have no hours and are not counted; the block
says since when it is whole, and which log was not read.

## Scheduled jobs — what this instance runs on a schedule (on `server-metrics.html`)

One table, both engines, fed by `SQL_AGENT_JOB_INVENTORY`: SQL Server Agent jobs come from
`msdb`, Oracle's from `dba_jobs` (8i / DBMS_JOB) or `dba_scheduler_jobs` (10g+). Its own section
for the reason the linked-server and access tables have one — a job is not a time series, the
metric is collected every hour (once a night before 2.11), and the chart pipeline has nothing to draw of it. The
page could report a server perfectly healthy while the nightly job producing its backups had been
failing for a week.

Its head says as of when it was read. It is a folded section that opens by itself when a job is failing — the same rule the backup,
linked-server and Query Store sections above it use.

| Column | Where it comes from |
| --- | --- |
| Last outcome | `sysjobservers.last_run_outcome`; on Oracle, the job's `state` (10g+) or whether `failures` is 0 (8i) |
| Job | Job name, with its `syscategories` category (SQL Server) or `job_class` (Oracle 10g+) beneath it. Two Oracle-only notes appear here when they apply: the consecutive-failure count (the scheduler breaks a job at 16) and 8i's `schema_user`, shown only when it differs from the submitting `log_user` — a job resolving against a different schema than its owner is how "it worked yesterday" starts |
| Command | Its own column. The first step's `sysjobsteps.command` (SQL Server, with `step 1 of N` beneath it) or the `what` / `job_action` PL/SQL, truncated to 200 characters — enough to recognise the job, not to review its code |
| Schedule | msdb's `freq_type`/`freq_subday_type` decoded into words (`daily at 00:00:00, repeat every 1 hour(s)`); on Oracle the `interval` expression or `repeat_interval` |
| Next / Last run | Next: the Agent's own `sysjobactivity.next_scheduled_run_date`, or `sp_help_jobactivity` for a login refused it; `sysjobschedules`, up to 20 minutes behind, only where the activity says nothing. Last: `sysjobservers`, the run the outcome is of, however long ago; for a login that reads `sysjobhistory` alone, `none kept` where it holds no run. `next_date` / `last_date` on Oracle |
| Duration | Whichever of the three the engine gave, labelled: SQL Server's worst run of the **last 7 days** (`longest, 7d`), Oracle 10g+'s `last_run_duration` INTERVAL (`last run`), 8i's `total_time` (`total, lifetime`). A job whose window holds no history reports `n/a` and the cell stays empty — reading that as 0 would rank the never-run jobs as the fastest ones |
| History | SQL Server: attempts, successes and failures over the **last 7 days** from `sysjobhistory` (`step_id = 0`). Oracle scheduler: `run_count` / `failure_count`, which are **lifetime** counters. Each row states the window it covers — averaging the two would invent a comparison the data does not support |
| Owner | `SUSER_SNAME(sysjobs.owner_sid)`; `owner` (10g+) or `log_user` (8i) on Oracle |

Four things about this section are deliberate:

- **Only enabled jobs are rows.** The disabled ones are a count in the header. A job that is
  switched off is not a schedule, and listing it beside the live ones stops the table being the
  answer to "what runs here". They stay in the *metric*, though — `inventory_health.py` builds
  `disabled_jobs` from exactly these rows, so filtering them in the SQL would empty that block
  with nothing reporting an error.
- **Failing jobs sort first**, because that is why the table is opened.
- **Every field the metric collects has a place on the page.** The message is the only carrier
  between the SQL and the table, so a field parsed into the payload and then never rendered is
  indistinguishable from one that was never collected — the section spent its first week showing
  `—` in every column because the enriched SQL had shipped and nothing on the page read it.
- **`command` is the last key in every variant's message, and the parser reads values up to the
  next known key.** A job step is full of commas and equals signs; the shared `_message_kv` parser
  ends a value at the first comma, which would render a job as running something it does not run.
  The parser also has to cross newlines: an 8i `dba_jobs.what` is the PL/SQL block as submitted,
  and a pattern that stops at end-of-line made the field go *missing* rather than truncated.

## Access — who can reach this instance (on `server-metrics.html`)

Two tables in one folded section: **Instance logins** and **Database users**. Its own section for
the reason the linked-server table has one — a principal is not a time series, and the questions
brought to this page ("who has sysadmin here", "which user has no login behind it") cannot be
answered by a chip that says OK.

| Table | Metric | One row per |
| --- | --- | --- |
| Instance logins | `SECURITY_SERVER_PRINCIPALS` | server principal: type, disabled, server roles, notable server-scope permissions, default database, password age, `check_policy` |
| | | **Every login on the instance, disabled ones included.** They are listed with a `disabled` flag rather than hidden — a disabled sysadmin is still an account somebody can re-enable — and the section header says how many, so "31 logins" is not read as 31 usable ones. |
| Database users | `DATABASE_USER_PERMISSIONS` | (database, user): type, the login it maps to, database roles |

`SECURITY_SERVER_PRINCIPALS` exists because `SECURITY_LOGIN_HEALTH` is **exception-based** — it
reports the logins with an old password, a long session, failed attempts or dormancy, plus a
summary row. A healthy login never appears in it, so it can never answer "who can connect". The
new metric's status is always `OK` on purpose: it is the list, and the alerting on the same
principals already belongs to login-health and failed-logins. Grading `sysadmin` as WARNING would
raise one on every instance in the estate, for `sa` and the engine's own service accounts, for
ever.

**`ORPHANED` is the row worth the section.** A database user lives inside the database, so it
survives a restore — but it carries the *source* instance's SID, so it resolves to no login on the
target until one is created with that same SID. Nothing else on the page can show this: the
database is ONLINE, its size is normal, its backups are fine.

`HIGH` marks a role or permission that can change who else gets in — `sysadmin`, `securityadmin`,
`serveradmin`, `setupadmin`, `CONTROL SERVER` at server scope; `db_owner`, `db_securityadmin`,
`db_accessadmin`, `db_ddladmin` at database scope. It is read from the metric's own
`HIGH_PRIVILEGE` marker **or** re-derived from the role list, so a bundle collected by an older
metric build still sorts and colours correctly.

Both metrics separate their fields with ` | ` and their list members with `,`, which the shared
`_message_kv` cannot parse: it ends a value at the first comma, and `re.findall` then resumes past
everything that value swallowed. `_pipe_fields` splits on the pipe first; `_bracket_list` reads a
`key=[a,b,c]` field straight off the message. Without the second one,
`roles=[db_datareader,db_datawriter,db_ddladmin]` rendered as a plain reader — the one row an
operator would stop on, shown as the one kind that is harmless.

Rows are ordered orphaned first, then privileged, then alphabetically, and the section opens
folded unless something is orphaned.

## Protection — who can take this server's files (both pages, 0.38.0)

One block per server, built once (`reports/protection.py`) from the newest read of
`SECURITY_DATA_ENCRYPTION` and `SECURITY_HOST_ADMINS` (docs/04) and carried through the inventory's
overlay (`protection`), so the fleet page and the server page render the same block.

| Part | Shows |
| --- | --- |
| Findings | a production instance on an edition not meant for production; databases (Oracle: tablespaces) whose data is not encrypted at rest, as one line with the engine's way to turn it on; a TDE certificate dbabrain's vault does not hold; an Oracle auto-login keystore on the database host |
| Changed at the last read | the change rows of the newest read, with their status - they are also in the level reports, once |
| Data files | each database's state in the engine's own word, the algorithm, what protects the key, its thumbprint - and, for a thumbprint, whether the certificate vault holds it |
| Administrators on the host | accounts by what makes them one (a rule of `sudo`, a socket of root's, a group, uid 0), the sshd / Remote Desktop settings, the keys that open each account and what limits them, which account read it and who signed in - and each section that could not be read, with its reason |

The server page prints every row in a folded section (open when there is a finding or a change).
Two cards of the fleet report come from it - *production instance(s) on an edition not meant for production* (warn) and *data
files not encrypted at rest on N server(s)* (info) - drawn on the page by `page_rules.fleet_cards`, always in the Markdown.

**It shows what was read and says what was not.** A certificate is *in the vault* only when the
vault was read and holds that thumbprint; when the vault could not be read the cell says so. A
metric that failed prints the collector's message instead of an empty table - never *not
encrypted*. A server with neither metric and no finding has no block.

**The edition against the environment.** The edition is the one `INSTANCE_STATUS` reads;
the environment is the instance's in `db_instances.json`; which environments are production and
which editions are not meant for it is `SECURITY_DATA_ENCRYPTION`'s
`report_policy.edition_rule` (`production_environments`, `non_production_editions` - an edition is
matched as a whole word). Without the rule nothing is a finding.

Nothing in the block is graded: the rows are OK by design, and turning encryption on is a decision
per server, outside 0.38.0.

## Volumes — how large the storage is and how full (on `server-metrics.html`)

The Disk space tile reduces a whole host to one percentage. On `192.0.2.250` that percentage is
`28%`, green, and true — the fullest of its two volumes is a 2 TB data disk at 28.4%. What the tile
cannot say is that the other volume is 199 GB, or that 28% of the first one leaves 1.4 TB of
headroom while the same percentage on the second would leave 143 GB. **Size is what turns a
percentage into a decision**, and it was collected all along: `total_gb`, `used_gb`, `free_gb`,
`filesystem` and the device or volume label ride in the message of both
`dbabrain/metrics/collectors/os/windows/003_os_disk_usage.ps1` and `dbabrain/metrics/collectors/os/linux/003_os_disk_usage.sh`.
The report parsed out the percentage and discarded the rest.

`server_report.build_volumes()` renders one row per volume, fullest first: size, used, free, used %
with a fill bar, and which collector answered. It reads the **raw store rows** reduced to each
metric's newest collection (like `linkedServers` and `queryStore`) — a volume is an inventory of
what exists now, so one unmounted this morning must stop being listed.

**Two sources, merged per volume** (`VOLUME_SECTION_CODES`), because each covers a host the other
cannot:

| Source | Metric | The hosts it is the only answer for |
| --- | --- | --- |
| `OS` | `OS_DISK_USAGE` | Anything with no database on it — the Ubuntu worker, the four Service Fabric nodes. Also the only source of file system and device. |
| `engine` | `STORAGE_DISK_FREE_SPACE` | An instance whose `disabled_collector_types` turns `cmd` off (`192.0.2.253`), or one with no OS credential. |

Three things about this data are easy to get wrong, and each is a test in
`tests/reports/test_server_report_volumes_section.py`:

- **The same Windows volume arrives twice.** `sys.dm_os_volume_stats` returns the mount point `C:\`
  and `[System.IO.DriveInfo]` is trimmed to `C:`. `_volume_key()` drops a *trailing* separator only
  — on Linux the root mount **is** `/`, and trimming that would merge root into its neighbour. The
  OS row wins a shared volume; it is the one that knows the file system.
- **`OS_DISK_USAGE` is not only volumes.** Throughput, IOPS and queue length share the metric code
  and have no size; they belong to the Storage activity area and are excluded by name plus a
  "reported a `total_gb`" check. So is `disk_perf_counters`, the Windows note that they could not
  be read, which no tile shows. The names are one list, `server_series.OS_DISK_NOT_A_VOLUME_ITEMS`,
  read by the inventory, the tiles and the volume table alike.
- **A size the host does not know is not a size of zero.** A SQL Server too old for
  `sys.dm_os_volume_stats` falls back to `xp_fixeddrives`, which returns free space and
  `total_gb=unknown` — all three volumes on `192.0.2.253` read that way. Those rows are listed
  (free space is the column that decides anything), and the **host-level ratio is withheld** rather
  than computed over a partial sum: the header says `N with no size reported` instead of a
  percentage that understates the machine.

## Files - every physical file of the instance (on `server-metrics.html`)

*Volumes* says how full a disk is; this says what lies on it: `reports/server_files.py` (`build_files`) makes one table of the newest
`DATABASE_FILE_INVENTORY`, a row a file - database, kind, filegroup or tablespace, path, size, used, free, the step it grows by, the
largest size it may have and how much of that it has reached, state. A heading sorts (the largest first; what has no figure stays
last), and three filters narrow it by database, kind and group.

- **It grades nothing.** The share of the largest size is a figure; whether it is a finding is told by the metrics that judge a
  filegroup, a tablespace and a log.
- **Not read is not zero.** A database the login may not enter keeps its files, with *not read* for what is used, and is named above.
- **No sum of the kinds**: a redo member and a control file are kept more than once on purpose, and a PostgreSQL tablespace's folder
  holds the databases listed beside it.
- **PostgreSQL is told as folders**, and the section says so.

## The lists of a server - the state of its host and of its instance (on `server-metrics.html`, 2.9)

A metric that lists what exists was drawn as a chart an item, the first `page_rules.charts.max_items` of them: 24 of the 114 services of one
server. Such a list is a table of its own, whole (`reports/server_tables.py`), and which metric has one is `reports_config.json`
`server_tables`, in the order the page draws them - **a list more is an entry there, with no code**:

| Table | From | What it says |
| --- | --- | --- |
| Instance: where the memory is | `PERFORMANCE_MEMORY_PARTS` | each part of the engine's memory, largest first: its size and share, its average day since the restart, its last 24 hours |
| Host: services running | `OS_SERVICE_INVENTORY` | each service, how it starts, its memory and CPU |
| Host: containers | `OS_CONTAINER_INVENTORY` | each container, running or not: image, state, health, as whom it runs and whether that is root on the host (2.11), limits, ports |
| Host: what starts by itself | `SECURITY_HOST_AUTOSTART` | each service, task, Run entry, unit, timer or cron line outside the system's own folders: its program, as whom it runs, who could replace it; the others one row a section |
| Host: open ports | `SECURITY_HOST_LISTENERS` | each port, where it listens, who the host's own firewall lets in (2.11), the program that holds it; one a container publishes is one row, the container's (`one_row_by`) |
| Host: where it calls out to | `SECURITY_HOST_CONNECTIONS` | each address that is no private one, by the program that calls it, and each port it calls on private addresses; a watched address first |
| Host: who is signed in | `SECURITY_HOST_SESSIONS` | each open session: whose, what the account may do, for how long untouched, the programs in it |
| Host: credentials kept here, and what guards them | `SECURITY_HOST_CREDENTIALS` | each service, task, pool or file that holds a password, and each guard of the memory |
| Host: its own accounts | `SECURITY_HOST_ADMINS` | each account of the host's own (Linux: with a shell): switched on, administrator, its password's age, its last sign-in; one switched off and still an administrator first (2.11) |
| Host: firewall, antivirus and ways in | `SECURITY_HOST_DEFENCES` | each thing that guards the host, and whether it is on |
| Host: what the antivirus found | `SECURITY_HOST_THREATS` | each finding of the last 30 days: what became of it, where, by which program; one that still stands first |
| Host: shared folders | `SECURITY_HOST_SHARES` | each share, and whether anybody on the network may write to it |
| Host: failed logons and log events | `SECURITY_HOST_LOGONS` | who failed to log on, from where, how often; logs emptied, services installed |
| Instance: how it is guarded, what it opens | `SECURITY_INSTANCE_DEFENCES` | how somebody gets in, what is written down of it, the ways to the host and to other servers |
| Instance: failed logins, and from where | `SECURITY_FAILED_LOGINS` | each login that was refused in the last day (over weeks: *Refused*, below), by the address it came from: how often, when last, why (2.11, SQL Server) |
| Host: who administers Analysis Services | `SECURITY_ANALYSIS_SERVICES` | each member of its role, and who is an administrator of it without being one (2.11); a host without the service has no such table |
| Instance: rights given on a database | `DATABASE_USER_PERMISSIONS`, its rows of unit `grant` (`units`) | each right on a database as a whole: PostgreSQL, MySQL, and what Oracle gave PUBLIC (2.11) |
| Instance: who holds the highest rights | `SECURITY_PRIVILEGED_ACCESS` | each grant: the right, its holder, the state of the account |
| Instance: settings | `SQL_CONFIGURATION` | each setting read, its value in use |

```json
{"key": "ports", "title": "Open ports", "metrics": ["SECURITY_HOST_LISTENERS"], "changes": ["SECURITY_HOST_LISTENERS_CHANGE"],
 "sections": ["listen", "dynamic", "published"],
 "columns": [{"field": "port", "label": "Port", "number": true}, {"field": "program", "label": "Program"}],
 "remarks": [{"when": {"protocol": ["tcp"], "port": ["23"]}, "text": "Telnet: passwords in the clear."}]}
```

- **A column** is the row's `item`, `value`, `unit`, `status` or `message`, or a `key=value` of its message. One that no row has is not drawn.
- **Which rows**: all of its metrics', or those of the `sections` or of the `units` (`metric_unit`) it states. With `units`, a server that has no such row has no table.
- **Where it stands**: under the section of the page it states (`under`: the code of a block, `memory`, `databases`, `jobs` ...), or with
  the others near the page's end where it states none. The memory's stands under *Memory*, and the link there opens it, as `#table-<key>` in the address does.
- **A remark is advice and grades nothing**: said of the rows every field of `when` holds for (a whole word, case aside), which come first. As
  shipped: the print spooler and remote control programs on a database server, ports of old protocols, `xp_cmdshell` on, a host with no
  firewall in force or with nothing that looks for malware, Windows and Linux alike.
- **What changed** in the page's span stands under the table, from the metrics in `changes`. Nobody is alerted of it: these metrics are `LOGGING`.
- **Not read is said**: a section the login could not read, a collection that failed, each with its reason.
- A heading sorts, a word finds. The metrics of a table are drawn there and no more as status chips.

`lib/server_tables.py` says what each field means and refuses one that is not a field, by name; `upgrade-config` (`report-texts`)
writes the shipped tables into a file that states none, and an empty list is a page without them.

## Disk latency and page life expectancy - judged on the last hour of stored rows (both pages)

**The rule**: the collector and the alert reports alert on the instant and
never read the store; the inventory and the server page read only the store, and may judge a metric
differently from the alert. Two metrics were graded by the *report* on their newest row, and for both
that row answers the wrong question:

| Metric | The newest row is | Judged now on |
| --- | --- | --- |
| `PERFORMANCE_IO_LATENCY` | the average **since the engine started** (`sys.dm_io_virtual_file_stats`, `v$filestat`) | the file's counters differenced over the **last hour**, the slower of read and write, each direction only with at least 20 I/Os - shown, not graded. The chart draws one point a collection interval that has them; a quiet file may have the hour's figure and no point, and the range said under the chart counts both |
| `PAGE_LIFE_EXPECTANCY` | one reading of a gauge, every 10 minutes | the **last hour's average** - the same 2000 / 300 s rule |

**The page grades page life expectancy only** (the `judged_metrics` with a `warning`). Disk latency's
figure is read as below and *shown, not graded*: each engine's interval metrics grade the same counters, on at least
100 reads and only when two intervals in a row are slow. A finding on a disk is their row on
both pages. A `warning` or `critical` left on that entry of `page_rules` is refused by name; `upgrade-config`
(`report-texts`) takes them out. Oracle 10g+ grades its own last interval, and its row holds the severity most of the
hour's samples had. SQL Server's data-file *writes* are graded by no engine metric: `OS_DISK_LATENCY_INTERVAL` reads
the volume under them.

Measured the day it was written, on the fleet page's findings: one server's eleven CRITICAL files
(the worst a data file at 72.95 ms, its average since a restart eight days earlier, and 2.3 ms over
the hour) became four WARNING tempdb data files (writes 26 - 43 ms over the hour, 54 - 67 over the
day); two other servers' 43 and 2 findings went; and two files at 1,752 ms and 223 ms over the last
hour, on two more servers, appeared - their since-boot averages had kept them off the list.

The latest interval and the last 24 hours are printed beside the graded hour (the tile's second line,
and the first sentence of each problem's detail), and so is the since-boot figure - labelled, never
graded. The chart draws one point per collection interval instead of the running average. No pair
(a restart in the hour, a single collection) is no grade - *no interval yet* - never the since-boot
average. The arithmetic is `interval_rates`; the windows, the gate and the sentences are
`dbabrain.lib.report_windows`, read by `server_series._apply_report_window` (the server page) and
`inventory_health._windowed` (the fleet page's findings and its PLE column), which loads one day of
the two metrics' rows.

**The server page's Disk latency tile reads each engine's interval metrics instead (2.2).** The windows
above are what the chart and the file's line show; the tile, and the problem list of both pages, take
the metrics whose collectors grade an interval: PostgreSQL `POSTGRES_IO_READ_LATENCY_INTERVAL`, SQL Server
`PERFORMANCE_IO_LATENCY_INTERVAL` and `SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL`, Oracle
`ORACLE_FILE_READ_LATENCY_INTERVAL` - a selector's `engines` names whose it is. Never a fallback: a server without its engine's interval rows reads *not
collected*, and the detail names them (*no row of POSTGRES_IO_READ_LATENCY_INTERVAL for this server*) - as every
tile with nothing to read now does. Its threshold and note are each engine's rule (`page_texts.areas.disk_latency`).

Neither the collector nor the hourly alert reports changed: `PERFORMANCE_IO_LATENCY_INTERVAL`
(two reads 10 s apart inside one run) is still what alerts on a stall as it happens.

**CPU, the disk queue and the wait sample - the severity that held.** These the
collector grades itself, from one sample: `OS_CPU_USAGE[cpu_usage]`, `SYSTEM_CPU_MEMORY[cpu]`,
`OS_DISK_USAGE[disk_queue_length]` and `PERFORMANCE_WAIT_STATS`. Their thresholds are the
collector's, per metric and per server (`metric_overrides`), so the pages do not
re-grade the values: they read the severity the collector **stored on each sample** of the last
hour and keep the highest one **at least half of the samples reached** (`held_severity`), and never
just one sample when there are several. CPU is read once an hour, so its hour holds two readings. One CPU
sample at 96 % among five at 20 % is OK; four at 92 % and two at 30 % are CRITICAL though the
newest is calm. The samples hold their grade, and a `severity_map` marks the tile *silenced* rather than lowering it (next section). The value shown is the hour's average; the tile's source line and
the problem's detail carry the hour and the day (average, peak, samples not OK). The wait sample
names a different top wait in each collection, so it is read per collection across its items and
can only **lower** a finding the hour did not hold - it has no item of its own to raise. On the
fleet page a CPU or disk queue the hour held joins the problem list even when its newest sample was
OK.

**A sample gives way to the interval (2.10.0).** `OS_CPU_USAGE[cpu_usage]` is one second an hour, taken while dbabrain's own collection
runs: 76 % on a tile whose hour was 42 %. Its rule in `judged_metrics` names what it is `superseded_by`, `OS_CPU_BUSY_INTERVAL`, which
reads the whole time between two collections. Where a server has a reading of that, on both pages, the sample is drawn and judges
nothing: no tile, no problem, no incident. Minutes after a restart there is no interval yet: the tile shows the sample and says *one
sample, not judged*. A server without the interval metric, or whose last one is older than `stale_after_seconds.server`, is judged as before.

What stays on the newest row, on purpose: blocking, long-running queries, disk space, backups,
availability, the error log - their question is *what is true now*, and the newest collection is
the answer to it.

## Alerts that are over - what came and went (both pages, 2.11)

A deadlock at 08:02 is no answer to *what is wrong now* at 09:00, and is what a reader has to know. *Recent incidents* on the
server page and *Came and went* on the fleet page say it. The first was read from the chart's points until 2.11: seventeen
samples to a point, the last one's status kept, so one server's page showed none of its eight deadlock alerts of a morning; and an
item written only while its condition holds (a blocked session) left with its whole history the moment it cleared.

**Read from the stored samples, by what the metric's alert is.** The metric says it: `report_policy.alert_kind` in
`metric_definitions.json`, one rule for both pages in `lib/alert_history.py`:

| `alert_kind` | What an alert row says | How the pages tell it |
| --- | --- | --- |
| `state` (a metric that states none) | it was so at the read, and until the next one: a full disk, a blocked session | *ongoing*, or *cleared* with when it began, when it was over and how many times |
| `event` | it happened, once, since the read before: a deadlock, an OOM kill, a promotion, a restart | *happened*, so many times. A later OK takes nothing back, so it has no end |
| `instant` | it was so in the second it was read: a wait sample, one second's CPU | *ongoing* while the page's own rule finds it (`judged_metrics`), else a *peak* |

An item that `page_rules.judged_metrics` judges over a window is an instant, whatever its metric says. Which kind a metric is of,
asked in this order: is the alert still true of the past when the next read is OK (event)? does the row speak of one second, with
no length of its own (instant)? else it is a state. `upgrade-config` (`report-texts`) states the shipped kind where a node's
metric has none; a word that is no kind stops the page by the metric's name.

**A peak nobody was alerted of is told too.** The interval metrics (`SUSTAIN_INTERVALS`) alert on what lasts two intervals, so
fifteen minutes at 100 % CPU are stored OK. Their message says the newest interval's own grade, `sample_level=CRITICAL`, and the
pages read it there. `MEMORY_GRANTS_PENDING` says it of more than five queries waiting at one of its two reads. Page life expectancy is graded by the page, by value, and a dip of one reading is a peak the same way. Rows
stored before 2.11 say no `sample_level`: their peaks are not known.

**How long** is the period of the block that lists them (`incidents`, `came_and_went`), counted from the last sample: as shipped the
server page tells all it holds (7 days), the fleet page a day of states and peaks and three days of events. A metric may state its
own there (`db report-setting --for <metric>`). The fleet page counts over that time, a row a server and
metric (`items`: how many of its items), at most `rows.fleet`, the worst first.

**Left out:** what still stands, on the fleet page (it is in the findings); a failed read of a metric (*Metrics currently failing*
has those) except where the failure is graded CRITICAL - `INSTANCE_STATUS`, *no answer*; a backup's age the policy grades; a
sample another metric is judged in the place of; on the fleet page an alert that a `severity_map` tells nobody (the server page marks it
*silenced*); and metrics read too seldom to have a before and an after. Nothing here counts in a severity or a score.

A chart's point keeps the **worst** status of its samples since 2.11, not the last.

## Health-area tiles: a value that breaks the rule printed beside it

Every area tile states the rule that decided its status, and is coloured by the grade, also where a `severity_map`
lowers the alert of it on one server. The collector stores the grade; `server_health.mark_silenced()` reads the
server's **current** map from `db_instances.json` (`lib.severity_map.alert_level`) and puts `silencedTo` - the level
the alert is told at - on each series entry it lowers. The tile then carries a `silenced` badge and a line saying
*graded X; its alert is told at Y by a severity_map*; each problem item carries `silenced → Y`. A map that raises a
level is no mark. The fleet
page reads the same: `inventory_health.build_metric_problems(metrics_config=)` marks each finding, its Status column
counts a server's silenced findings (`model.silenced`), and a Priority Attention line says
`[silenced: alert at Y]`. **Where every critical finding of a server is silenced, the verdict and the fleet's Status say
*all silenced* beside CRITICAL** (`server_health.all_silenced`), the Critical and Warning figures say how many of
them are, and the fleet's KPI how many servers: graded as it is, and told to nobody. Lifting a map shows at the next
page build.

A row stored before 2.4 holds the lowered status, with a note in its message (`Policy: severity remapped
CRITICAL->LOGGING by metric_overrides.`): `health_model.downgraded_from()` reads the severity the remap removed, and
the tile keeps the stored status with a dashed border in that severity (`downgradedFrom`) and the same badge.

Area member
selection orders by `(severity, downgraded severity, priority, value)`, so a
silenced finding is not hidden behind a genuinely healthy neighbour (`OS_CPU_USAGE` carries load
average beside CPU percentage, and `load_average 0.89` is a true, useless answer to why the tile is
marked).

## Capacity forecast — when does this run out

One row a volume: free now, what a day takes, in how many days it is full. The rows are those of the metric `OS_DISK_DAYS_TO_FULL`
([`04_metrics_engine.md`](./04_metrics_engine.md)), which alerts by the same number. Until 2.11 the page made a forecast of its own beside the
metric's, and of one disk the two said 31 days and 7,776; a host without SQL Server had none that told anybody.

- **By the free space of two weeks, one read a day**: whatever fills the disk counts, and a backup written and deleted every night does not.
- **The median of every pair of days**, not a fitted line: one step of 300 GB would decide a line's direction.
- **A cleanup is not room that keeps coming.** A rise of over 5 % of the volume, and five times what a day usually moves, once in the period: the
  pairs of days that span it are left out, and the row names the day. Twice or more is how the disk is used, and what is left over the whole
  period counts. Some gigabytes that come free are neither.
- **Refuse to guess.** Under seven days of history there is no forecast, and the row says that: "never full" of two samples is the most dangerous
  thing this table could say.

Horizons and per-volume reserves live in `data/capacity_policy.json`: 30 days WARNING and 7 CRITICAL as shipped (90 and 30 before 2.11, when
nobody was alerted by them; `upgrade-config` brings those two over and leaves any other). "Full" means reaching the reserve, not zero.

## Reading a report as it was on a past date

All three pages answer `?date=YYYY-MM-DD`; see [`12_webhost_app.md`](./12_webhost_app.md) for the
resolution rules. The inventory gets it free (it is published per run under a stamped name); the
other two keep stable names, so each run also writes one dated copy per calendar day via
`dbabrain.lib.report_archive.archive_daily()` — the page **and** its series files, since reading
the page at a past date means fetching that date's series, not today's.

Adding a new published file that should be readable by date? Archive it in the same pass, or
`?date=` will silently serve today's build under a past date's URL.

### How long the dated files are kept

`dated_pages_retention_seconds` in `reports_config.json`, in seconds, a day (86400) at least; not stated, all of them are kept.
The scheduled build removes what is older after it has written its pages (`report_archive.past_retention`), and its result says
how many files and bytes went (`dated_files`): the fleet page, its Markdown and the health overlay of each run, and the day's copy
of every other page and of its data. A file is old by the date in its name **and** by its own time, so a day built again is as
young as its build. The newest of each name stays whatever its age, a page without a date is never touched, a file this tool did not
write is never one of them, and nothing is removed while a lockdown is on. In the console a change to it asks for the admin and the
password: it decides what is deleted.

### Backfilling days that were never archived

The dated copies only start existing the day archiving is switched on, so earlier days are
unreachable. The data is not missing — `metric_results` is append-only — so those days can be
re-rendered from the rows collected at the time:

```bash
python -m dbabrain.reports.cli --config config.json backfill-dated-reports \
    --date 2026-08-01 --date 2026-08-02 --days 7
```

It runs the same builders with the window **closed at the end of that day** (`as_of`), which is
what `?date=` means everywhere else. Two rules keep it safe against a live report directory:

- **It never writes a live file name** (`archive_only`) — only `YYYYMMDD_<name>`. A backfill that
  touched `server-metrics.html` would publish a past day's data on the URL read as "now".
- **It never files store reports.** Re-inserting a past day's index findings would re-alert on
  things dealt with days ago. `created` therefore stays 0 while `published` counts the pages.

`now` is the date being rebuilt, not the wall clock — judging 1 August against today would mark
every one of that day's collections stale and paint the whole fleet UNKNOWN.

**What a backfill cannot recover** is the fleet *roster* of that day: the server list comes from
`database-inventory.json`, a living file with no per-day history. The metric data on each rebuilt
page is genuinely that day's; the list of servers is today's.

## What "current" means

Both report pages — the fleet `database-inventory.html` and the per-server `server-metrics.html`
— claim to describe the present, and they must agree. Three rules make that true; breaking any
of them produces a page that is confidently wrong rather than obviously broken.

**1. Current state is the newest collection snapshot per `(server, metric_code)`,
NULL-item rows included.** Not the newest row per item. When a metric's condition clears, the
collector writes one row with `metric_item = NULL` ("SQL returned no rows"); that lands in a
different partition from the item it cleared, so per-item recency kept a CRITICAL lock row on the
fleet page for the whole window after blocking had ended. Implemented in
`dbabrain/lib/health_model.py` (`latest_snapshot`), applied by
`MetricStore.fetch_current_problems` and `inventory_health.index_by_server`; the fleet's status is counted from the
grouped problem list both pages print (`inventory_health.severity_of_problems`), not from the stored statuses. `metric_results` stays append-only — timelines and charts
read the history; a verdict never does.

**2. Every metric reports its own freshness.** A page-wide "data age" is the *newest* metric on
the server, which hides every late one behind it. `MetricStore.fetch_metric_freshness` returns
`last_attempt` / `last_success` / current error per `(server, metric_code)`;
`server_report.build_freshness` turns that into `OK` / `LATE` / `FAILED` against the cadence in
`data/metric_definitions.json`, plus `notCollected` for catalog metrics with no evidence at all.
A metric is expected of an engine only through a variant the catalog does not mark
`"supported": false` - counting those made the Oracle page read *26 of 66* and the PostgreSQL one
*22 of 66*, forty SQL Server-only metrics "not collected".
A health area whose own metric is LATE or FAILED reports UNKNOWN, not the last value that worked.
The Backup area reads every engine's backup-result code (`backup_policy.BACKUP_LAST_RESULT_CODES`);
fed `BACKUP_LAST_RESULT` alone, a PostgreSQL server read "not collected" over collected backups.

A *success* is decided by `error_type`, not by status: `CHECK_FAILED` means the collector ran and
did not like the answer, everything else in `event_policy.COLLECTOR_FAILURE_ERROR_TYPES` means it
never got one. Target severity maps downgrade auth/connect failures to WARNING, so status alone
cannot tell the two apart.

The store answers that snapshot itself (`MetricStore.fetch_newest_collections`): the fleet page and the databases
section read it, not the window behind it. Before, 7 days of every health metric - 4.2 million rows, 6 GB of memory -
were read for it at every build. What needs the history (workload, the last hour's judgement) reads its own window.

**3. Health areas select items, not metric codes.** `reports_config.json` `health_areas` (2.5; a table in
`server_health.py` before) lists the areas in the order the page draws them, each with its `selectors`
(`{code, items, item_suffix, item_contains, exclude, units, engines, not_engines, only_not_ok, show_message}`); an area may state
`engines` / `not_engines` itself, `host` being a server with no database: it has no tile on blocking, jobs or replicas, and its own ports,
services, restarts, patches and changes answer *Availability* and *Security* (2.10.0). The tile
picks by `(severity, selector order, value)`. **A card is added, changed or removed in that file alone** - no code knows
one by its key, and the next build of the page draws it: an entry in `health_areas` (its place in the list is its place on
the page), and its `label`, `threshold` and `note` under the same key in `page_texts.areas` (without them the card is
called by its key in words). `figures` (`cpu`, `memory`, `volumes`, `window`) adds the line of figures under the value. Each card is also a row of its
own in the store (`config_items`, collection `health_areas`), so the console edits one card with its own revisions. A
metric moves to another card by moving its selector; a code the server has no row of reads *not collected*, naming it.
`lib/health_areas.py` says what each field means and refuses one that is not a field, by name; a file that states no table
stops the page, naming `upgrade-config` (`report-texts`), which writes the shipped one. Comparing raw values first is what let disk read
throughput in KB/s decide an area measured in percent, and SQL memory % stand in for CPU.

**4. No limit of a page is in its code (2.5).** `reports_config.json` `page_rules` states them, and `lib/page_rules.py` says what
each setting means and refuses one that is not a setting, a missing one or a threshold the wrong way round, by name:

| Setting | What it decides |
| --- | --- |
| `windows`, `graded_window` | the spans a figure is read over, each counted back from the **newest sample**, with the names the page prints; the one a severity is taken from. A window added is a column more, with no code |
| `judged_metrics`, `held` | the metrics read over those windows and how: `gauge` graded by its `warning` / `critical`; `held`, `held_per_collection` by the severity the collector's samples held; `counter` (disk latency) a figure from at least `min_ios` I/Os, graded by the interval metrics and not here; the share of the samples a severity must hold |
| `engine_cpu_percent`, `cost_threshold_for_parallelism`, `score` | the limits of the database's own CPU, the advised range of one setting, what a finding takes off 100 |
| `standing_debt` | the metrics whose finding is a debt and not today's work, and the most a verdict takes from one (none as shipped) |
| `fleet_cards` | which findings are a card of the fleet page, and how many servers one names (2.9) |
| `alert_history` | how many rows and items of one metric the lists of alerts that are over have (2.11) |
| `stale_after_seconds`, `late_after` | when a server's page, its fleet row or a volume is the past; when a metric is late |
| `meters` | the colour limits of the percentages the page draws itself: Query Store storage, tablespaces, process limits, rollback waits, cache hit ratios, the recovery area, a host on the fleet page, the score |
| `charts`, `table_rows`, `restore_calendar`, `metric_groups` | how many series, points, rows and weeks are drawn, and which metrics come first |

The same values write the sentences: a heading says the span it was read over, and an area's `threshold` text may name a rule
as `{graded_window}`, `{held_share}` or `{PAGE_LIFE_EXPECTANCY[warning]}`. A file that states no `page_rules`, or not all of it,
stops the page, naming `upgrade-config` (`report-texts`), which writes each shipped setting not stated. What a collector
counted keeps the collector's span (a job's `runs_7d`): the page reads it from the field's name.

**A metric that only failed to collect is told to fix the collection.** A Problems row
(and a fleet card) says what to do from its metric's own sentence (`report_policy.action`, below) - *find the top process*, *free
space* - and that answers a reading. When every finding of the metric is the `__collector__` row,
there was none, and the row takes `health_model.COLLECTOR_FAILURE_ACTION` instead: fix what the
error names. Thirteen OS rows on a host whose SSH login was refused had read as a server short of
CPU, memory and disk. A real reading beside the failure keeps the metric's advice. Decided once in
`health_model.group_findings`, which both pages build their list through.

**A finding is counted once, by the same function.** Two kinds of rows are not one finding each:

- **A row that only sums up others** - `databases` over the databases with a finding, `certificates :: summary` over the
  expired ones. The metric names them (`report_policy.summary_items`; a name that begins with `*` is an ending, for a row
  a database). It is left out beside a finding of its own metric that is as grave; where its items are only recorded
  (login health, the age of statistics) it is the finding, and counts. A new metric with a graded summary over graded
  items names it there.
- **The WARNINGs that only say a check could not be read** - a refused login, a permission, a timeout, no row where one was due.
  They are one line of the server, *20 checks could not be read* (`CHECKS_NOT_READ`), with every check under it by the error
  it met. One host whose SSH did not answer had twenty amber lines. The verdict stays at least WARNING while the line is
  there, it is silenced only where every one of its checks is, and a CRITICAL about not reading - `INSTANCE_STATUS` that cannot
  connect - keeps its level and its own line. A metric graded by its value (page life expectancy) is in it too: with no value
  it had read OK.

**A tile states what its percentage is of.** The CPU, Memory and Disk space tiles carry
a `capacity` line read back from the totals their collectors already write, on every engine:
**48 / 60 logical CPUs online / total · 1 socket, 30 cores, 2 threads per core**, and where the two differ what that does to the
tile (*SQL Server saturated reads about 80% on this tile*, under a CRITICAL line of 90);
**254 / 400 GB used / total · 146 GB available · SQL Server holds 240 GB** (or a container's usage
against its limit); **F: 852 / 1,024 GB used / total · 172 GB free · 8 volumes, 3.22 TB free of
6.50 TB**, a volume seen by both the host and the instance counted once. A tile whose collector
wrote no totals has no capacity line rather than a guessed one (`server_health._cpu_capacity`,
`_memory_capacity`, `_disk_capacity`). The CPU pair is printed whenever the engine's scheduler count
is known - **32 / 32** where it may use them all, a bare **32 logical CPUs** only where it was not
asked. **Logical, said so:** the
count is the OS's logical processors, and the topology adds **2 threads per core** when the two
counts the collector read divide evenly, and nothing when they do not.
The processors are printed in one form for every host, from what the OS collector wrote socket by
socket: **1 socket, 30 cores**; **3 sockets, 17 cores (8 + 6 + 3)**. A row from
before `cores_per_socket` was collected prints the totals only; a host that states no socket gets none.

**A database in a container, and one without a host.** The CPU tile of a container is
its **share of the CPUs it may use** (`<container>:cpu_share`) with **1.35 of 8 CPUs busy** beside
it and what the 8 is - `--cpus`, a CPU quota, a cpuset, or the host's count with no limit set - all
read by the docker collector; `docker stats`' own figure is in CPUs (319 % = 3.19 busy) and is kept
only as the fallback for older rows, which then say they do not know the denominator. Its Disk
space tile is the **volume the container writes to**, from `df` inside it (`<container>:disk:<mount>`,
85 / 95 % like any volume). An engine with neither a host nor an engine CPU row - Oracle reached
without host access - takes its CPU tile from its own counters in the Workload section, judged by
the tile's printed rule; an instance whose `timed_statistics` is FALSE times nothing, and its tile
reads **not timed** with the parameter named rather than 0 %. The Disk space tile takes only
**fullness** - percentages: Oracle 8i's data-file rows are sizes in MB and PostgreSQL's database rows
sizes in bytes, and the tile had printed `20000 MB` and `48803043007 bytes` as if they were how full
a disk was. Where no fullness is collected it says *not collected*.

The **Databases** table is told what each engine has: an engine the catalogue gives no
`DATABASE_CHECKDB` reads **n/a** in that column instead of a red *never* (Oracle and PostgreSQL were
counted *never CHECKDB'd*); an Oracle database's size is the sum of its data files and how many
(`STORAGE_DATA_FILE_SPACE`, now among the section's codes - the fleet page had it, this page did
not); every size says how many files it is spread over where the collector counted them; and
PostgreSQL's one WAL for the cluster goes on the table's header line - its size, its files and
`max_wal_size` (`LOG_FILE_SPACE`'s `pg_wal` row).

**SQL Server on Linux: its own share, and its own limit (0.34.0).** Through SQLPAL, two of the
engine's readings are not the host's (`docs/04`, *SQL Server on Linux*), and one server's tiles printed
both as if they were: `CPU 100 pct` on a host 17 % busy, and `22.0 / 24.0 GB used / total · SQL
Server holds 4.1 GB` where 24 GB is the engine's memory limit and it had committed 21.2. The
collector now names its basis and the tiles read it back. The CPU tile, when it shows the engine's
row, adds *SQL Server on Linux does not report the host's idle time: this is SQL Server's own share of
the CPU, not the host's*; with the host collected, `OS_CPU_USAGE` is the row shown and no such note
is needed. The memory tile takes the OS's total first, and otherwise says **used / SQL Server's
limit**; *SQL Server holds* reads `sql_memory_held_mb` (committed on Linux, the process figure on
Windows), and a row from before 0.34.0 its `sql_physical_memory_in_use_mb`. The inventory takes no
host RAM from a Linux limit (`inventory_health.build_sql_governance`).

**A database in a container reads its container's CPU and memory.** It has no host
login, so no `OS_*` collector runs for it, and its CPU and Memory tiles read *not collected* - the
0.26 node's PostgreSQL 5433 did - while `DOCKER_CONTAINER_STATS` collected the container's own CPU
and memory every five minutes under the same target. That collector names items after the
container (`db_ops_store:cpu`), so a selector can match by `item_suffix` (`:cpu`, `:memory`), and
both areas end with it: a target with OS or SQL Server readings shows those, a container target
shows its container's. The container's CPU is its share of the CPUs it may use (`:cpu_share`,
WARNING at 80 %, CRITICAL at 90 % - above), with the older percent-of-one-core `:cpu` row as the
fallback; its memory is percent of the container's limit, WARNING at 90%. A container started with no
`--memory` has the host's RAM as that limit: the collector writes `mem_basis` (`limit`, `host_no_limit`,
`not_readable`, from `HostConfig.Memory`, 2.2) and the tile says *used / host RAM (no container limit)* - the
store's page read 2 GB of the host's 31 as *container limit*. A container
problem carries its own action - the docker host, `docker ps -a`, `docker logs` - not the CPU note.

**Backup is judged per database against a policy**, never from the newest backup evidence on the
instance — see `data/backup_policy.json` and `dbabrain/lib/backup_policy.py`. Data protection is
judged as the newest of FULL or DIFF under the `data_backup` objective (at 30h warning, 48h critical
by default), so a weekly-FULL plus daily-DIFF plan does not flag a 4-day-old FULL as an SLA breach.
FULL maintains an upper bound of its own (192h warning, 240h critical) so a differential chain cannot
rest on an ancient base. LOG is 90 minutes to a warning and 120 to a critical (the operator: about 120
minutes); not 60 to a warning, which an hourly log backup reaches just before each run. Each database gets the types its recovery model and the policy require, with
`compliant/eligible` counts per type; a type the policy does not require reads *not required*, not
*missing*. A stale LOG backup is reported as an **RPO violation**, never as a broken chain: chain
continuity needs backup LSNs and recovery-fork ids that no collector gathers, and a fresh FULL taken
on a false "broken" reading discards a working restore path.

**What is judged is what is true of the backup now.** The one judgement is
`lib.backup_policy.evaluate_backup_policy`, read by the server page's tile, the fleet page, the SLA and the daily
Telegram report (`policy OK | WARNING | CRITICAL` and the reason on each database's line):

- **A database dbabrain backs up is judged by its catalog**, any other by the server's history (docs/04, *Graders*) - on
  every engine. The fleet
  page's *Backup & Recovery Posture* lists every server with a database, not SQL Server alone.
- **One card lists every server the policy calls CRITICAL** (`backup_policy_violated`), a
  database never backed up as well as a late log. Ages are minutes, grown from the collection to the moment the page
  is read.
- **A copy that failed or was flagged by its scan is `copy_failed_status`** (CRITICAL), required type or not, also when
  newer copies arrived after it: the chain restores to the hole. A copy still on its way is judged by the age of the
  newest backup whole on the repository, so an offload that never runs is red once that passes the type's limit. An
  entry that copies nothing off the host is not a failed copy. A green tile says where the copies are:
  *5 database(s) kept on \<repository\>, newest LOG 14 min ago*.
- **Old evidence adds no age.** A row older than `evidence_late_after_intervals` (1.5: the metric's own
  `repeat_interval` and half of it as allowance) is graded as it stood when it was read, and its database is at least
  `evidence_late_status` (WARNING): *not read again for 5h, so what ran since is not known*. A log backup that was on
  time when read is not called old, nor fine; one that was 267 days old stays CRITICAL - *LOG 267d old when read* -
  while its collector is down. The next reading clears it or keeps it. A catalog that could not be read is
  `catalog_unread_status`.
- **`system_databases`** (master, model, msdb) take `BACKUP_AGE`'s grade, held to `system_databases_at_most` (WARNING).

**What no backup is asked of says so**. An override whose every requirement is off - `data_backup.required`
false, `types.FULL.required` false, `types.LOG.required_for_recovery_models` empty - lets a server (`server_id`), a
database on every server (`database_name`) or one database of one server off:

```json
{"server_id": "ACME-TEST-01", "note": "a test server: nothing on it is kept",
 "data_backup": {"required": false},
 "types": {"FULL": {"required": false}, "LOG": {"required_for_recovery_models": []}}}
```

The first override that matches is the one read, so one for a database on every server stands before those of servers.
Such a database is `NOT_REQUIRED`: grey, neither red nor counted as compliant - *12/12 within policy* over databases
nobody asks a backup of was a pass nothing earned. The tile reads *not required* (or *5/5 compliant · 3 database(s) no
backup is asked of*), the fleet page *Not required*, the SLA `NOT_CONFIGURED` and not required, the daily report *no
backup is asked of it*, and the restore page does not name it among the databases without a backup. Its `BACKUP_AGE`
grade leaves the problem list, the timeline and the server's severity: the collector grades an age by its own hours and
knows no policy. The age itself is still shown. One thing is still said of it: a copy dbabrain was to make and that
failed. The Telegram alerts are not this file's: `report_policy.disabled_metric_codes` in `db_instances.json` is.

The six fields are required and have no default: a `backup_policy.json` without one, or with a field nobody declared,
stops the page naming it (it was read as *no policy configured*, which graded nothing); `upgrade-config`
(`backup-evidence`) writes the shipped values.

**And with no policy at all, nothing is graded.** `data/backup_policy.json` absent is not a
permissive policy - one in which every type is *not required* and every database OK. So `backup_policy.policy_is_configured` is asked
first: without a policy the verdict is `UNKNOWN`, `compliant` is 0 while `eligible` still counts the
databases evidence was found for, the coverage cell reads **No policy configured** rather than
*No policy match*, the badge is grey *Unverified* rather than green *Compliant*, and Priority
Attention carries a card naming the file. `init` writes the shipped default
(`dbabrain/backup_restore/catalogue/backup_policy.json`), so a fresh install grades from its first
collection instead of waiting to be told how.

## Useful Manual Queries

```sql
SELECT report_id, report_code, report_type, report_level, status, created_at, pushed_at, telegram_send_message_id
FROM reports
ORDER BY created_at DESC, report_id DESC
LIMIT 50;

SELECT *
FROM report_send_state
ORDER BY updated_at DESC;

SELECT send_tlgmsg_id, row_ins_date, tlgchat_id, send_status, source_type, source_id
FROM telegram_send_messages
WHERE source_type LIKE '%report%'
ORDER BY row_ins_date DESC, send_tlgmsg_id DESC
LIMIT 50;
```

## Common Issues

- Report has no useful content: collect metrics first and inspect `metric_results`.
- Scheduled report does not run: check `data/reports_config.json` enabled state and `report_send_state`.
- Report exists but was not sent: check `reports.status` and pending `telegram_send_messages`.
- Duplicate suppression blocks a manual test: use `force-hourly-report --dedupe-seconds 0`.
- Single-metric history is empty: verify the exact `server_id` and `metric_code`, then confirm `metric_results.collected_at` has rows inside the requested UTC window.

## Config Priority

The reports app resolves its config file using this chain:

1. `--config <path>` CLI argument.
2. `DBABRAIN_REPORTS_CONFIG` environment variable.
3. `config.reports.json` next to `config.json`, or in the current working directory.
4. `config.json` shared fallback.

The selected source is printed to stderr on startup.

App-specific config file: `config.reports.json`

## Standalone Mode vs Full-Suite Mode

**Full-suite mode** (default): the reports app reads `config.json` and reads `metric_results` from the shared runtime store written by the metrics app.

**Standalone mode**: copy `config.reports.json` and `data/reports_config.json` into the folder the app is started from. The store must resolve to the same database the metrics app writes, or reports will generate empty summaries. Push commands write to `telegram_send_messages` in that same store; the Telegram app must read it to deliver messages.

Required config keys: `log_dir`, plus a resolvable runtime store (`store_config_file`, an inline `store` block, or `sqlite_path`).

## Optional Integrations

**Metrics data prerequisite**: `create-metrics-reports` and `push-report-alerts` read `metric_results`. If no metrics have been collected, reports are created with empty or no-data content. The app does not crash — it returns `created: 0`.

**Telegram delivery**: `push-report-alerts` writes to `telegram_send_messages`. If the Telegram app is not running or `telegram.groups` has no configured levels, rows are written but never sent. The reports app does not import or call the Telegram app directly.

**`force-hourly-report`**: reads the stored `metric_results`; it starts no process and needs no metrics app beside it.

## Running Outside the Repository

- `data/db_instances.json` is used for target resolution in `force-hourly-report`. It is read from the tool root's `data/` (`dbabrain/lib/paths.py`); the reports CLI has no data-directory flag, so place it there or point `DBABRAIN_HOME` / `DBABRAIN_DATA_DIR` at it.
