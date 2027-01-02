# 12. Web Host App

The **webhost** app (`dbabrain/webhost/`) is the browser-facing side of dbabrain. It does two things
on one listener:

1. **publishes the generated reports** over HTTP so they can be opened instead of copied off the
   worker (`/report_dba/...`), and
2. **serves the web console** — login, sessions, a dashboard of every installed dbabrain app, config
   editing, and a "Run now" button (`/dbabrain/...`).

It is small and self-contained, built on the Python standard-library `http.server` — no external
web server, no framework, no JavaScript bundle, no asset to fetch. Like the other dbabrain apps it
has a CLI (`python -m dbabrain.webhost.cli`) and is driven by the app-command daemon (`APP-WEBHOST`).

Typical URLs on the worker:

```
http://<worker>:8080/report_dba/database-inventory.html   the reports
http://<worker>:8080/dbabrain/                              the console
```

The two are a **URL prefix apart on the same port**, not two servers. One listener means one
firewall rule, and the reports the console links to are same-origin.

## What it does

| Responsibility | Mechanism |
| --- | --- |
| Serve a report directory under a URL prefix | `build_webroot` makes `webroot/<mount>` a symlink to `--root`, so files appear under `/<mount>/`. |
| Keep a stable link to the newest report | `refresh_latest` points `<root>/<latest>` (default `database-inventory.html`) at the newest file matching `--latest-glob`, refreshed every `--refresh-seconds`. |
| Serve a snapshot at-or-before a moment | A custom request handler answers `?date=` by serving the newest report whose timestamp is `<= date` (see below). |

The reports themselves are produced by the **reports app**
(`inventory-workflow --beauty 1`, see [06_reports_app.md](06_reports_app.md)), which writes
`<YYYYMMDD_HHMMSS>_database-inventory-report.html` into `runtime/reports`. The webhost only
publishes them; it never renders.

Other apps also drop pages into the same `runtime/reports` root and are served the same way.
The **SLA/SLO app** (`validate --publish-web`, see [09_sla_slo_compliance_app.md](09_sla_slo_compliance_app.md))
writes `sla.html` and a landing `index.html` hub, served at `http://<worker>:8080/report_dba/sla.html`
and `/report_dba/`. The hub has a card for each report, by one rule: what that page says of itself and when, or that it is not published yet
and which command makes it. What it says is the page's own sentence, carried on its stamp (`page_banner.render(state=)`, read back by `page_state`), so the two cannot
disagree. The SLA run writes it, so a card is as new as the page was then. Because `index.html` exists, hitting `/report_dba/` returns the hub instead of a
directory listing; dated snapshots remain reachable by direct URL.

**The listener's root opens the reports** (2.1): `GET /` answers 302 to
`/<mount>/` (the hub); the reports' login guard applies there as on any page. A sign-in that
names no `next` lands on the reports too (`/<mount>/`) when this listener serves them - the console stays at its own
mount, one link away: a page written on a node whose web host is active carries a **Console** link (`../<console
mount>/`, `lib.data_sources.console_href`) at its menu's foot; the showcase drops it.

**Serving the pages and producing them are two commands.** `database-inventory.html`,
`server-metrics.html` and the `index-usage_*.html` pages are all written by one scheduled report,
`rp_inventory_health`, which `APP-REPORTS-CREATE` runs (by hand: `reports inventory-workflow --beauty 1`), and
the web host only serves them. Both ship active; the report, as every report, waits for the node's registration
certificate ([03](./03_app_command_daemon.md#the-gate-what-starts-without-the-nodes-certificate-and-the-warnings-23)).
The workflow seeds its inventory from `data/db_instances.json` on its first run (see
[06_reports_app.md](06_reports_app.md)), and `refresh_latest` picks the new report up on its next
pass — no web host restart. With no instance registered at all it reports `NOT_CONFIGURED` and a
404 is the honest answer: there is nothing to list, and the hub's inventory card says what it is
waiting for.

The web host is a **service** (`repeat_interval`, `retry_interval` and `timeout` all 0: start once,
never kill, restart at once). `daemon --once` does not start services — see
[03_app_command_daemon.md](03_app_command_daemon.md).

## The web console

`/dbabrain/` is a signed-in view of the estate. It is implemented as a **pure request -> response
function** (`dbabrain/webhost/app.py::WebApp.handle`) with the socket handling left entirely in
`server.py`, which is what lets the whole console be tested offline —
`tests/webhost/test_webhost_console.py` drives it with no socket, no browser and no live store.

### Accounts and levels

**First run.** No account is there until somebody makes one on the machine itself: `dbabrain webhost bootstrap-admin` makes `admin` at
level 100 and prints its password, once; the sign-in page of a console nobody has signed in to says so. Its first sign-in goes straight to
*Change password*: nothing else in the console - and no report page - opens until it is changed (at least 8 characters,
different from the old one). Until 2.11 the first visit made `admin` / `admin` and the page printed it, on every address of the network. Such
an account that nobody has signed in to is still there after an upgrade, and that password opens nothing any more: run the command. Every other session of the account ends with the change. The same
accounts sign in to the console and to the report pages. Passwords are kept only as a PBKDF2 hash
in the running store (`web_users`); a change made from the console clears any recoverable copy
the CLI had written to the secret store. The command gives another password to an `admin` that has not signed in yet, and makes one beside the
accounts a store already has (a store that outlived its first node, whose only account belongs to someone who is not there). It never resets
an `admin` that has signed in: that password is somebody's - `user-password` does that, deliberately.

Accounts live in the runtime store (`web_users`), not in a file. A password is stored only as a
PBKDF2-HMAC-SHA256 encoding at the same 200 000 iterations the encrypted secret store uses
(`dbabrain/lib/web_auth.py`); the plaintext is never written anywhere.

Each account carries a **level from 1 to 100** — deliberately the same ladder
`telegram_users.user_type` uses, so there is one permission scale for the whole tool. What each
level unlocks is set in `data/webhost_config.json`:

| Setting | As shipped | Gates |
| --- | --- | --- |
| `min_level_view` | 1 | Every console page, and every report page and data file of this listener while `reports_require_login` is true. |
| `min_level_read_config` | 50 | Reading the configuration; a permission file takes `min_level_admin`. |
| `min_level_edit` | 100 | Changing the configuration: adding, saving or retiring any record of any file, as every tool of the MCP that changes a configuration file. |
| `min_level_run` | 50 | Running an app from the console. |
| `min_level_admin` | 90 | **Reading logs**; and, together with the user's password typed again, any change to what runs or who may run it (below); and **managing accounts** - the Users page (below). |
| `reports_require_login` | true | The report pages on the same listener need a console session; `false` only behind a proxy that authenticates. |
| `proxy_address` | *not stated* | The one address a forwarded client address is believed from - the reverse proxy's own (*Behind a reverse proxy*, below). One IP address; no value in the code. |

**The five levels are the file's alone.** They are followed as they are written, a low one too; the code raises none and has none
of its own. A file that leaves one out is refused by the field's name and the console does not start: `upgrade-config`
(`console-levels`) writes what the console ran on until then.

**Users - accounts managed in the console**: Administration -> Users, shown to an admin only. Levels are named as roles - **Viewer**
(from `min_level_view`), **Editor** (reads the configuration and runs apps: from the higher of `min_level_read_config` / `min_level_run`), **Admin**
(from `min_level_admin`), **Owner** (100: changes the configuration), `lib.web_auth.roles` - on the same scale, so a raw level
can still be typed. The rules are the handler's, not the form's: every change needs the CSRF token,
admin level and the actor's own password again; nobody grants a level above their own or changes an
account above their own; nobody lowers or disables their own account there (another admin does); the
last active admin is never lowered or disabled; a reset or a disable ends the account's sessions, and
a level change applies at the next request because a session reads its level from the account. The
CLI commands stay - the console is a second door to the same `WebAuthStore` operations, not a second
implementation. The sign-in and password pages follow Tabler's sign-in layout (the product mark
over a centred card, a show/hide toggle on every password field) in the report pages' palette, and
still say one thing for every failed sign-in.

**What runs, who may run it, and where a stored secret goes** (0.25.0 review). Every file the console
edits is in one of three lists of `dbabrain/lib/config_exec_fields.py`:

- **a permission file** (`PRIVILEGE_FILES`): every change, retiring a record too, needs `min_level_admin` **and** the
  password in the confirmation box - `telegram_users.json`, `users.json`, `emergency_operations.json`,
  `webhost_config.json`, `store_config.json`, `data_files.json`, `mcp_tools.json`,
  `telegram_config.json`, `bot_telegram.json`, `telegram_groups.json`, `ai_assist.json`, `sre_config.json` and
  `docker_db_connections.json`;
- **a file with such fields** (`EXEC_FIELDS`): a change to one of the fields named needs the same, any other is an edit -
  a scheduled command's line, a server's address and login (`ip`, `port`, `cmd_access`, `sql_access`,
  `default_credential_name` ...), a SQL task's script and where it runs, a bot command's action and level, a metric's
  statement, a backup or restore entry's script, target, copy and retention;
  A field counts wherever it stands: `restore_config.json` is one record with every entry inside it, and a server's `metrics`
  block holds what its scripts are handed;
- **an open file** (`OPEN_FILES`), each with why: thresholds, SLA objectives, what the pages show.

A file in none of them is asked for like a permission file, and
`tests/webhost/test_every_config_file_the_console_edits_is_judged.py` holds the lists to the catalogue, each field to
the reference, and every field of a server and of a backup to a word on what changing it may do: a `command_text` is a shell line the daemon runs as the worker within a second, an `api_url` is where the
bot's token goes, and a server's `ip` where its stored login does.

The password is also written to `data/encrypted_secret_text.json`, once the account has it, under
`WEB_CONSOLE_<USERNAME>` - with eight letters of the name's digest behind it where the name holds anything but a-z, 0-9 and
`_`, so that no two accounts share one. The account's `password_ref` says which, and it is what is read back:
an operator can look a password up instead of resetting it:

```powershell
python -m dbabrain.webhost.cli user-password-show --username alice --key-base64 <KEY>
```

Pass `--no-remember` to keep only the hash. What the copy costs is worth saying plainly: the hash
stops being the only one, and anyone with `DBABRAIN_SECRET_KEY` can read the password. That is a
real reduction and a small one *here* — the same file already holds the postgres superuser and the
SQL Server DBA logins — and **the login path never consults it**, so it is a note for a person,
not a second way in. `web_users.password_ref` records where the copy lives, or is empty when there
is none: set with `--no-remember`, or changed in the console by its owner. A copy that is not the account's password now - an
earlier version gave `a.b` and `a_b` one ref - is not shown: the command holds it to the hash first, and says so.

An account is **disabled, never deleted** (`is_active = 0`), the same rule the config mirror
follows. The row, its level and its login history stay; the username becomes free to issue to
somebody else, because `ux_web_users_active` is a *partial* unique index over active rows only.

Failed logins are counted and an account locks for `lockout_minutes` after `max_failed_logins`
attempts. Every attempt — success or failure, known username or not — is recorded in
`web_login_attempts` with the IP and user agent.

**One address cannot lock somebody else's account** (0.26.0). The per-account lock alone let anyone
lock any account - the only admin's included - with eight wrong passwords, repeatably. An address is refused after `max_failed_logins_per_ip` failures (default 5, below the
account's 8; `0` turns it off), before the account is looked at, so its attempts add nothing to the
account's count; the page says "Too many failed attempts from this address". A refusal is not itself
a failure: retrying while refused does not keep the address refused, and it is let in again once
its real misses have left the window. **Both limits count
failures inside `lockout_minutes`**, read from `web_login_attempts`: the account's running total
outlived the lock it caused, so one miss after the lock expired relocked it, and an address held
below the limit could still lock an account a few misses per window. A locked account costs the same
password check as any failure, so the response time does not say "exists and locked".

**Behind a reverse proxy the limits count the person, not the proxy**. Behind a proxy
every request's TCP peer is the proxy: the per-address limit would count the whole office as one
address, and five wrong passwords from one person would refuse everybody. So the console reads the
client's address from the proxy's `X-Forwarded-For` - **from the proxy's address alone**, and that
address is the stated field `web.proxy_address` (`lib.web_proxy`):

- **not stated** - the header is read from nobody; the client is the TCP peer, as it always was. No
  address is believed by default, and nothing is guessed from the header being there;
- **stated** - a request whose peer is exactly that address is counted under the **last** address
  of the header, the one the proxy wrote from the connection it accepted. What a client put in
  front of it is the client's claim and is not read. A header that ends in no address counts under
  the proxy - never under a guess;
- **a request from any other peer** - a colleague's PC reaching the node's own port, another
  container on the network - is counted under its peer, whatever header it sends. Naming somebody
  else's address in a header moves no failure onto them and takes none off the sender;
- **one IP address, written as one.** A host name (believed for whatever it resolves to today), a
  network (`172.30.240.0/24`: every container on it) or a list is refused at start, by the field's
  name.

The same address goes into `web_login_attempts.client_ip`, the session's row, the console's audit
lines and the listener's request log; `serve` prints at start which of the two it runs with. The
proxy the control app writes (`control proxy-compose`, [11_control_app.md](11_control_app.md)) sets
the header from the connection and is pinned to this address; a proxy written by hand must
**replace** the header, not append to it - behind one that appends, the last address is still the
proxy's own word, which is why the last one is the one read.

**The form tells the browser one thing for every failure**: "Wrong username or password." The
store records *why* it actually failed, so an operator reading `web_login_attempts` can tell a
typo from a disabled account; the page does not, because a login form that distinguishes them is
a way to enumerate who works here. A lockout is the single exception — it has to be
distinguishable or people retry forever against a door that will not open for fifteen minutes.

### Sessions outlive the browser

Signing in issues a random token, sets it as a cookie, and writes a `web_sessions` row.

- **The cookie carries `Max-Age`** (`session_days` in days: 90, 7 776 000 seconds, when the field is
  unset; the shipped sample states 30), not a session lifetime. That one
  attribute is the whole reason **closing Chrome or Firefox does not log anyone out**: a cookie
  with no `Max-Age` is a *session cookie* the browser discards on exit, by design.
- **The store never holds the token**, only its SHA-256 fingerprint. Reading `web_sessions` from a
  backup, a replica or a psql prompt does not let anyone log in as anybody.
- The cookie is `HttpOnly` (unreachable from any script on the page) and `SameSite=Lax` (a
  cross-site POST arrives without it). **The listener is plain HTTP on every interface, and a
  session lasts months, so on any routed network the cookie crosses in clear**: put TLS in front
  of the console (a reverse proxy) and set `cookie_secure: true` in `webhost_config.json`. The
  default is `false` only so a first install on a private address can sign in at all.
- **The sign-in form carries a token too**: the same value in the form and in a cookie of that browser
  (`<cookie_name>_login`, for `/login` alone), so a page elsewhere cannot post its own author's login here and leave
  whoever is reading it signed in as somebody else. A form without it - or a page left open from before - tries no password,
  is counted against nobody, and is answered with a fresh form (403). Nothing is kept on the node: either node behind a
  proxy answers a form the other gave. A script that signs in opens the page first and sends back `csrf` and the cookie.
- **Every answer of the listener** - a page, a report, a data file, a redirect, an error - carries `X-Frame-Options: DENY` and
  `X-Content-Type-Options: nosniff` (the console's own had them before). A browser then goes by the stated type
  alone, so the listener states each report file's itself and does not ask the machine's table.
- **Signing out is a form, not a link** (0.26.0): `/logout` acts only on a POST carrying the
  session's CSRF token. A GET goes to the dashboard - it used to sign out, so any page, an
  `<img src>` on a wiki, could end a session.
- **Expiry is a property of the row, not of a job.** `resolve_session` retires any session it finds
  past its `expires_at`, so a stale session stops working whether or not a sweeper is running.
- A session never outlives its account: disabling a user, or changing their password, revokes
  every session they hold. That default is the point — a password is changed because it leaked or
  because somebody is leaving, and a live three-month cookie undoes both.

### Layout: the app list, then one app

Every signed-in page is the same two columns. On the left, a fixed list of **all sixteen apps in
the docs' order** (01 Runtime Store … 16 MCP Server; a block whose package is not installed is left
out, `_app_is_installed`), each with a dot for how it is doing; on the right, whatever you clicked.

It was a grid of fourteen cards, and fourteen cards is a wall: everything competing for attention,
nothing readable, and the app you wanted somewhere in the middle. A fixed list puts the same names
in the same place on every page — including the config pages — so the eye learns where "Telegram
App" is and stops reading. The sidebar dot is what the grid was actually good at, kept: it is the
**worst** state among an app's commands, never an average, because a sidebar that averaged its
apps would hide the broken one.

Under the apps sits a **Reports** group — the fleet inventory, server metrics, the SLA page and
the backups and restores pages (`pages.REPORT_PAGES`), each
listed only once its file exists. Two properties make these links different from
the ones `report_base_url` builds:

- **Root-relative** (`/report_dba/sla.html`), never a host. They follow whatever host served the
  console, so they cannot go stale when the estate moves, as a stated `report_base_url` can.
- **The mount comes from the server that is serving it.** `server.serve` assigns
  `console.reports_mount = mount` from the `--mount` it was actually given; the console does not
  read a mount of its own from `webhost_config.json`. A second copy of one deployment fact is how
  the two disagree, and a console linking at a path nothing answers on is worse than no link.

A console that has not been told (a `WebApp` built directly, in a test) shows no Reports group
rather than guessing the default. The per-server pages (`index-usage_<slug>.html`) are not listed, their list
is (`index-usage.html`): they are reached from it, the inventory and their own fleet picker, and naming one
estate's servers in shipped code is what `check-identifiers` refuses.

`/dbabrain/` opens on an **overview**: counts for the estate, then only what needs attention —
failing, overdue, or queued. Deliberately not every app's detail at once, which is what made the
two apps that were failing indistinguishable from the twelve that were fine.

**The overview says which node schedules**. On an estate of two nodes each node serves
its own console (`APP-WEBHOST` states `on_standby: true`), and the console of the node that stands
by shows commands that are not started there: without a word it reads as a daemon that does
nothing. So the first line under the counts is the sentence `db.cli scheduler-status` answers -
*this node schedules*, or the node and host that do and that the commands listed run there. A
lease that cannot be read costs the line its content, never the page. Two consequences of two
consoles: **"Run now" is answered by the node that holds the lease** - the request waits in the
store for it, whichever console wrote it - and **the report pages are each node's own files**
(`runtime/reports`): the node that stands by serves what it built when it last scheduled. Sessions
and the per-address login limit live in the store, so a session one console opened is known to the
other. One address in front of both is not built yet ([11_control_app.md](11_control_app.md),
*Two nodes*).

### An app's page

`/dbabrain/app/<app_code>` shows one app: its scheduled commands with the schedule **spelled the way
an operator says it** ("every 1s", "every 2h", "runs once and stays up" for `repeat_interval: 0`,
"manual only" for `-1`), the timeout, the node role, the command line, and how the last 24 hours
went — healthy / overdue / failing, run and failure counts, and the last error — followed by the
config it owns. An app with no scheduled command says so rather than looking broken.

**An app that owns exactly one config file opens it there**, records and all, instead of showing a
table with a single row to click — that click told the operator nothing, and for the daemon
`app_commands.json` *is* what the page is for. Apps owning several keep the table, because there
the choice is real. Either way a record links to the same editor, so there is one write path and
not two, and the file's own page stays reachable at `/dbabrain/config/<file>`.

Three sources are joined, and **all three are read through the store**, not off this checkout's
disk:

| Shown | Read from |
| --- | --- |
| The blocks themselves | `webhost_config.json`, as mirrored into `config_items` |
| Schedules and command lines | `app_commands.json`, as mirrored into `config_items` |
| Healthy / overdue / failing | `job_runs`, via `dbabrain.db.ops_status` |

The status column is the **same computation the control app's hourly Telegram summary uses**, so
the console and the alert cannot disagree about whether an app is overdue. If the run history
cannot be read the block still renders, saying "no run history" — losing the status column must
not cost the page.

The config table on each app's page is the entry point for editing. See "Config Mirror" in
[01_runtime_store.md](01_runtime_store.md).

### The running log

The **Logging Engine** page (`/dbabrain/app/logging_ops`) shows the log this node is writing, newest
line first, a hundred lines at a time, with older lines arriving as you scroll. A picker chooses
which log; it opens on whichever moved last, because that is the one being written now.

It is on that page and no other. Every app writes a log, but the logging engine is the component
an operator opens *to read them* — putting the same panel on all sixteen pages would repeat it
sixteen times and still leave nothing where people look.

Some decisions worth knowing:

- **Newest first, read from the end.** The file is seeked backwards a chunk at a time
  ([`dbabrain/lib/log_tail.py`](../dbabrain/lib/log_tail.py)), so opening a 400 MB log costs one page,
  not a scan. Memory is bounded by the chunk, never by the file.
- **The scroll cursor is a byte offset, not a page number.** Lines are being appended while you
  read; anything counted in lines would shift under you and repeat or skip rows.
- **Rotated copies are not listed.** `metrics_20260819.log` and its thirty siblings would bury the
  files anybody wants. They stay on disk and stay readable by name.
- **A line that is not one of ours is kept whole.** `*_runtime.log` is raw stdout and a traceback
  is not pipe-delimited anything — and the line that does not fit the format is usually the reason
  someone opened the log.
- **The log name is matched against the directory listing**, never joined onto it. The name
  arrives from a URL, and `../../etc/passwd` joins as happily as `metrics.log` does.

The panel is the console's only JavaScript, inline for the same reason the CSS is: no bundle, no
CDN, no build step, because this page is served from inside the worker container on a network that
may not reach the internet. With scripting off it degrades to the newest hundred lines, rendered by
the server, which is still the useful part.

```
GET /dbabrain/api/logs?file=metrics.log&before=<offset>&limit=100
```

### Editing config

Each app's page opens its config: the file itself when it owns only one, a list when it owns
several. A file page lists its records by key;
a record page draws the record as a **grid of named fields** — one row per value, with a typed
input: a number box for `repeat_interval`, a checkbox for `active`, one-item-per-line for
`db_types`, and a nested block like `time_window` or `notify` as its own section with its rows
indented under it.

The grid is generated **from the record itself** ([`dbabrain/lib/record_form.py`](../dbabrain/lib/record_form.py)),
never from a hand-written list of known fields. That distinction is the whole design: these
records have no fixed shape — a SQL target carries `time_window` and `notify`, a metric definition
carries per-`db_type` `variants`, `users.json` carries a list of credential objects — and a form
built from a list would silently delete everything it was not told about on the first save. Every
leaf becomes a row carrying the JSON type it came from, so `0` stays a number, `false` stays a
boolean, `null` stays null, and `"0"` stays a string. The contract is

```
rebuild(flatten(record)) == record
```

checked against **every record in `data/`** by `tests/db/test_record_form.py`, and by a console test
that opens a record, presses Save, and asserts the revision did not move.

A shape the grid cannot draw as a row — a list of objects, most of all — keeps a small JSON box
**for that field only**, so the reader is looking at one field's worth of JSON instead of the whole
record.

Underneath the grid is a collapsed **"Edit as JSON"** box holding the whole record. It is not a
leftover: the grid edits the fields a record already *has*, so adding or removing a key is only
possible there. Whichever form is submitted is what gets saved — which one was used is read off
the submission itself (the grid posts `f:...` fields, the box posts `payload`) rather than from a
mode flag that could disagree with both.

**A save writes two things**: the store row (with a revision, an author and a timestamp) and
`data/<file>.json`, rebuilt from the store. The second is not bookkeeping — the apps read the
files, so a change that stopped at the store would be one you watched succeed and that nothing
acted on. See "Config Mirror" in [01_runtime_store.md](01_runtime_store.md).

**An edit made here does not reach the master by itself.** The console writes the store (shared)
and *this node's* `data/`. On the worker that is enough for the apps to pick it up on their next
run, but the master's files stay behind — so the next deploy would ship the old values back. The
deploy now refuses to do that silently: see "The config-drift gate" in
[11_control_app.md](11_control_app.md). To bring an edit to the master by hand:

```powershell
python -m dbabrain.db.cli export-config '{"files": ["app_commands.json"]}' --key-base64 <K>
```

**Retiring keeps the row.** The record leaves the file and its row goes `is_active = 0`, keeping
its JSON and its whole revision trail. The key becomes free, so the same `metric_code` can be
added back later as a new record with its own history. Retired records are hidden until you ask
for them (`?retired=1`).

Every write is gated twice, and a refusal says which:

| Gate | What it stops |
| --- | --- |
| CSRF token | A form from somewhere else. `SameSite=Lax` already blocks the cross-site POST; this is the second lock. |
| `min_level_edit` (100) | An account that may look but not change. A viewer sees no edit controls at all — a button that answers 403 is a worse answer than no button. |

The write path itself (`dbabrain/db/config_edit.py`) refuses a record whose key fields do not match
the record being edited (renaming is a delete and an add), a key that is already live, a literal
secret, a payload that is not an object, and retiring the file-settings row.

### Running an app

Each scheduled command carries a **Run now** button. It does not run anything: it writes a row in
`app_command_requests`, and the **daemon** starts the command on its next scan. That split is the
whole design — the daemon owns the working directory, the log scope, the forwarded key and the
timeout reaper, and a console that spawned its own subprocess would have none of them.

- A request **overrides the schedule** (allowed hours, repeat interval) but never starts a second
  copy of a command already running.
- Pressing twice queues once; the button is replaced by the request's status while it is in
  flight.
- A request nobody picked up within 15 minutes expires rather than firing when the daemon returns.
- The run writes an ordinary `job_runs` row carrying `requested_by`, so it shows up on this
  dashboard, in the control app's summary and in the Telegram alert like any other run.
- Gated by the CSRF token and `min_level_run` (50).

The same request can be queued from a shell:

```powershell
python -m dbabrain.db.cli run-app '{"app_command_id": "APP-METRICS", "requested_by": "alice"}'
python -m dbabrain.db.cli run-app '{"list": true}'
```

### Managing accounts

```powershell
# the first account (the console says so when there are none)
python -m dbabrain.webhost.cli user-add --username alice --level 100    # asks for the password twice, not shown; a script: --password-stdin

python -m dbabrain.webhost.cli user-list
python -m dbabrain.webhost.cli user-level    --username alice --level 50
python -m dbabrain.webhost.cli user-password --username alice --password-stdin
python -m dbabrain.webhost.cli user-password-show --username alice --key-base64 <KEY>
python -m dbabrain.webhost.cli user-disable  --username someone --note "left the team"
python -m dbabrain.webhost.cli sessions --username alice
python -m dbabrain.webhost.cli sessions --username alice --revoke
```

**Prefer `--password-stdin`.** `--password` exists for convenience but argv is world-readable in
the process table — the same reason the store declaration travels on stdin. A password passed that
way on a shared host should be treated as disclosed.

### The AI assistant's page (0.35.0)

`/dbabrain/ai`, under **Administration** beside *Users*: what the Telegram AI assistant was asked,
what it answered and what it cost, from its five store tables (`docs/07_telegram_app.md`). The page shows:

- **Usage** over the last N days (default 30), by day, user or model - questions, refusals, errors,
  tokens, cache reads, tool calls, cost. It is `AiAssistStore.usage_since`, the same call
  `telegram.cli ai-usage` makes, so the page and the CLI cannot add the rows up differently.
- **Requests, newest first**, fifty a page: questions, group words (`/usage`, `/new`) and refusals
  with their reason - a refusal is the row an operator most often comes looking for.
- **One request** at `/dbabrain/ai/<ai_request_id>`: the row, the question and the answer sent, the
  messages exactly as the model took them (thinking folded away), every API call with Anthropic's
  request id, every tool run with its input and its redacted output. `telegram.cli ai-show` prints
  the same record; the page cuts a block at 20,000 characters.

**An admin's page**, like *Users*: the transcripts are what people asked, in their words, and what
the tools read on the estate's servers. It is read-only - nothing here changes the assistant. A
console started without the store it lives in says so instead of failing.

**The page carries the assistant's name** (0.38.0): its heading, its title, the sidebar link
on every page and the way back from one request read *`<name>` · AI assistant*, where the name is
`assistant_name` in this node's `data/ai_assist.json` - the field the Telegram job answers under
(`docs/07_telegram_app.md`). `WebApp.assistant_name` reads the file on each request, for an admin
only (nobody else is shown the link), and `pages.assistant_label` writes it - HTML-escaped, like
every value on a page. Renaming the assistant is an edit of the field: no restart. A node with no
`ai_assist.json`, an unreadable one or one that states no name has not configured its assistant: the
page then says only *AI assistant*. No name is written in the console's code.

### The assistant's corner box on the report pages (2.1)

The box is the site kit's own
(`k-assist`, kit 1.19.0 - the round button at the bottom right: ask the assistant, leave feedback, report a
page's bug, get in touch), which the report pages carry already; nothing is drawn twice.

**Added as a page is served, for its reader** - never written into the page on disk: the same pages are
published on dbabrain.dev/reports/, where no console answers. `server.make_handler` asks the console
(`WebApp.corner_box`) for the reader of each `.html` it serves; for a reader signed in, past the first-run
password and at `web_min_level` or above (`data/ai_assist.json`, shipped 90; what is read for them is their MCP
user's, which `web_users[]` of that file names - [07](./07_telegram_app.md#the-tools-run-as-the-person-who-asks)), on a node whose assistant is `enabled`, it serves the page through
`lib.corner_box.with_corner_box` with `Cache-Control: no-store`: `data-k-assist` on `<html>` naming
`/<console>/api/assist/`, the kit's rules for the box (a report page carries only the rules of the classes it
names), its icons as `<symbol>`s, its settings (`<script id="k-assist">`: a contact card for the console, and a
note that everything is kept) and the assistant's name in the box's title and greeting - the kit's own words
are dbabrain.dev's assistant's. Anyone else is served the file as it is. A sealed page is opened in memory as
before, then given the box.

**A question is queued, not run here.** The console holds no AI key, no limits and no tools, and never starts
a process: `POST api/assist/chat` (the kit's `{messages, lang, page}`) writes the question into
`ai_web_questions` with the reader's account, level, page, address and browser, and waits on that row -
looking once a second, up to `web_answer_wait_seconds` (shipped 300) - for the assistant's job
(`APP-TELEGRAM-AI`, `docs/07_telegram_app.md`) to answer it. The answer, or the job's refusal, is the kit's
`{text}`. A question nothing took in time is withdrawn (`expired`) and the reader told why - nothing was spent
on it. A reader has one question open at a time (`{reason: "rate"}`).

**Feedback is kept with who left it.** `POST api/assist/feedback` (the kit's `{kind, message, email, page,
lang, nonce}`) keeps a row of `web_feedback` on dbabrain.dev's terms - the same kinds, 4000 characters, an
email or none, a nonce kept once (a send retried), `web_feedback_per_hour` (shipped 5) per reader, and a filled
field no person sees answered as kept and kept nowhere. The *AI assistant* page lists them, newest first.

**Who reaches the routes.** A session at `web_min_level`; and, since the kit sends no form token, a request
from a page of this listener: `Content-Type: application/json`, a `Sec-Fetch-Site` of `same-origin` (or none)
and an `Origin` naming this host when sent (`lib.corner_box.same_origin`), on top of the session cookie's
`SameSite=Lax`. The box's answers are the kit's words: `{reason: off | bad | rate}`, `{state: ok | busy | off}`,
each with `error` saying why. `tests/webhost/test_the_report_pages_carry_the_assistants_box.py`.

### Routes

| Route | Method | Needs a session | What it does |
| --- | --- | --- | --- |
| `/health` | GET, HEAD, POST | no | `200 holder` on the node that holds the scheduler lease, `503` on any other - for the reverse proxy (below). Outside the prefix. |
| `/dbabrain/login` | GET, POST | no | The form; authenticates and sets the cookie. |
| `/dbabrain/logout` | POST | no | Revokes the session and clears the cookie. |
| `/dbabrain/password` | GET, POST | yes | Change one's own password - the only page open while a change is forced. |
| `/dbabrain/` | GET | yes | The overview: estate counts, and what needs attention. |
| `/dbabrain/app/<app_code>` | GET | yes | One app: its commands, its status, its config. |
| `/dbabrain/api/session` | GET | yes | Who is signed in, and until when. |
| `/dbabrain/api/apps` | GET | yes | The app blocks as JSON. |
| `/dbabrain/api/config` | GET | yes | Mirrored config records, filterable. |
| `/dbabrain/api/logs` | GET | yes, admin | One page of a log file, newest first. |
| `/dbabrain/config/<file>` | GET | yes | One config file's records, by collection. |
| `/dbabrain/config/<file>/<collection>/<key>` | GET | yes | One record, as editable JSON, with its history. |
| `/dbabrain/config/<file>/<collection>[/<key>]` | POST | yes, level 100 | Create or update a record. |
| `/dbabrain/config/<file>/<collection>/<key>/delete` | POST | yes, level 100 | Retire a record. |
| `/dbabrain/apps/<app_command_id>/run` | POST | yes, level 50 | Queue a run. |
| `/dbabrain/apps/<app_command_id>/cancel` | POST | yes, level 50 | Cancel a queued run (`request_id`). |
| `/dbabrain/users` | GET | yes, admin | Accounts: role, state, last sign-in, failed sign-ins, sessions; recent sign-in attempts. |
| `/dbabrain/users` | POST | yes, admin + password | Create an account (role or exact level, initial password, *must change* by default). |
| `/dbabrain/users/<name>/level` | POST | yes, admin + password | Change its role or level. |
| `/dbabrain/users/<name>/password` | POST | yes, admin + password | Reset its password (ends its sessions; *must change* by default). |
| `/dbabrain/users/<name>/signout` | POST | yes, admin + password | End every session it holds. |
| `/dbabrain/users/<name>/disable` | POST | yes, admin + password | Disable it (ends its sessions; the name can be issued again). |
| `/dbabrain/ai` | GET | yes, admin | The AI assistant: usage by day / user / model (`?days=`, `?by=`), requests newest first (`?page=`). |
| `/dbabrain/ai/<ai_request_id>` | GET | yes, admin | One request in full: messages, API calls, tool runs. |
| `/dbabrain/api/assist/chat` | POST (JSON, same origin) | yes, `web_min_level` | A question in the report pages' box: queued for the assistant's job, its answer awaited (2.1). |
| `/dbabrain/api/assist/feedback` | POST (JSON, same origin) | yes, `web_min_level` | Feedback, a page's bug or a question for a person, kept in `web_feedback` (2.1). |

Anything else under the prefix is a 404. An unauthenticated page request redirects to the login
form; an unauthenticated **`/api/`** request answers `401` with JSON, so a `fetch()` gets an error
it can read rather than a login page it would parse as data.

### The health path: does this node schedule?

One path is outside the console's prefix and needs no session: **`/health`** (`lib.web_proxy.HEALTH_PATH`).
It is what the reverse proxy in front of two nodes asks each of them every few seconds, and it sends
people to the node that answers 200 ([11_control_app.md](11_control_app.md), *One address for people*).

| The node | Status | Body |
| --- | --- | --- |
| holds the scheduler lease, and the lease has not ended on the store's clock | `200` | `holder` |
| stands by - another node holds it, or nobody does | `503` | `standby` |
| could not read the lease (the store did not answer), or was given no way to ask | `503` | `unknown` |

- **No login, and nothing in the answer but that word.** It is asked before any session exists, so
  by anybody who reaches the port: not the node's identity, a host name or a version, and not the
  reason a store did not answer - an error's text names the store's address. Whoever is signed in
  reads all of that on the console's first page. `HEAD` and `POST` get the same status.
- **Read at every ask, never remembered.** The answer is one statement - the lease row and the
  store's own clock together (`db.scheduler_commands.LeaseWatch`) - so it moves with the lease
  without a restart, and a node whose daemon died stops answering `holder` when its lease ends. A
  node that does not know is not the node to send people to: `unknown` is a 503 like `standby`.
- **One line in the log when the answer changes**, not one every ask: at an ask every 2 s that is 43,000
  lines a day on each node. The whole answer leaves in one write, because the proxy closes the connection
  once it has read the status line.
- **On one store connection that is kept.** A new connection was the whole cost of an ask: 91 ms of
  CPU on the first run of two real containers (70 ms of it deriving the key that opens the store's
  password again), against a millisecond for the read - at an ask every 2 s, a twentieth of a
  processor on each node. The kept connection commits every statement where it ends (inside an open
  transaction the store's clock stands still, and a lease would never be seen to end), is replaced
  at the same ask when it broke, and is never waited for: an ask that finds it in use asks on a
  connection of its own.
- **A console cannot be mounted there**: `mount: "health"` is refused at start.

It answers on a node with no proxy too, and costs nothing there: nothing asks it.

## CLI

```powershell
python -m dbabrain.webhost.cli --config config.json serve \
  --root runtime/reports \
  --mount report_dba \
  --port 8080
```

| Flag | Default | Purpose |
| --- | --- | --- |
| `--root` | `<runtime>/reports` | Directory to publish. |
| `--mount` | `report_dba` | URL path prefix (`/<mount>/...`). |
| `--port` | `8080` | TCP port to listen on. |
| `--bind` | `0.0.0.0` | Address to bind. |
| `--webroot` | `<runtime>/webroot` | Holds the `<mount>` symlink handed to the HTTP handler. |
| `--latest` | `database-inventory.html` | Stable filename always pointing at the newest report. |
| `--latest-glob` | `*_database-inventory-report.html` | Which reports the `latest` link tracks. |
| `--refresh-seconds` | `60` | How often the `latest` link is refreshed. |
| `--console` / `--no-console` | on | Serve the web console beside the reports. |
| `--console-mount` | from `webhost_config.json` (`dbabrain`) | URL prefix for the console. |

Config is resolved as `config.webhost.json` if present, else `config.json`. The console opens the
runtime store, so `serve` needs the secret passphrase (`--key-base64`, or `DBABRAIN_SECRET_KEY`) when
the store is PostgreSQL — the daemon forwards it automatically.

The console's own settings (mount, cookie name, session length, the `min_level_*` gates) come from
`data/webhost_config.json` **on disk**, not from the config mirror. That split is deliberate: they
are what the server needs *to start*, and a store that is unreachable or has never been synced
would otherwise leave the console with no idea where to serve itself. The app blocks it draws do
come from the mirror — those are presentation and can wait for a query.

## What a browser is sent

- **Compressed, when it takes it.** An answer of `.html`, `.json`, `.css`, `.js`, `.svg`, `.txt` or `.md` over 1 KB is sent with
  `Content-Encoding: gzip` to a client whose `Accept-Encoding` names gzip - a report page is a tenth to a fifth of its size (22 MB: 1.4,
  a server's data file of 5.1 MB: 0.5). Any other client gets the bytes as they are. Nothing is kept compressed: a page is
  written every half hour and read a few times, and the largest costs 0.13 s of CPU.
- **Not again, when the browser holds it.** A file asked for with `If-Modified-Since` that was not written since is answered `304`, sealed or
  clear, and a sealed one is not opened for it. The session and the level are checked first, as for the file itself.
- **A page with the assistant's box is one reader's**: compressed, `Cache-Control: no-store`, never a 304.
- The report folder asked for without its closing slash is sent on to the address with it: its links are relative to that.

The console's own answers are sent as they were: none is large.

## Accessing a snapshot by date

The default link always serves the newest report. Append `?date=` (or `?at=`) to **any** report
URL to get the newest snapshot **at or before** a moment:

```
.../database-inventory.html                          -> latest report
.../database-inventory.html?date=2026-06-24          -> newest snapshot of that day (treated as end-of-day)
.../database-inventory.html?date=2026-06-24T18:00:00 -> newest snapshot at or before that time
.../server-metrics.html?server=acme-1&date=2026-08-01 -> that server's page as it was on 1 Aug
.../index-usage_acme-1.html?date=2026-08-01           -> that server's index report on 1 Aug
```

- Accepts a bare date (`YYYY-MM-DD`, taken as the end of that day → the latest snapshot of the
  day) or a datetime (`YYYY-MM-DDTHH:MM:SS`, also space-separated, with partial `HH` / `HH:MM`).
- An unparseable date, or one earlier than every snapshot, falls back to the latest report — the
  newest build is a better answer than a 404.
- The served file's stamp is echoed in the **`X-Report-Snapshot`** response header, so you can
  confirm exactly which snapshot was returned. Its absence means you got the live file.

**Two publishing schemes are resolved, because the reports are written two different ways.**

| Report | Published as | Snapshot resolved from |
| --- | --- | --- |
| `database-inventory.html` | a symlink onto a per-run stamped file with a *different* name | `--latest-glob`, i.e. `<YYYYMMDD_HHMMSS>_database-inventory-report.html` |
| `server-metrics.html` + its `server-metrics_<slug>.json` | a stable name, overwritten every run | `<YYYYMMDD>_<same name>` |
| `index-usage_<slug>.html` | a stable name, overwritten every run | `<YYYYMMDD>_<same name>` |

The second group is archived **once per calendar day**, by
[`dbabrain.lib.report_archive`](../dbabrain/lib/report_archive.py), overwritten by each later
run that day. Stamping them per run was measured and rejected: ~12 MB a build against a two-hourly
workflow is ~4.3 GB a month of near-duplicate files. One copy per day is not a lossy approximation
of what `?date=` can ask for — a date-only query addresses exactly one snapshot per day — and it
costs a twelfth as much. A day-only stamp is compared as `YYYYMMDD_235959` so the two stamp widths
order against each other, and so a day's archive (the last build of that day) is reachable from
its own date.

**`server-metrics.html` propagates the date itself.** The page is only an index; its series are
fetched on demand, so the date travels into the fetch URL and into every link it renders (server
picker, index-usage link, back-to-inventory). Without that, a page dated last week would draw this
morning's charts under last week's header. The index-usage pages do the same for their picker.

The datetime shown inside the inventory report (`Snapshot 2026-06-24 07:46:37`) is parsed from that
file's own filename stamp — so a snapshot fetched via `?date=` always shows the moment it belongs
to, not the current wall-clock time.

## Scheduling

`APP-WEBHOST` in `data/app_commands.json` starts the server:

```json
"command_text": "python -m dbabrain.webhost.cli --config config.json serve --root runtime/reports --mount report_dba --port 8080"
```

It uses `repeat_interval: 0` = **run-once** (see [03_app_command_daemon.md](03_app_command_daemon.md)):
the daemon starts it a single time and it keeps serving in the foreground; it is not restarted on
an interval like the polling apps.

## Symlinks and platforms

The `latest` link and the `<mount>` mapping are **symlinks**. On Linux (the worker target) they
always work. On Windows they may require privilege; failures are logged, not fatal — the server
still serves the timestamped files directly, but the fixed `database-inventory.html` link and the
`/<mount>/` prefix may be unavailable until the timestamped file is requested by name.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `database-inventory.html` 404s but `?date=...` works | The `latest` symlink could not be created (Windows privilege). Runs fine on the Linux worker. |
| `latest` still shows an old snapshot | The `latest` link refreshes every `--refresh-seconds` (default 60s); wait one cycle after a new report renders. |
| `?date=` returns an older report than expected | No report exists at or before that moment; selection is newest `<= date`. Check `runtime/reports` for the stamps present. |
| Report shows only a date, no time | The file was rendered by an older dbabrain version (date-only stamp). Newly rendered reports include the time. |
| Reachable from the worker host but not other machines | A network/routing issue (e.g. a VM bridged over Wi-Fi), not the webhost — it binds `0.0.0.0`. Verify the listener with `ss -tlnp | grep 8080` and that nothing upstream blocks the port. |
| Console says "No accounts exist yet" | True — create the first with `webhost.cli user-add`. The store is reachable; it is empty. |
| Signed out every time the browser is closed | The cookie lost its `Max-Age`. Check the `Set-Cookie` header on the login response; `session_days` in `webhost_config.json` drives it. |
| Login always fails right after a deploy | The account is locked (`max_failed_logins` reached). Check `web_login_attempts.reason`; it clears after `lockout_minutes`, or reset with `user-password`. |
| Console 500s but the reports still serve | Working as intended — the console catches its own failures so an exception cannot close the connection the report server shares. The message is on the page and in `logs/webhost_runtime.log`. |
| An app page shows "no run history" | `job_runs` could not be read (wrong store, or no passphrase). The schedule still renders; only the status column is lost. |
| The sidebar dot is grey for an app | It has no scheduled command of its own — a library or a CLI-only component. |
| The log panel says "No log files under ..." | Nothing has been written there yet, or `--config` resolved a different `log_dir`. |
| A log stops loading older lines | The start of the file was reached; the panel says "That is the whole file." |
| A save says "This form has expired" | The page was rendered under a session that has since ended, or the POST came from elsewhere. Reload and retry. |
| "Run now" queued but nothing ran | The daemon is not running, or the command's `node_role` is not this node's. The request expires after 15 minutes and says so in `app_command_requests.note`. |
| A config edit is refused as a rename | The key fields in the JSON do not match the record being edited. Renaming is a delete and an add — retire the old key, then add the new one. |
| A grid save says "'x' is not a whole number" | A number box was given text. The message names the field's full path (`time_window.repeat_interval`); fix that box. |
| A field is missing from the grid | The grid shows the fields the record has. To add one, open "Edit as JSON" and save it there. |
| Clearing a number box set the field to null | Intended: zero is a real interval, so an empty box means "unset" rather than 0. |
| `user-password-show` says no copy was kept | The password was set with `--no-remember`, or changed in the console since. It cannot be recovered from the hash; set a new one. |
