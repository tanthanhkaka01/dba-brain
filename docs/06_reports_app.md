# Reports App

## Purpose

> **Needs the node's registration certificate.** Reports - scheduled, by hand and by the bot - start only on a node holding its registration certificate, whatever dbabrain key the node holds; its admin runs `dbabrain mcp register` once the node is linked, and again before each certificate's term ends, 14 days at most ([16](./16_mcp_app.md#the-certificate-opens-the-premium-features)). Without one the scheduler does not start them and a run by hand says how to get one and exits 0 -
the instant alerts (`rp_metric_hourly_warning`, `rp_metric_hourly_critical`) included: they are reports, and wait for the certificate with the rest. Once the certificate expires, is revoked or superseded, or dbabrain.dev has not confirmed it within the contact window the certificate carries (dbabrain.dev's, signed into it), new work stops (exit 3, no grace) - the pages already published stay. [03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23) has the gate.

The Reports App builds manual or scheduled reports from collected metric data and queues report messages for delivery through Telegram.

## Package / Files

- `dbabrain/reports/` - `server-metrics.html` is built by `server_report.py` (the payload, the page, the publish) over four layers: `server_series.py` (the catalog, the servers' series, freshness - imports nothing else of the page), `server_health.py` (areas, problems, timeline, health), `server_sections.py` (linked servers, volumes, capacity, Query Store, databases, jobs, access) and `server_oracle.py` (tablespaces and the Oracle sections). `server_report` re-exports every name, so `server_report.build_volumes` and the other names below resolve; the catalog's caches are `server_series`'s. `restores_table.py` draws the *Restores* table that `restore.html` and each server's page both show. In the verdict's card, a *Clock* fact beside Critical / Warning / Series (`server_report.build_clock`): the newest INSTANCE_CLOCK offset (SQL) and OS_CLOCK offset (the host's OS) against the reference, each
with its uncertainty, the zone, and OS_TIME_SYNC, coloured by the worst of their statuses; the reference, NTP, read time and each collector's words on hover
- `data/reports_config.json`
- the runtime store declared in `data/store_config.json` (PostgreSQL or SQLite, whichever it names)

## Index usage report (`rp_index_usage_by_server`) — one per server_id

`MAINTENANCE_INDEX_USAGE` emits one row per index, around 29,000 for a single large database. That
volume fits nowhere else, so it gets its own report:

| Destination | What it carries | Why |
| --- | --- | --- |
| hourly warning/critical | **nothing** | `report_policy.collect_only` — maintenance work is not an alert |
| per-server chart series | the aggregate only | `report_policy.chart_summary_only` — there is no time series in "never read" |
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

**One stored report a reading**: the pages are rebuilt every pass and the metric runs once a night, so a row of
`reports` is written when the server's index or fragmentation reading is a new one.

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
default** (changed 2026-08-21: it used to be one estate's real report host, which handed every
other operator links to a machine they cannot reach). **Unset is now the ordinary case**, because
the base URL is derived from `config.json`'s worker host rather than typed; with nothing derivable
either, the HTML pages carry relative hrefs — correct, because they are served from that same
webhost — and the Telegram messages leave the link out entirely, because a chat client cannot
follow a relative href and a link that 404s is worse than no link.

**`reports use-base-url` sets it**, and it is the third command of its shape after
`db use-store` and `telegram use-bot`. All three exist because the file they write is *catalogued
configuration*: it travels inside a config bundle, so `import-data` hands a machine that has never
run the source's identity and nothing says so. A node built for a soak then publishes links to the
machine it was cloned from — `self-status` reported exactly that on 2026-09-14, correctly and
unactionably, because there was no command.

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

*That claim was false until 2026-09-10.* The renderer only ever linkified `http(s)://`, so with no
base URL the cross-links came out as **relative prose, not relative hrefs**: a page built on a fresh
node had no anchors at all. A bare sibling page name (`database-inventory.html`,
`server-metrics.html?server=...`) is now linkified too — only when the line carries no absolute
URL, so the two rules cannot nest an anchor inside an anchor.

**Set, the HTML pages are now relative too** (changed 2026-09-10). The report *text* keeps the
absolute URL, because half its audience reads it in Telegram; the renderer rewrites the `href` of
any URL under `report_base_url` to the page name alone (`dbabrain.lib.report_links`), so it resolves
against whatever host served the page. A link to another host is left exactly as it is — rewriting
that one would silently retarget a genuine external link at us. This closes the failure the old
behaviour had: nothing re-renders a page already on disk, so when the estate moved on 2026-09-08
every published index-usage page went on pointing "Server dashboard" and "Fleet inventory" at the
retired worker, and it stayed that way until someone clicked one two days later. The setting itself
still has to be corrected when the estate moves — `common.cli self-status` now compares it against
the serving node and warns when the two disagree.

### The fragmented table names the partition, and the size

Changed 2026-09-10, from a page an operator was reading and could not act on
on a production instance. It listed `Fragmented (227)` and the
same index name fourteen times at fourteen percentages. They were **partitions** —
`sys.dm_db_index_physical_stats` returns one row per partition, and the collector keyed them all on
`db\table.index` — and that was the finding rather than a rendering detail: twelve partitions sat
at 99% and the maintenance job had never touched one of them.

The row now carries `db\schema.table.index`, the partition as `n/total`, index type, fragmentation,
`page_count`, size in MB, and `STATS_DATE`. The **partition suffix (`#p7`) appears only on an index
that has more than one**, so an unpartitioned index keeps its identity and its collected history.
Three things were wrong and are fixed with it:

- The count was of partitions and read as indexes — the heading now says both (`157 partitions
  across 22 indexes`), and the summary row carries `distinct_indexes` and `total_mb`.
- Nothing said how big. 99% fragmented is a different problem on 30 MB than on the 53 GB this
  instance really had, and the size is what decides whether the rebuild fits the window. The
  collector had measured `page_count` from the first version; the page dropped it.
- The action **disagreed with the collector that chose it**: the page recomputed `>= 30% = REBUILD`
  while the collector calls `>= 60%` REBUILD and the rest REORGANIZE, so every row between 30 and
  59 rendered as the opposite. The page now reports the collector's `action=`, and only falls back
  to recomputing — with the collector's own threshold — for rows stored before it carried one.

Sorting was on the **string**, which put `100.0` below `99.9`: the worst index on an instance sorted
to the bottom and was the first row a capped table dropped.

**None of the above reached the page until 2026-09-11.** The columns were added, the collector was
taught to measure them, and the parser between the two was never told: `MAINTENANCE_INDEX_USAGE`
writes `k=v` pairs separated by commas and `MAINTENANCE_INDEX_FRAGMENTATION` writes them separated
by pipes, and `_kv` split on commas only. A fragmentation message therefore came back as **one**
field — `db`, holding the rest of the message — so Part, Type, Pages, Size MB and Stats updated
rendered `-` on every row, and the Action column showed the page's recomputed verdict rather than
the collector's, which is the third bullet above being silently un-fixed. Measured on
192.0.2.250: 162 partitions across 26 indexes, all five columns blank.

`_kv` now parses with each separator and keeps the richer result. It does **not** pick on "contains
a pipe" — a usage message ends `is_unique_constraint=0 | primary key: enforces uniqueness …`, so
that test is true of both formats and would have turned an eighteen-field usage row into two.

**`record_count` and page density are deliberately not collected.** They are NULL in `LIMITED` mode
and need a `SAMPLED` scan, which measured over two minutes against a single partitioned table on
that instance and would turn a nightly pass into an hours-long one. The page says so where the
columns would be, rather than leaving the absence to be guessed at.

**The published page opens with a picker of the whole fleet** — one chip per server that has an
index report, coloured by the worst thing found on it, the current server highlighted and not a link
to itself, in the inventory's order (`server_order`, then server_id - `inventory_report.display_order`,
2.2): it sorted by name, and the server metrics page listed the same estate another way. This report is one file per server, so unlike `server-metrics.html` it has no JavaScript
to switch servers with; carrying the same list on every page is what makes the set navigable instead
of reachable only by whoever remembers the file naming rule. Only servers whose page is being
written this run, or already on disk, are offered — a link to a 404 looks like it should work. The
picker is HTML only: the stored copy feeds Telegram, where a fleet-sized nav block would eat the
4096-character budget.

**The page is built like the other report pages** (`lib.page_style`, 2026-10-02; drawn with
Tabler since 2026-10-30, see [How the pages look](#how-the-pages-look---tabler-vendored)): a masthead with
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
- **Every page is in dbabrain.dev's app frame, light or dark** (2.1). `lib.page_banner` writes the frame's parts and `lib.page_frame` (through `page_kit.inline`) builds it:
  a side menu - the product's mark and name, *Overview* (`index.html`) and the sibling pages that exist, each with
  its kit icon, the page shown marked, `dbabrain` and kit versions at its foot - foldable on a wide screen, a drawer
  on a phone; a top bar with the scope, the title, `snapshot <time>`, *Print / Save as PDF*, *Save as picture* and the
  theme switch (2.1, 1.563; site kit 1.18.0, 1.19.2 - printed light, each `<details>` as the reader left it, in the page's own colours, in A4
  landscape with every table's cells wrapping inside the paper (`page_banner.CSS`); the
  picture is the page drawn by the browser, a page past ~32,000 px taken from its top and its file name saying so); the lockdown alert, the
  restart block (below) and then the page. `kit.js` and the icons are inline: a page fetches nothing. The theme is the reader's choice, kept in
  this browser under the family's key `theme`, else the system's; Tabler's `data-bs-theme` follows the kit's
  `data-theme`. `<!-- kit:header -->` opens the body: a comment on a node (no family header), the family header on
  dbabrain.dev/reports/. The head carries no contact, repository or author link - only the product.
- **A restart leads the inventory and that server's page, and is its own message** (2.1, after a Windows
  Server restarted twice for Windows Update and Telegram said only *Connection failed*, metric after metric). The
  rows are `HOST_RESTART` / `INSTANCE_RESTART` events (docs/04), and the period is `reports_config.json`
  `restart_notice_hours` (24; 0 or absent: no block):
  - the fleet inventory's frame carries a red block under the lockdown alert - *Restarted in the last 24 h - N
    servers*, one line per server: each restart, from when to when, how it went down, who asked; the server
    metrics page shows the block of the server picked, and no other's. The backup, restore, SLA and index pages
    draw none. Only the
    events told at CRITICAL: a lab whose `severity_map` logs its findings has no block (the map read there since
    2.4.0.3, the store holding the grade). `db.restart_notice` reads the
    store the pages watch (`lockdown_store.watch_for_pages`) once per process; `lib.page_banner.restart_block`
    draws it, a server's newest restart on its line and the earlier ones folded under it.
  - **not in red: a server whose every restart was clean and asked for** (`restart_events.clean_and_asked`: the host went down
    cleanly and names who asked; its instance came up with it or was stopped cleanly) **and whose `environment` is one of
    `restart_notice_quiet_environments`** (`reports_config.json`, `dev` `test` `lab` as shipped; absent or empty: none is).
    Such servers are one folded line under the block: two sandbox hosts restarted six times each by an
    administrator filled the inventory's first screen. The chat is told of each, CRITICAL, as before.
  - the critical level report (`create_metric_report_for_level`) takes the restart rows out of its bundle and
    writes one report per server, header `CRITICAL HOST RESTARTED: <server> (<ip>) - N times in the last 24h`
    (`INSTANCE RESTARTED` when no host event is in it): each new restart on its line, the ones of the window told
    before, and the server's reads that were not OK from 5 minutes before the first down to 5 minutes after the last
    up, counted by metric - *Those alerts were this restart.* `push_report_alerts` sends it to the critical chat like
    any report of that level; the event rows are marked reported, so a restart is told once. The collector reads a
    restart on every pass of its look-back and every read is stored; **telling it once is the report's job** (2.1.0): every level report but `logging` leaves out an `event` row whose target, metric and
    item an earlier report marked told (`_events_not_told`, on `MetricStore.reported_event_items`) and marks the
    repeat too, keeps the first of a repeat inside one fetch, and - when the store cannot say what was told - tells
    it: twice beats never. Whether a restart was planned cannot be read, so every one is CRITICAL (the operator:
    every reboot is critical).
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
- Reads/writes `report_send_state`. `last_run_at` is the **start of the run that last sent** — the anchor `repeat_interval` is counted from — and a skipped evaluation does not touch it. Until 2026-09-19 it was written on every evaluation and the schedule counted from `last_sent_at`, the moment the send *finished*, so a report that took 40 seconds to build pushed its own next cycle 40 seconds out. A row written by an older build still has the old meaning, and is ignored while `last_run_at` is later than `last_sent_at`.
- Writes `telegram_send_messages` when pushing alerts.
- Never collects metrics. `force-hourly-report` reads the latest stored `metric_results` for its target (since 0.24.0; it used to start `metrics.cli collect --force` first).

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
sent. On 2026-12-21 the two reports sent 2,395 messages; played again from their texts, that day at one hour is about 870, at
six hours about 520, at a day about 350.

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
`upgrade-config` (`reports-async`) brings a node's `sync` / 1 entry over; a node that chose another mode keeps it.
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

The operator, 2026-12-21, on a cluster of 26 machines sending ~1,300 messages a day: *there should be a way to
turn off all alerts for every metric*; then *remove the alerts field entirely, since it is not used, and let
disabled_metric_codes take `*`*. An instance field `alerts` - the last flag of the `active` -> `metrics` ->
`reports` -> `alerts` cascade - was read only by a report built for one target (`push_report_alerts`), which now
asks the target's `reports`, what `alerts` defaulted to. `upgrade-config` (`retired-alerts`) removes it from a
node's records; one that said alerts off on a machine still reported is a conflict for the operator, since `["*"]`
also leaves the machine out of the hourly messages.

### Single-metric history report (store-local)

`metric-history-report` reports one exact `server_id` + `metric_code` pair over the UTC window from `now - hours` through `now`. It reads and formats existing `metric_results` rows only, then queues the report at Telegram's `logging` level; it does not run metric collection.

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

| Command | What it does |
| --- | --- |
| `build-inventory-health [--days N --output-dir --date]` | Build `<stamp>_database-inventory.json` health overlay from `metric_results`. |
| `inventory-workflow [--days N --output-dir --inventory --date --dry-run --beauty 0\|1]` | Overlay → merge into the canonical `database-inventory.json` → render `<stamp>_database-inventory-summary.md`. `--beauty 1` additionally renders `<stamp>_database-inventory-report.{html,md}` from the merged inventory (KPIs, auto-derived Priority Attention, fleet/backup/config tables, per-server detail). Default `--beauty 0` = summary only (unchanged behavior). |

**A volume is graded by the collector that read it, from this cycle's figures** (0.36.0). The fleet
page's drives merge three sources (`lib.inventory_render.merged_drives`): the SQL metric
(`STORAGE_DISK_FREE_SPACE`), the OS metric (`OS_DISK_USAGE`), and the canonical file's
`os_resources` - a snapshot, which only lends a label and a filesystem. A free figure with no size
(`xp_fixeddrives` on SQL Server 2008) takes the OS metric's size, never the snapshot's while the OS
metric has one, and never a snapshot size smaller than the free space read now; a drive known only
from the snapshot prints *not collected* and has no verdict. A drive's status is the collector's
(a `severity_map` lowers the alert, never what is stored or shown), and the server's status and
the *Disk critically low* / *Low disk headroom* cards follow it with no percentage of the page's
own beside it. On 2026-11-05 a SQL Server 2008 host's T: had read 5.94 % free (29.69 GB over the 499.87 GB the
volume had in September; 49.87 GB now), and a 6.45 % drive the collector called WARNING was listed
as critically low.

**With no canonical inventory yet, the default location is seeded from `data/db_instances.json`.**
The canonical file (`<runtime>/reports/database-inventory.json` once a config is loaded) is the
fleet as the operator describes it, and the merge only ever *updates* the servers it lists. Until
2026-09-11 the workflow refused to run without one, so a node with the command switched on logged
`[Errno 2]` every cycle and published no page: a 404 on `/report_dba/database-inventory.html` from
a node whose `db_instances.json` already named the server it collected from. Now:

| Situation | What the run does |
| --- | --- |
| canonical file exists | merges into it, and **adopts every registered server it does not list** (`lib.inventory_render.adopt_new_servers`); the result says `adopted_from_db_instances: [ids]`. It still never re-seeds |
| missing, `db_instances.json` registers instances | writes a seed (`lib.inventory_render.seed_inventory`), merges, renders; the result says `seeded_from_db_instances: N` |
| missing, nothing registered (fresh install) | `status: NOT_CONFIGURED`, exit 0, **nothing written** — an empty file would never be re-seeded, and would list nothing after the first instance was registered |
| `--inventory PATH` given and missing | error: an explicit path is never created, so a typo cannot start a second inventory |

### Adoption: registering an instance puts it on the report

The seed runs **once**, and the health overlay only ever updates servers the canonical file already
lists. Between those two rules there was no way in for anything registered afterwards — and the gap
is invisible from every direction that matters, because the instance is collected from, alerted on
and given its own index-usage page while the fleet page does not mention it. Measured on
2026-09-12 on a node whose canonical file held **1** server and whose `db_instances.json` registered
**43**: the seed had run on the afternoon the node was stood up, when one was all there was.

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

That last point replaced an older rule, deliberately. Until 2026-09-12 a server deleted from the
canonical file stayed deleted, on the reasoning that the file is the operator's. It is — but the
cost was forty-two invisible instances, and the deliberate-removal case keeps a better route than
deletion: `reports: {"enabled": false}` on the instance keeps it collected and off the page, and
`enabled: false` stops both. Both are read from the register, where every other part of dbabrain
already looks.

**The pages show what the register reports, not all of the file (2.1).** Until 2.1 the fleet page,
the server pages and the summary were drawn from every row of the canonical file, so the add-only
rule kept a server on them after it was switched off or removed: on 2026-12-12 pages were
still built for a server whose metrics had been switched off that hour, and for one that had left
`db_instances.json` the day before. Now the workflow passes the `server_id`s of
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

Asked for on 2026-10-30, beside Fleet inventory, Server metrics, SLA and Index usage. Every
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
  error (2.7.0.45: the store's own backup, tried nine times, read *not drilled yet*).
- **The newest full, differential (or incremental) and log**: an instance's row shows the oldest among the databases
  somebody backs up, and which it is. The catalog's moments are in the page's clock; one of the server's own history is
  in that server's, and says so.
- A PostgreSQL cluster is one row, whatever its collector calls it. A database backed up by an export, or in SIMPLE
  recovery, says beside its name why no log is asked of it. A server switched off or out of the register is folded
  under the table.

**Restore points** (`render_calendars`, `reports/restore_calendar.py`, 2.0.0). Up to a year of days - from the instance's oldest day with a backup, the last 30
days at least (`restore_calendar.weeks_for`, one width for all of an instance's databases; the instances'
cards and the databases in one sit side by side and wrap) - a column a week, Mon / Wed / Fri and the months named, the site
kit's `k-cal`; each day coloured by **what a point-in-time restore covers of it** *today* (2.2; *only logs, but the whole day covered, another colour, between the blue and the
red*). Each valid base gives a span from the moment it ended to the last log its chain reaches without a gap or a
log that is not valid - a log the base's own run wrote (an RMAN level 0 or 1 archives the redo of its own run)
ends where the base ends and adds nothing past it. A day is covered when the spans hold every moment of it, from
its midnight in the page's clock to the next - **today** to now less the unit's configured RPO (the longest gap its
schedules allow, `unit_rpo_seconds`). That moment judges only whether today is covered: today's own backups and the
span they reach are read to now, so a diff of last night is today's even where the RPO is two days. A file its server could not read (`damaged`) is not valid unless a
verified repository copy carries it: its reason is *damaged on its server (<the host's words>)*. Covered: green with a valid **full** of its own, blue with a **diff**,
violet (`LOG_LEVEL`) with neither - a log chain from an earlier base carries it. Not covered: rust with a valid
full, gold with a diff, otherwise not coloured. The colours are the site kit's (`--k-c1` .. `--k-c7`, kit 1.22.0): any
two of those stay apart for normal and colour-blind sight, in light and dark - Tabler's azure and indigo, which the
diff's day and the day of logs only wore before, were nearly the same. Pointing at a day names it, says the span a restore reaches
(`point in time: 01:00-24:00`) and lists its bases (time, logs up to when) and why any is not usable - placed inside the window,
measured where the day is on the screen (kit 1.17.6: a calendar at the right of a
wide row opened its text past the window, cut, with a scroll bar along the page), and as a bar along the
screen's foot below 992 px (kit 1.17.2, 2026-12-09: the first column's text was cut off at the left) - and,
from kit 1.22.0, clear of every part of the page that lies over it: the side menu, the top bar, anything fixed or
sticky, on each side. A SQL Server's card says **`N / M databases`**: those
dbabrain backs up over those a backup is asked of - the policy's count, the one of every other page (it was the
databases `DATABASE_CONFIG` listed less a list of this page's own, 21 beside the others' 20); `N / ?` when no backup
metric is read of it. **Beside that count, in the card's header, it names the ones dbabrain does not back up** (up there
since 2026-12-11, the operator: *put it by the 1 / 2 databases* - under the calendars it came after a row of them, 2026-12-10: *show the MSSQL databases no backup runs for, each name is enough; take them from the metric results,
never a list by hand*): *Nobody backs up (2): Archive2019, Staging*, and apart from them *Backed up by its server's own
jobs (3): ...* (`not_backed_up`). An instance none of whose databases is in the catalog gets a card of its own, its
header only. The list follows the instance by itself, from the newest collection of `BACKUP_LAST_RESULT`. Which databases
need no backup is `backup_policy.json`'s to say, for every page: its overrides let one off, `exclude_databases` leaves one
out (`reports_config.json`'s `backup_exempt_databases` is gone, `upgrade-config` step `backup-evidence` takes it out);
no database name is in the code (until 1.533 the four system databases were a constant). Valid: the file's verdict is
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
restore planner does - the calendar took the thread that reached furthest, and with a log missing in one thread a day
stayed green. A missing log is named by its thread and sequence. A thread a run read `CLOSED`
(`backup_runs.redo_threads_json`) and walked to its last log holds back no moment up to when it was read
(`closed_until`): a node that is off stops no later point. **An RMAN level 0 or 1 is every piece its run wrote**
(`chain_coordinates.backup_of`): its end its last piece's, its checkpoint the smallest any piece gives - read from one
piece, the level 0 was the seed's, which carries no SCN; every piece must be had for the chain. A
diff restores onto the base its numbers name: a SQL Server differential onto the full whose `checkpoint_lsn` is
its `differential_base_lsn` (a copy-only or pruned full between them does not matter), a PostgreSQL incremental
onto the backup whose start its `INCREMENTAL FROM LSN` is, an RMAN level 1 onto the newest level 0/1 at or before
its incremental SCN (the newest by SCN); a diff whose base is not in the catalog is not a restore point (*the base it
names (LSN ...) is not in the catalog*). **Never by the order the files ended in, on any engine** (the
operator, 2026-12-18: *never fall back, read by LSN only, for Oracle, PostgreSQL and SQL Server; remove the reading by
time entirely* - and *dbabrain never falls back*). Until then a base was read by its numbers only when every log after
it had its range, otherwise by order up to the next base: one LOG run cut by a deploy left twelve logs on
ACME-192-0-2-53 with no LSN, and every night's five minutes before the 03:01 differential were drawn as a hole on
twelve databases whose LSNs ran unbroken. Now a file with no numbers is never placed by its time. A base with no
roll-forward point reaches only its own moment (*full 01:00 alone - it carries no LSN to roll forward from in the
catalog*); a diff naming no base is no restore point (*it carries no base LSN in the catalog*); a log with no range is
in no walk - the chain stops where the numbers stop and names the file (*log chain stops after 01 Dec 02:19 - X.trn has
no LSN in the catalog*; `catalog-chain-coordinates` fills them). A broken chain says where (*no log holds its LSN
...*, *no log begins at LSN ...*, *the log of ... no longer kept*). **A SQL Server database idle after its base is
whole, not broken** (2.3; the live case of 2026-12-18, ACME-192-0-2-53 RPA: a diff at 20:28Z, then every log
ending at its last LSN): a log that begins at or before the point the chain stands at - the base's, or the last walked
log's - and ends AT it is never applied (*too early*), but a log backup's last LSN is the next record to be written,
so it shows nothing was written there until it was taken (`chain_coordinates.still`). The base then reaches the
newest such log, its line saying so (*diff 20:28 + 14 log(s) to 17 Dec 23:58 - no change after the diff until then:
each ends at its LSN ...*; after walked logs *..., then N log(s) to ... - no change after LSN ...*); the RPO is
measured to it and it is no log to apply in `most_logs`. A later log that goes past the point while none holds it
is still a break (*broken after ... (no change after the diff until then) - no log holds its LSN ...*). PostgreSQL
and Oracle never stand still: a segment or an archivelog ends where the next begins. The RPO's points and the most logs after one
base (`recovery_point`) follow the same chains; the WAL segments one run archived are one point. A timeline switch
(PostgreSQL) or a RESETLOGS (Oracle) ends a chain read this way: the `.history` file is not read. Since 1.571
the backup page's file chains and the SQL Server restore planner read by the same rule - one place,
`lib.chain_coordinates` (`named_parent`, `walk`, `restore_set`). A base backup of several files is one backup, valid
when every file is. A day with several takes the best - full + log chain, diff + log chain, full, diff -
and its text lists them all. **Each engine in its own words**: SQL Server's full / diff / log, PostgreSQL's full / incremental base backup and its WAL,
Oracle's RMAN level 0 / level 1 and its archivelogs - in the legend (a line per engine on the page) and in
each day's text; the colours mean the same on all three. **An Oracle logical full** - Data Pump `expdp`
(`EXPDP_DUMP`), `exp` on 8i (`EXP_DUMP`) - is a fifth colour (magenta, `data-k-level="5"`, *Expdp full only*),
drawn only on a day no valid level 0 or level 1 colours; such a day keeps the RMAN colour and its text names the
dump. A dump is imported, not restored: no level 1 builds on it and no archivelog chains from it (the
operator). Days and times are the configured clock's, as every moment on every report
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
  `job_runs_history`) are read under both commands that restore an entry and under both names a step's line has had
  (2.7.0.48: read under `restore-by-id` alone, no restore of the schedule's had a copy or a check here). A database's own is
  its share of the copy, by its files' bytes, and its own steps, **each timed from the step before it in the run, whichever
  database that was of**: a restore applies every full, then every differential, then the logs, and a step timed from its
  own database's step before also counted the others'. Its range is of the same restore: copy + full + diff (a failure
  right after a base) up to that plus the measured average log times the most logs after one base - in the catalog
  (`restore_calendar.recovery_point`) or in that restore, whichever is more - so what it took lies within it; a restore with
  no log has none. Only an instance that has been restored shows an RTO, and one of whose databases only some came back says
  *RTO not measured whole*, in no colour. Beside it, outside it, the check and the clearing of the plain files after the
  restore and the whole job (`check 1,371s · clear files 306s · job 7,263s`).
- **The objectives apart** (the operator: *these are the drill's; the objective can differ*): a grey badge, RPO
  `backup_policy.json`'s critical limit (the LOG rule, or the data backup rule for a database without logs) and RTO
  that of the server's tier in `sla_policies.json` (`DrillRule.rto_seconds`, the restore proof's own rule; 2.7.0.48 - one
  number, Tier 1's two hours, stood on every server). The badges are coloured against them: red past the objective, yellow
  where only the range's top passes it, none for a server in no tier.

**Not backed up by dbabrain** (`_not_ours`): one table under the calendars, a row for each server dbabrain takes no
backup of - the databases its own jobs back up with the age of their newest full or differential and log, and the ones nobody
does. Fourteen cards of a header and nothing under it stood there.

**Restore drills** (`render_drills`), from the catalog and the configured restore entries read
through `lib.data_sources.load_restore_entries`, grouped by the instance each restores from:

- **One rule says whether a restore is proven** (`db.restore_drill`), for this table, the backup page, the SLA's
  `RESTORE_DRILL_RTO_30D` and `db.cli restore-drill-status` ([09](./09_sla_slo_compliance_app.md), *Restore drill*). Every
  instance dbabrain holds a backup of is a row, with a restore entry or without one, showing its worst database and why. A
  proof does not end with the file it was made from: two Oracle servers read *not drilled yet* once retention had
  removed the dumps their drills used.
- **What ran**, folded under it: one row per restore entry - last run and its phase, last success, the successes of 7 and 30
  days, `tier` as how often it is meant to run. An entry judges nothing: until 2.7.0.44 its tier had deadlines of its own (26
  h, 7.5 days, 32 days), which no drill here stated, so the page held none to any while the SLA failed 33.
- **What is history** (0.41.0): a drill no longer configured is folded under the
  table (*N ... - history, not counted above*), never among the live rows - drills made on scratch copies of the data
  had filled them.
- **Retention**, a column of *Backups by instance*: its entries' retention per file type and
  point-in-time reach (the shorter of the base and the log window) in days, each distinct pair once, and
  every entry in full on hover - as the entry's newest run recorded them (`backup_runs.retention_json`, `pitr_reach_seconds`). Each server page prints
  its own entries' in one line above its backup files (`backup_files.js`, `retentionLine`).
- **the backup steps left open** (2.5.0): under it, an `OPEN` line naming each backup step that failed
  and waits for the next backup of its kind to carry it on - its run, entry, step and why
  (`BackupCatalogStore.open_backup_steps` -> `backup_catalog_sections.build_open_steps`, `openSteps` in the table's
  payload; `backup_files.js`, `openStepsLine`); the server page lists its own, the fleet page every server's. A step a
  later backup carried on is no longer listed.

**Restores** (0.39.0), last on `restore.html` (`backup_restore_report.render_restores`, from
`BackupCatalogStore.restore_history` through `backup_catalog_sections.build_restores`, drawn by
`restores_table.restores_table` - the same table a server page folds under its backup files). The
operator, 2026-11-13: *dbabrain must keep the full chain of files a restore used, so it can be shown
which file was used for which restore* - the chain has been in the catalog since 1.367 and where
each database stopped since 1.362, and no page read either. The newest 60 restores, newest first,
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
  **The opened row also says where the backup has been and what it needs** (0.38.0, 1.345 - the
  operator, reading one LOG file's row: *has it been deleted on the server_id? when was it written,
  copied, encrypted, the plain copy gone, deleted? if it is a diff or a log, can its chain be had?*):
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
  `BackupCatalogStore.chain_rows` - **never by the row's recorded `chain_parent_file_id`**, which pointed at an
  older full for every row written after its full left the server (docs/01). **Read by the engine's numbers only -
  never by the order the files ended in**; time only picks the full a log's chain is read from (the newest before it) and
  the candidate files. Since 2.1.0 the reading is `lib.chain_coordinates.restore_set`, the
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
  - the page draws it with the server page's own `templates/backup_files.js`, injected into both;
  - its stylesheet is the server page's own, read from that template at render time.
- **A copy is one row.** It sits on the source file's row (its mark and last restore), so a
  restore onto another server is not listed a second time as "restored here". A copy read from the
  repository names the repository as its source; it is still its backup's (0.41.0):
  `server_restore_files` reads the backup's own server (`backup_server_id`) and such a copy is never a
  row of its own under the repository - each restore from the repository had added one per file.
- **The logs apart** (0.41.0). The page embeds each server's newest 500 files
  that are **not** of the log stream (`server_backup_files(..., logs=False)`: FULL, DIFF, base backups,
  RMAN pieces, control files ...), so every full a restore needs is on it; it read the newest 500 of
  all, which on a server with a log every 15 minutes were the last hours' logs only, and the page had
  grown to 11.8 MB (1.7 MB after). Each server's newest 1,000 logs (`page_rules.table_rows.catalog_logs`; `LOG` / `WAL` /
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
  banner built in that run finds them on disk. `page_banner.SIBLING_PAGES` (*Backups*, *Restores*), the
  console's `REPORT_PAGES` and `webhost_endpoints.STABLE_PAGES` (`backup`, `restore`) offer them, each
  only once the file exists. A catalog that cannot be opened writes no page, so nothing links to one.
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

### Fleet-wide, on `database-inventory.html`

The same table, every instance at once, sitting just above **Server Detail**. Built by
`inventory_report.build_fleet_linked_servers()`, which calls the *same* `build_linked_servers()`
the per-server page uses — re-deriving the rules is how two pages start disagreeing about what is
droppable. Each row carries its `server_id`, and the legend counts the verdicts.

Fleet-wide because the estate asks a question no single server page can: a dead target is usually
referenced from several instances at once, and the drop list is a piece of work somebody schedules
once.

**`CREDENTIAL_UNREADABLE` is never a DROP.** It means the test could not be *run* — this instance
cannot decrypt the stored remote login — not that the target is dead. One service-master-key
problem on 192.0.2.111 made all 8 of its linked servers unusable at once, and five of them read
as "safe to remove" on evidence that did not exist. They are reported as FIX, with the row saying
so.

## Workload — how much this instance actually did (both pages)

Added 2026-09-03. Until then neither page could answer *"how much did this instance do in the last
hour"*: PLE and session count are gauges of the moment, and every DMV that counts work
(`sys.dm_os_performance_counters`, `sys.dm_io_virtual_file_stats`, `sys.dm_exec_query_stats`,
`sys.dm_os_wait_stats`) reports a total since the engine started. Read once, those answer "since it
booted" — on the instance measured, nine months.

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
the engine may use them all - with the reason in the paragraph under it. The fleet page's chips say
the same, and add **Host CPU**.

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

Until 0.39.0 the pages' words were tables in the report builders: one *What to do* sentence per
metric code for every operating system and engine, one label per metric, one note per health area
whatever the engine, the fleet page's cards written out in the code. An Ubuntu host with errors in
its journal was told to *read the Windows event log* on both pages; the Memory tile explained page
life expectancy to a PostgreSQL host; the temporary-space tile was called TempDB on Oracle (the
operator, 2026-11-13: *fix what is hard-coded, the texts too - look at the other places as well*).
They are data now, in two files, and `reports/` only fills in the numbers.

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

Added 2026-09-11, directly under Workload: the WRITELOG row and the plan-cache table there say *how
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

Added 2026-09-11, immediately under Workload and never inside it. The section above answers *how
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

**Which partitions are holding the buffer pool.** Asked on 2026-09-11 after a manual
`sys.dm_os_buffer_descriptors` scan on 192.0.2.250 found 31.88 GB of *future-dated* partitions
cached against 6.81 GB of past and current ones — a third of the pool held by days that have not
happened, pulled in by a join that could not eliminate partitions. Nothing in dbabrain reads that
DMV, and this section cannot answer it: it reports the pool's **size and pressure**, never its
**contents**.

That is a per-page scan of the whole pool joined to `sys.allocation_units` and `sys.partitions` —
on a 95 GB pool, roughly 12 million rows — so it cannot become a 15-minute collector. Measured
composition belongs in a deliberately-run command or a low-frequency job during a quiet window,
which is a decision about production load rather than a reporting change, and is open.

## Query Store findings — what ran badly in the last day (on `server-metrics.html`)

Above the coverage section: `QUERY_STORE_QUERY_ISSUES` over the last day
(`page_rules.read_back_seconds.query_store_findings`), **one row per query plan** - *NOW* when the newest collection still reports it, *cleared*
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

The fleet page (`database-inventory.html`) carries the same fact as one badge per database in the
Databases table, so "which databases on this server capture nothing" is answerable without opening
the server page. Databases on engines with no Query Store (Oracle, PostgreSQL) show `—`, which is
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
days whatever the page's window (`page_rules.read_back_seconds.latency`, 172800): an interval needs only the newest two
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
were present in the latest reading. Rows are fetched for at most one day as shipped (`page_rules.read_back_seconds.diagnostics`).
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
  `done` and `error` / `refused` (2.7.0.12: a run that copied it and never applied it counts in neither - run
  23677 read *fail* on 239 files it never restored). A file copied and never applied reads **copied, not
  restored**, with why: the restore stopped before it, its own restore failed, it was passed over, or no line of the
  chain carried it. The word is the file's, never the run's bare phase (0.39.0, on a log shown as `error` whose run had stopped at its first file, a lockdown's refusal,
  and never reached it: *restore done, fail with its reason; how many done, how many failed*):
  `restore done`; `restore fail` with its reason, read from the file's line of that run's chain
  (`restore_chain_files`) and the run's error - the file failed itself (its own error), *this file
  went in; the restore failed after it*, or *the restore stopped before this file*; `skipped` with
  the engine's reason (a log passed over in a restore that reached its end, on a mark from before 2.7.0.12);
  `copied, not restored` for a mark whose run did not apply the file (written before 2.7.0.12); `copy done` /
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
`restore_done_count`, `restore_fail_count`, `last_restored_ok_at`) from that one join. Until 2.7.0.40 each count
was a subquery per file that read every run file the server had ever sourced: 8 - 21 seconds a call on the
estate's catalog, 58 calls a build, growing with every offload.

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
of a `report_policy.chart_summary_only` metric only the `summary` rows are read.

**The messages are read apart.** Named in the grouped statement, every row's message went through the store's sort of
nine million rows. The newest collection's unit and message come from index probes; every row's message only for the
metrics whose figures are in it (the file sizes, and the counters of `page_rules.judged_metrics`).

`fetch_metric_freshness` probes the index twice per server and metric - the newest attempt and the newest that
succeeded - where it scanned the table.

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
`collection_state` lives in `server_health` since 2.4.0.2 (re-exported by `server_report`): the fleet page reads it too.

**The Event log chips take their row's own status**: a `signal:` row of `OS_EVENTLOG_CRITICAL` is graded and shows its
whole message - what it found, where, what to do (`inventory_health.build_os_health`, `signal` true); a per-log row
is context with its top ids. Until then every chip was amber *N error events* and a signal row's detail read `top=`,
which it has none of - the bad blocks were never named. The fleet page's server detail does the same, the finding
in the chip's title.

**A volume on a failing disk says so**: the Volumes section and the fleet page's Disks graded a volume by how
full it is and nothing else, so one 14 % used over a disk with hundreds of bad blocks a day was green and last. Both read
the collector's own `signal:storage` row through one reader (`server_series.failing_disk`), which names the volumes each
disk holds: such a volume has that signal's severity, its room graded beside it (`spaceStatus`, the fleet's `room`), and is
listed first; the section's note and the fleet's *A disk is failing* card carry the whole finding. A disk the collector
could not place on a volume is said all the same.

**The verdict counts what no metric carries** (2.4.0.2 - a server read HEALTHY with a broken LOG chain, its OS collector
off and its disk logging bad blocks). `server_health.build_findings` adds three facts to `build_health`'s counts, each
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

**A standing debt does not hold a verdict**. On 2026-12-23, 70 of 77 servers read CRITICAL, 47 of them by the age
of their patches alone - true, and the same every day, so the one that broke that morning stood among them. Which finding is
such a debt is the operator's to say, in `page_rules.standing_debt`: its `metrics` are listed at their grade and cost the
score what they did, their items are counted apart (*Standing debt*, `health.standingDebt`, the overlay's `debt_rows`) and in
one card of the fleet page, and a server's verdict takes at most `verdict_at_most` from them (`WARNING`, or `OK` for nothing).
It names no metric as shipped, so no level changes until one is stated. Alerts are not touched.

**Disk space takes the disk's own storage signal** (2.4.0.2 on Disk latency, this tile since 2.5): `OS_EVENTLOG_CRITICAL`'s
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
| Configuration | the inventory's Config tab: CPUs and schedulers (live or stored, and when asked), MAXDOP, cost threshold, max and committed memory, TempDB, backup compression, remote DAC, ad hoc, blocked process threshold, CLR, xp_cmdshell, and the inventory's advice lines |
| Host | every OS field the inventory keeps, not only the five it prints - hostname, OS, architecture, timezone, uptime, last boot, CPU model / cores / logical / usage, load, memory, swap, pending reboot - then services, top processes by CPU and memory, network interfaces, the event log |
| Security | failed logins in 24 h and by login, passwords past their age, certificates expired and expiring |
| Findings | the inventory's findings and configuration warnings |

The engine build, patch and edition also join the header line, beside the address. A page rebuilt
for a past day (`as_of`) has no section: the model is today's.
`tests/reports/test_the_server_page_carries_everything_the_inventory_says_about_a_server.py` reads the
inventory's template and fails on a per-server field it shows that this page has no place for.

## Databases — what is on this instance (on `server-metrics.html`)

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

Both pages were written in SQL Server's vocabulary: page life expectancy, TempDB, the Agent's jobs.
Measured on 2026-10-09 against the store: an Oracle 8i server had **26** metric codes collected and
the fleet page loaded **9**; a PostgreSQL server **22**, and **9**. What those engines collect under
their own names was stored every few minutes with a status and a sentence each, and summarised on
neither page. Three rules now decide what such a server shows.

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
**one window below the cutoff**, not all of history (2.2): unbounded, it read every unmarked row of the
store, 8.9 million over 30 days, most of codes no report takes, ~50 s every three minutes. A row older than the
cutoff is never fetched again by a pass with the same window, marked or not.

`create_metric_report_for_level` fetches **every** status in its freshness window, then renders
only the statuses belonging to its level (`_rows_for_level`). It used to mark the whole fetch —
scope-marked as `metric_codes × target_ids` up to the newest row it had seen. So a warning run
consumed the critical rows collected before it, and the critical run minutes later never saw them.

**2026-08-17 on 192.0.2.115**: SPID 831 became a head blocker holding an open transaction. It
went CRITICAL at 16:15:57 (`LOCK_BLOCKING_SESSIONS`, 43 sessions blocked) and 16:16:10
(`LOCK_SLEEPING_OPEN_TRANSACTION`). The warning report ran at 16:17:26 and marked both. The
critical report 44 seconds later reported `Raw Critical Rows: 5` with neither in it — the only
critical rows that survived were three collected *after* the warning run's cutoff. The alert that
went out described the incident through the mildest of them, `LOCK_TRANSACTION_HOLDERS`:
*"3 lock(s), blocked_sessions=1"*, while 43 sessions were blocked and climbing to 73.

Two rules now:

- **Mark what you reported, by `result_id`** — `level_rows`, not the fetch. `health_rows` is
  excluded too: it carries every row of an unhealthy target, including its OK ones.
- **Sweep the backlog older than the freshness window**, still by scope. A row that has aged out
  can never be reported by any level again, so clearing it is what stops `unreported_only`
  dragging ancient rows back in — the behaviour the scope marking was added for. The bound is the
  window start, not the newest row fetched; everything *inside* the window still belongs to
  whichever level's report has not run yet.

`create_metrics_reports` (the per-target all-levels report) keeps marking its whole fetch, which
is correct there: it reports every level in one pass.

## What "this database is online" means

`DATABASE_STATUS` is collected for every engine and each words the answer differently: SQL Server
reports `sys.databases.state_desc` (`ONLINE`) and PostgreSQL follows it, while Oracle reports
`v$database.open_mode`, whose healthy values are `READ WRITE` and `READ ONLY`. Comparing against
the literal `ONLINE` made **every Oracle instance in the fleet read `0/1 databases online`**,
permanently, and be graded WARNING on it — while the database was open and serving.

The rule is `dbabrain.lib.inventory_render.is_database_online()`, in `lib` because the fleet page's
`online/total` count, the per-server database table and the summary's "Databases not ONLINE" line
all decide it, and two pages disagreeing about one database is worse than either being wrong
alone. The page's own JavaScript carries the same list as `ONLINE_STATES`; a test asserts the two
match rather than trusting them to stay in step.

## Scheduled jobs — what this instance runs on a schedule (on `server-metrics.html`)

One table, both engines, fed by `SQL_AGENT_JOB_INVENTORY`: SQL Server Agent jobs come from
`msdb`, Oracle's from `dba_jobs` (8i / DBMS_JOB) or `dba_scheduler_jobs` (10g+). Its own section
for the reason the linked-server and access tables have one — a job is not a time series, the
metric is collected once a night, and the chart pipeline drops it for having too few samples. The
page could report a server perfectly healthy while the nightly job producing its backups had been
failing for a week.

It is a folded section that opens by itself when a job is failing — the same rule the backup,
linked-server and Query Store sections above it use.

| Column | Where it comes from |
| --- | --- |
| Last outcome | `sysjobservers.last_run_outcome`; on Oracle, the job's `state` (10g+) or whether `failures` is 0 (8i) |
| Job | Job name, with its `syscategories` category (SQL Server) or `job_class` (Oracle 10g+) beneath it. Two Oracle-only notes appear here when they apply: the consecutive-failure count (the scheduler breaks a job at 16) and 8i's `schema_user`, shown only when it differs from the submitting `log_user` — a job resolving against a different schema than its owner is how "it worked yesterday" starts |
| Command | Its own column. The first step's `sysjobsteps.command` (SQL Server, with `step 1 of N` beneath it) or the `what` / `job_action` PL/SQL, truncated to 200 characters — enough to recognise the job, not to review its code |
| Schedule | msdb's `freq_type`/`freq_subday_type` decoded into words (`daily at 00:00:00, repeat every 1 hour(s)`); on Oracle the `interval` expression or `repeat_interval` |
| Next / Last run | `sysjobschedules.next_run_date`, `sysjobhistory`; `next_date` / `last_date` on Oracle |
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
database is ONLINE, its size is normal, its backups are fine. The 2026-08-10 migration onto
192.0.2.11 landed 13 databases whose 55 users were all in exactly that state, and it was found
by querying `sys.database_principals` by hand.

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
| Administrators on the host | accounts by group, the sshd / Remote Desktop settings, the keys that open root, which account read it - and each section that could not be read, with its reason |

The server page prints every row in a folded section (open when there is a finding or a change);
the fleet page prints the counts as chips in the server's detail, and two Priority Attention cards:
*production instance(s) on an edition not meant for production* (warn) and *data files not
encrypted at rest on N server(s)* (info).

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

## Disk latency and page life expectancy - judged on the last hour of stored rows (both pages)

**The rule**: the collector and the alert reports alert on the instant and
never read the store; the inventory and the server page read only the store, and may judge a metric
differently from the alert. Two metrics were graded by the *report* on their newest row, and for both
that row answers the wrong question:

| Metric | The newest row is | Judged now on |
| --- | --- | --- |
| `PERFORMANCE_IO_LATENCY` | the average **since the engine started** (`sys.dm_io_virtual_file_stats`, `v$filestat`) | the file's counters differenced over the **last hour**, the slower of read and write, each direction only with at least 20 I/Os - shown, not graded |
| `PAGE_LIFE_EXPECTANCY` | one reading of a gauge, every 10 minutes | the **last hour's average** - the same 2000 / 300 s rule |

**Since 2.7.0.39 the page grades page life expectancy only** (the `judged_metrics` with a `warning`). Disk latency's
figure is read as below and *shown, not graded*: each engine's interval metrics grade the same counters, on at least
100 reads and only when two intervals in a row are slow, and the page's own rule beside them - an hour's average over
20 I/Os against 20 / 50 ms - called one 15-minute burst CRITICAL over their OK. A finding on a disk is now their row on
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
the two metrics' rows. Oracle's two variants carry the counters from 2026-10-26; their rows from
before have none, and are not graded until two collections with them exist.

**The server page's Disk latency tile reads each engine's interval metrics instead (2.2).** The windows
above are what the chart and the file's line show; the tile - and since 2.7.0.39 the problem list of both pages - takes
the metrics whose collectors grade an interval: PostgreSQL `POSTGRES_IO_READ_LATENCY_INTERVAL`, SQL Server
`PERFORMANCE_IO_LATENCY_INTERVAL` and `SQLSERVER_DATA_FILE_READ_LATENCY_INTERVAL`, Oracle
`ORACLE_FILE_READ_LATENCY_INTERVAL` - a selector's `engines` names whose it is. On the store's PostgreSQL page the
tile had shown the largest `PERFORMANCE_IO_LATENCY` row - an average since the counters started - with "autovacuum
worker / relation / normal" as its source. Never a fallback: a server without its engine's interval rows reads *not
collected*, and the detail names them (*no row of POSTGRES_IO_READ_LATENCY_INTERVAL for this server*) - as every
tile with nothing to read now does. Its threshold and note are each engine's rule (`page_texts.areas.disk_latency`).

Neither the collector nor the hourly alert reports changed: `PERFORMANCE_IO_LATENCY_INTERVAL`
(two reads 10 s apart inside one run) is still what alerts on a stall as it happens.

**CPU, the disk queue and the wait sample - the severity that held (the same day).** These the
collector grades itself, from one sample: `OS_CPU_USAGE[cpu_usage]`, `SYSTEM_CPU_MEMORY[cpu]`,
`OS_DISK_USAGE[disk_queue_length]` and `PERFORMANCE_WAIT_STATS`. Their thresholds are the
collector's, per metric and per server (`metric_overrides`), so the pages do not
re-grade the values: they read the severity the collector **stored on each sample** of the last
hour and keep the highest one **at least half of the samples reached** (`held_severity`), and never
just one sample when there are several. CPU is read once an hour, so its hour holds two readings,
and until 2026-11-06 one 90 % reading from an hour ago beside a newest 74 % made the host CRITICAL. One CPU
sample at 96 % among five at 20 % is OK; four at 92 % and two at 30 % are CRITICAL though the
newest is calm. Samples stored before 2.4.0.3 that a remap lowered lowered the hour too; since then the samples hold
their grade, and a `severity_map` marks the tile *silenced* rather than lowering it (next section). The value shown is the hour's average; the tile's source line and
the problem's detail carry the hour and the day (average, peak, samples not OK). The wait sample
names a different top wait in each collection, so it is read per collection across its items and
can only **lower** a finding the hour did not hold - it has no item of its own to raise. On the
fleet page a CPU or disk queue the hour held joins the problem list even when its newest sample was
OK. The day it was written no status on the estate moved: the windows changed the figures printed
beside the tiles, not a verdict.

What stays on the newest row, on purpose: blocking, long-running queries, disk space, backups,
availability, the error log - their question is *what is true now*, and the newest collection is
the answer to it.

## Health-area tiles: a value that breaks the rule printed beside it

Every area tile states the rule that decided its status. When `metrics.metric_overrides` lowers a
metric's severity on one server, the tile used to show only the result — so the CPU tile on
`ACME-192-0-2-249-HOST` read `90.67%` under its own `WARN ≥ 80% · CRITICAL ≥ 90%` in the ordinary
colour of a healthy area, because the stored status was `LOGGING` (the deliberate 2026-08-14
override for that host's one-second CPU sample). Both halves were true and the tile as a whole said
something false.

`health_model.downgraded_from()` reads the note the collector already writes into the message
(`Policy: severity remapped CRITICAL->LOGGING by metric_overrides.`) and returns the severity the
remap **removed** — only when it was genuinely lowered; a remap that raises a status already shows
in the colour. `build_areas()` puts it on the tile as `downgradedFrom`.

The tile **keeps the status config asked for**. Repainting it red would re-raise exactly what
somebody decided not to be alerted about, and the next person deletes the override to make the page
quiet again. Instead it renders with a dashed border in the severity it would have been, a
`silenced` badge, and a line saying the value is real and the silence is a decision.

**Since 2.4.0.3 the collector stores the grade**. A new row's status is what the metric
graded, so the tile is coloured by it, and `server_health.mark_silenced()` reads the server's **current** map from
`db_instances.json` (`lib.severity_map.alert_level`) and puts `silencedTo` - the level the alert is told at - on each
series entry it lowers. The tile then carries the same `silenced` badge and a line saying *graded X; its alert is told
at Y by a severity_map*; each problem item carries `silenced → Y`. A map that raises a level is no mark. The fleet
page reads the same: `inventory_health.build_metric_problems(metrics_config=)` marks each finding, its Status column
counts a server's silenced findings (`model.silenced`, Q3), and a Priority Attention line says
`[silenced: alert at Y]`. **Where every critical finding of a server is silenced, the verdict and the fleet's Status say
*all silenced* beside CRITICAL** (`server_health.all_silenced`), the Critical and Warning figures say how many of
them are, and the fleet's KPI how many servers: graded as it is, and told to nobody. Lifting a map shows at the next page build; rows stored before 2.4.0.3 still read through
`downgradedFrom`. Area member
selection gained a matching key — `(severity, downgraded severity, priority, value)` — so a
silenced finding is not hidden behind a genuinely healthy neighbour (`OS_CPU_USAGE` carries load
average beside CPU percentage, and `load_average 0.89` is a true, useless answer to why the tile is
marked).

## Capacity forecast — when does this run out

The current free-space number was already on the page; what was missing was its **direction**, so a
volume two days from full and one flat for a month rendered identically. The store already held the
answer: `192.0.2.115`'s `L:` fell 618 GB → 163 GB in three days while `SALESDB`'s log grew
21 → 428 GB.

The analysis is [`dbabrain/lib/capacity_forecast.py`](../dbabrain/lib/capacity_forecast.py) — in
`lib`, because the fleet page and the server page must not disagree about which volume is about
to fill. `server_report.build_capacity()` reads the **raw store rows** (like `backup` and
`linkedServers`): the chart pipeline drops and caps series for display, and a slope wants every
sample it can get.

Three rules stop the forecast being worse than no forecast:

- **Median of pairwise slopes (Theil–Sen), not least squares.** Capacity series are punctuated by
  shrink/regrow cycles; one 300 GB step dominates a fitted line and can report *growth* on a volume
  that is emptying. The median steps over a minority of jumps.
- **A resize restarts the measurement.** Free space jumping up means something was shrunk, moved or
  deleted — growth measured across that instant averages two different worlds. A reset is detected
  as an *outlier* step (many times the typical step), not as a fraction of the series' range:
  range-based detection trimmed an 8-day history to "12 resets seen" on volumes nobody had touched,
  because a nearly-flat series has a tiny range and ordinary jitter clears any fraction of it.
- **Refuse to guess.** Under `MIN_POINTS` samples or `MIN_SPAN_HOURS` of span the answer is
  `insufficient_history`, rendered as itself. A confident "0 GB/day, never full" from two samples is
  the most dangerous thing this table could say.

Horizons and per-volume reserves live in `data/capacity_policy.json` — config is data, and a 4 TB
data volume is not the same problem as a 60 GB system volume. "Full" means reaching the reserve,
not zero.

## Reading a report as it was on a past date

All three pages answer `?date=YYYY-MM-DD`; see [`12_webhost_app.md`](./12_webhost_app.md) for the
resolution rules. The inventory gets it free (it is published per run under a stamped name); the
other two keep stable names, so each run also writes one dated copy per calendar day via
`dbabrain.lib.report_archive.archive_daily()` — the page **and** its series files, since reading
the page at a past date means fetching that date's series, not today's.

Adding a new published file that should be readable by date? Archive it in the same pass, or
`?date=` will silently serve today's build under a past date's URL.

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
(`{code, items, item_suffix, item_contains, exclude, units, engines, not_engines, only_not_ok, show_message}`); the tile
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
| `read_back_seconds` | how far back the workload, latency, probe, diagnostics and Query Store findings sections read - never more than the page's window |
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
asked. **Logical, said so:** "32 CPUs · 16 cores" read as a contradiction on .245; the
count is the OS's logical processors, and the topology adds **2 threads per core** when the two
counts the collector read divide evenly, and nothing when they do not.
The processors are printed in one form for every host, from what the OS collector wrote socket by
socket: **1 socket, 30 cores**; **3 sockets, 17 cores (8 + 6 + 3)**. Until 2026-10-26 the tile chose
between `2 sockets × 16 cores` and `3 sockets, 17 cores` by whether the total divided - two servers'
tiles read differently for it, and the `×` claimed the sockets alike, which the guest behind the
second is not (asked by the operator: *don't hard-code, show what is real, don't guess*). A row from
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

**What is judged is what is true of the backup now**. On 2026-12-22 a server whose log backups ran every 15
minutes and were all verified on the repository was red on three cards. The one judgement is
`lib.backup_policy.evaluate_backup_policy`, read by the server page's tile, the fleet page, the SLA and the daily
Telegram report (`policy OK | WARNING | CRITICAL` and the reason on each database's line):

- **A database dbabrain backs up is judged by its catalog**, any other by the server's history (docs/04, *Graders*) - on
  every engine since 2.7.0.43: an Oracle 8i exported every night read UNKNOWN here and NO_DATA in the SLA. The fleet
  page's *Backup & Recovery Posture* lists every server with a database, not SQL Server alone.
- **One card lists every server the policy calls CRITICAL** (`backup_policy_violated`): it was raised on a late log
  alone, so it said 11 servers over a posture table that said 16, and a server whose one gap was a database never
  backed up was in no card.
  Ages are minutes, grown from the collection to the moment the page is read; whole hours held to a 2-hour limit read
  119 and 121 minutes alike.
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
permissive policy, and until 2026-09-14 the two produced the same page: with no rule, every type is
*not required*, every database is OK, and the Backup column printed `15/15 DB within policy` over a
server whose newest LOG backup was 168 days old. Two nodes holding identical evidence disagreed
about nine servers and neither page said why. So `backup_policy.policy_is_configured` is asked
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
