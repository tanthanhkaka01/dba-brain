# Changelog

What changed in each released version of DBA Brain, for someone deciding whether to upgrade: what
is different for them, and what they must do about it. The evidence behind a release - what was run,
and what is known not to work - is in its notes, [`docs/releases/vX.Y.Z.md`](./docs/releases/).

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html). From 0.40.0 a version is written
short: what to do on upgrade first, then a line or two per change.

This file keeps the last 4 released versions. Older ones, back to 0.1.0, are in
[`docs/releases/CHANGELOG_ARCHIVE.md`](./docs/releases/CHANGELOG_ARCHIVE.md).

## [Unreleased]

## [2.11.0] - 2027-01-02

### Upgrading

- **A disk that is full within 30 days is a warning now, and within 7 critical**, on every host: the metric `OS_DISK_DAYS_TO_FULL`, which `upgrade-config` adds. The limits are those of `capacity_policy.json`; the 90 and 30 days it was made with are brought to 30 and 7, numbers of your own stay.
- **How far back a block of a report page looks is in the store**: `upgrade-config` takes `page_rules.read_back_seconds` out of `reports_config.json`, and the pages stop until it has run. A value of your own is named with the command that sets it: `dbabrain db report-setting`.
- **Run `upgrade-config` after the code**: the report pages stop without `page_rules.alert_history` (`reports_config.json`), which it writes, and it gives each metric its `alert_kind`.
- **The new table of the server page does not reach a `reports_config.json` that states its own `server_tables`**: delete them and run `upgrade-config`, or copy the entry `memory` from the example, `under` with it.
- **The first sign-in to a new console**: `dbabrain webhost bootstrap-admin` on the machine prints the password of `admin`. `admin` / `admin` is made no more, and opens nothing on a node nobody had signed in to. Accounts in use are not touched.
- **SSH host keys are kept and held to** (`runtime/ssh_known_hosts`, or the file `DBABRAIN_SSH_KNOWN_HOSTS` names): said and kept at the first connection, another key is refused. After rebuilding a host: `ssh-keygen -R <host> -f <file>`.

- **A gated command on a node that was never registered ends with 3**, no longer 0: `backup`, `backup-add`, `restore-add`, `reports`, `sre`, `mcp connect`. It did nothing there, and a script read a success.
- **The first restore by hand of an entry with `overwrite_existing: true` is told its target**: `--confirm-target <server_id>`, or `confirm_target` in the request. A scheduler outside dbabrain that runs a new entry adds it; dbabrain's own schedule is not asked.

### Added

- **Who was refused, for weeks**: a block of the server page with every address the engine, SSH or Windows did not let in, each attempt counted once; and on the inventory page the addresses that several servers refused, which is what tells a scan. An address that sends the engine broken packets and tries no login is there too.
- **`dbabrain db report-setting`** sets how far back a block of a page looks, for the block or for one metric of it. An upgrade leaves your value.
- **`dbabrain db report-block`** sets where a block of a report page stands and what it is called. The store decides both: an upgrade leaves yours, and every block has a name there.
- **How an account of a host is guarded**: after how many wrong passwords it is locked, and how short a password may be, on Windows and Linux, with an advice where there is no lock at all.
- **What starts behind `nssm` or `srvany`**, and who may replace that program too; a port held by python, node or java says which service started it.
- **Passwords that containers were given**: a row a container and a settings file, by the names of the variables; no value is read.
- **What a host was busy with beyond the processes listed**, on Linux: programs that end within the sample had no row.
- **How far a clock was set in the last day**, from the time service's own log.
- **When a disk is full, by what it lost in two weeks, whatever fills it**, on every host: a warning 30 days before, and one number on the page and in the alert. An engine that never had an update says so. A failed logon of a Windows host names the machine that asked.
- **The page of a host says which ports can be reached, not only which listen**: a column of what the host's own firewall lets in, on Windows since 2008 and on Linux.
- **A table of the host's own accounts**, and a row for Defender's Tamper Protection.
- **The table of containers says which one is root on its host**, and through what: the engine's socket, a folder inside the host's system it may write, a disk, a capability. PostgreSQL's rules say whether they ask for encryption, with an advice where they do not.
- **Who administers Analysis Services** on a host, a metric and a table.
- **Failed logins of SQL Server say from where**: a row a login and address, with how often, the last time and the reason.
- **What an antivirus found on a host, where the host calls out to, and what starts on it by itself**: `SECURITY_HOST_THREATS`, `SECURITY_HOST_CONNECTIONS` and `SECURITY_HOST_AUTOSTART` (with `_CHANGE`), three tables of the server page, on Windows
  and Linux, what a container calls included. A finding that still stands is an error; a connection to an address of `HOST_WATCHED_ADDRESSES` and a program that starts for the whole machine and somebody else can replace are warnings.
  A `reports_config.json` with its own `server_tables` needs the three entries copied from the example.
- **The page of one server says what the server is first**: *Server detail* stands right under the verdict, then status and problems, what it does, what it holds, backups, access, history and the charts.
  A block of a page has a number of its own, a float (`report_blocks.number`): one put between 1 and 2 is 1.5 and no other row of the store is written.
- **Who is signed in on a host, and where a password lies on it**: `SECURITY_HOST_SESSIONS` and `SECURITY_HOST_CREDENTIALS`, two tables of the server page. A domain administrator's forgotten session or service
  password on a host is a warning; an account is judged by its groups, not its name. A `reports_config.json` with its own `server_tables` needs both entries copied from the example.
- **What came and went is on the pages.** The fleet page lists the alerts and peaks of the last day that are over, and events (deadlocks, OOM kills, restarts) for three days: `page_rules.alert_history`, by kind, or
  `report_policy.alert_shown_seconds` for one metric.
- **A peak that did not last is told**: fifteen minutes at 100 % CPU, one slow interval of a disk. The interval metrics still alert only on what lasts; their message now says the interval's own grade (`sample_level`).
- **`PERFORMANCE_MEMORY_PARTS`: who holds an instance's memory**, on SQL Server, Oracle and PostgreSQL: a table on the server page, largest first, with what each part grew in a day. It alerts nobody.
- **`init` and the daemon say who else on the host may change the node's folder**, and so have it run a command: under `C:\`, every account that can sign in.
- **`SECURITY_HOST_ADMINS` on Windows** reads the other groups that lead to an administrator's rights, and the keys OpenSSH takes. What it reads for the first time is no change.
  PostgreSQL's processes need a superuser, or `pg_read_server_files` with `EXECUTE` on `pg_read_file`.

- **`daemon --print-service`** prints the systemd unit or the scheduled task that keeps the daemon up, and how to put it in place. `self-status` shows the daemon's pid.
- **`examples/docker-node/upgrade.sh`** upgrades a node made from the example and takes it back. The backup the walkthrough showed left out the secret store and the SQLite store: if you made yours by it, look into the archive.

- **One process runs the bot's passes for 30 seconds**, and the AI assistant's: `process_seconds` of `telegram_config.json`. A node that does not state it starts a process a pass, as before.
- **`db backup-store`** copies the runtime store before an upgrade and proves the copy: SQLite whole, PostgreSQL by `pg_dump`. `db init` names the copy there is before it moves a schema, or says that there is none.
- **`metrics own-files`** lists the metric files a node keeps of its own, what each is to the package's, and takes one out, on a sealed node too. `deploy-code` names those that hide a file of the new package.

### Changed

- **`collect` prints `not_collected_count`** and names each metric that gave no answer: one graded WARNING when it fails was in no count of errors.
- **The Index usage page lists the heaps worth a rebuild**: size, rows, forwarded records, how full their pages are.
- **No backup run turns the lockdown on by itself any more.** Stored files changed or gone, and ransomware's marks, are a CRITICAL alert that names them and says how to: `dbabrain control lockdown on`, or `/spbot_lockdown`.
- **The report pages have one menu, header, banner and footer.** Overview stands by itself above the six reports; every page has the footer; printing and saving a picture are the header's buttons alone, and the links from one report to another are the menu's, which keeps the day of a page read by `?date=`. The restarts of the last
  day are the first block of the fleet page and of that server's page, no longer part of the header.
- **What each report page is made of is declared, and in the store**: `report_pages` and `report_blocks`, with `dbabrain db report-pages` to read them. A page is drawn from its declaration and refused when it differs.
- **The menu marks the page being read.** The mark was taken off as the page opened.
- **The landing page has a card for each of the six reports**, in the menu's order; one that is not published yet names the command that makes it.
- **A table of the server page may state the section it stands under** (`under` in `server_tables`). *Instance: where the memory is* stands under *Memory*, and a link to a table opens it.

### Fixed

- **A report page opened with its menu folded, in a narrow window, had a menu button that opened nothing.**
- **The latest latency of a quiet file lay outside the range said under its chart**: the range counts the last hour's figure now.
- **A folded menu showed pieces of names** on every report page, and the pages of the fleet, a server, the restores and the backups were wider than a phone.
- **A log and `tempdb` had an old size on the server page**: a log the one of the morning before, `tempdb` on SQL Server the one it starts with. Both have the size of now.
- **A Linux host without a firewall, or without a scanner for malware, was not told so**, as a Windows one is. A `reports_config.json` with its own `server_tables` needs the two remarks copied from the example (`in_force`, `scanner:none`).
- **`host-facts` gave a Linux host a boot that moved with its clock**, minutes off where the clock is set back each day. It is told by the journal.
- **The page of a PostgreSQL or Oracle server had two lines called *Platform***; the system the engine was built for is *Built for*.
- **The failed logins of SQL Server are read in a second, not in most of a minute**, on an instance with a long error log; and a restart in the night no longer loses those before it.
- **The table of scheduled jobs on the server page**: the next run is the Agent's own, no longer up to 20 minutes behind; a job of each month shows its last run, where it said *never*; the list is read every hour, not once a night, and says when.
- **A Linux host without `/run/utmp` had nobody signed in, and one that takes SSH keys alone had no failed logon.** Both are read now, each refusal with why.
- **A clock that is set back made restarts that never were**, and moved the last boot and the up time. A boot is told by its id and by the journal's time.
- **Pages counted or named wrongly**: the SQL Server Agent as a database that is not online; a job as a backup for a word in its name; the first word of an event as its program; a processor count of the inventory beside those read today; the worst of a clock's offsets by its sign.
- **The list of a server's backup files was its newest 500, logs alone**, under *every file*. Fulls and differentials come first, and it says how many of how many.
- **A backup entry that states no retention was *kept, no limit by age***, while the repository's own took its logs after 14 days. The reach is the oldest log that is left.
- **The port of the DHCP client is no change of a host's ports**: `CHANGE_LEAVE_OUT` of a `_CHANGE` metric names what is left out.
- **`db-activity` `deadlocks` ended in a syntax error before SQL Server 2017**; it names the version.
- **What a maintenance metric could not read was told as nothing wrong.** Heaps were 0 and OK on every SQL Server; indexes of a database at compatibility level 80 and statistics before 2008 R2 SP2 were left out. Each database not read is a row with why, and the Index usage page names it.
- **A Windows host with one page file was said to have none**, so a full one was never told.
- **The error log was told as unreadable to a login with `securityadmin`**: failed logins, severe errors and restarts are read by the procedure that role opens. The Agent's jobs are listed for a login refused `sysjobservers`, and what runs now for one refused `syssessions`.
- **Of two starts of an instance within five minutes one was told.**
- **A list was told as gone and come back when one read of it had failed**, and as changed when an upgrade listed it otherwise. A failed read is told by its failure, whatever it is graded; a section says the way it was listed.
- **A list that a page cut was counted after the cut**: 20 old passwords for 25. The number is of the whole list, and what is left out is said.
- **What starts by itself for one account was told with the folders of the account that reads**, for a shortcut or a path under `%APPDATA%`.
- **The page of a PostgreSQL, Oracle or MySQL instance called every right on a database an orphaned user, and said it had no logins.** The rows say what they are now.
- **A port that a container publishes was counted twice.**
- **An old archived log of Oracle that was backed up late, and that RMAN's recovery window took, was told as a backup gone.** `verify-backup-files --found-missing` puts the ones already told right.
- **The state, the activity, the tables, the source and the plans of an Oracle 8i could not be read over MCP**: its bridge's secret was refused by the commands it was sent to.
- **A PostgreSQL lab made with a backup folder stopped archiving for good after one copy that was cut off**, and answered for a segment before the disk held it.
- **Connections to SQL Server were not encrypted**, the login apart: statements and rows, a new login's password in `rotate-password` with them, crossed the network readable unless the server forced encryption.
  Every byte is encrypted first now. `"sqlserver_encrypt": "require"` on an instance never goes on without; set it once `run-sql`'s `tool.actual` says `"encryption": "yes"`.
- **An archived WAL segment that is empty or cut off was catalogued as `ok`.** The run that lists it fails and says from when to when no restore is possible.
- **The restore page** ends a WAL chain when its last segment was written, not when a run listed it; a day a chain reaches in part has a colour; what the colours mean is a table.
- **The chip `auto_services 1` of a server's page** names the services that should run and do not, in the colour of its grade.
- **A program under `C:\Windows` that is not Microsoft's** was counted among Windows' own in *what starts by itself*; it is a row with its maker.
- **The page of a server left a list's warnings out of its problems** (sessions left behind, passwords kept, programs somebody can replace), though the fleet page counted them. The advice under a row of such a table is as wide as the table.
- **`SECURITY_HOST_ADMINS` could take over a minute on a Windows server in a workgroup** and was then not read: each group is asked once, on the host itself.
- **`Recent incidents` lost the short alerts**, and every alert of an item that is written only while its condition holds (a blocked session). It reads the stored samples now, a row an item with how many times.
- **`PERFORMANCE_WAIT_STATS` `threadpool` warned of one task seen at one of its two reads** with no wait counted. That is in the message and OK.
- **`MEMORY_GRANTS_PENDING` was CRITICAL on one of its two reads.** More than five queries waiting at both reads is CRITICAL; at the second alone it is a peak on the pages and no alert.
- **SQL Server 2008 R2: the memory table says how the pool is spent**, data pages, stolen and free. It gave the total alone.
- **`QUERY_LATENCY_PERCENTILES` and `QUERY_STORE_QUERY_ISSUES` failed for a whole server** when the login may not enter one of its databases. They pass over it and name it.
- **`LOCK_DEADLOCK_RECENT` read every `system_health` file whole each 150 seconds**; it reads those of the day.
- **A SQL task no longer runs on a server switched off in the inventory** (`instance-active`), as nothing else on a schedule did. The scan's log names it.
- **`db-activity` (`blocking`) and `trace-session` could hold up a busy MySQL 8.0**: they read `sys.innodb_lock_waits`, which lists every row lock under one mutex.
- **`POSTGRES_REPLICATION_SLOTS` says when a slot's output plugin is refused** (`output_plugin_libraries`, in PostgreSQL since 2026-08-13); it read as inactive.
- **`mcp connect` says which machine's link it ended.**
- **`rotate-password` sent PostgreSQL the new password in clear**, which a server that logs its DDL writes down; it sends the verifier. On MySQL it changes the account that signed in, no longer `'user'@'%'`.
- **Log lines hide the password of MySQL's `IDENTIFIED WITH ... BY`.**
- **`/spbot_report_inventory` started a build of every page for each message**; one runs at a time on a node, and the second is told so.
- **`/spbot_report_metric_history` read its whole window to show 150 rows**, in the bot's own pass. It reads what it shows, runs in the background, and takes 720 hours at most (`maximum` in the command's file).
- **A level given while `upgrade-config` ran could be put back**: it holds the lock the bot and the console take.
- **Secrets and the passphrase are typed, not shown**: `secret-set <REF>`, `instance-add` (a request that leaves the password out) and `user-add` ask on the terminal; the first secret of a node asks for the passphrase
  once more. The guides print the form that asks, no longer `export DBABRAIN_SECRET_KEY='...'`, and `"@file.json"` in quotes, which PowerShell needs.
- **The request the guides show for the first database was refused**: four required fields were missing in it.
- **`worker-run` reads `DBABRAIN_SECRET_KEY`**; a request whose quotes PowerShell took is answered so.
- **`copy-schema` on SQL Server into a schema of another name** wrote each module into the source's schema again, over the source's own when both are in one database. It writes them into the destination's, and names the
  modules whose body still names the source's.
- **`copy-schema` on SQL Server** loads a table with a `rowversion`, keeps a disabled check or foreign key disabled, and says when the login may not see the policies that hide rows from it.
- **`compare-databases` with `exact` no longer runs functions of the database's owners**: such a table is named in `not_counted`; `run_source_code: true` counts it.
- **The lab scripts**: the guest's sudo password is in no process list, passwordless sudo goes to `credentials.guest_user` (which must now be stated), Ansible checks host keys, and a lab run again with another
  password stops instead of ending well with the old one.

## [2.10.0] - 2026-12-28

### Upgrading

- **The code first, on both nodes of a pair, then the files**: 2.9 refuses `held_runs_again_seconds` (`store_config.json`), which `upgrade-config` writes.
- **Two new required fields of a backup entry**; `upgrade-config` writes what your entries ran on, after the code. `backup_files_readable_by` (Linux: `owner`, `group`, `everyone`): it writes `everyone`; **state `owner`** where the
  engine is in a container or the login that copies owns the files, or every account of that host can take the database with it. `oracle_rman_configure` (`apply`, `skip`): whose lasting RMAN settings the database runs on.
- **`apply` is refused on an Oracle database whose archivelog deletion policy keeps logs for a standby**: state `skip` there.
- **`backup-add` asks for both** and writes neither by itself: a script that registers entries of a Linux host or of Oracle has to state them.
- **A SQL Server whose VM is snapshotted may turn red.** `BACKUP_AGE` and `BACKUP_LAST_RESULT` took the snapshot for a FULL of every
  database; now they read backup files alone, so a database nobody backs up is seen. Look at what it names before you lower the alert.
- **A user database of SQL Server with no backup at all is CRITICAL in `BACKUP_AGE`**, no longer WARNING. A database you had silenced by
  `"severity_map": {"WARNING": "LOGGING"}` alone needs `"CRITICAL": "LOGGING"` beside it.
- **Every PostgreSQL restore entry states `source_jobs_enabled`.** Run `upgrade-config` after the code: it writes `true`, how your entries run
  today; until then a run is refused by name. **Then set your drills to `false`**: a copy started with `true` runs the source's `pg_cron` jobs
  and can take its subscription's changes from it.
- **`SECURITY_PRIVILEGED_ACCESS_CHANGE` may tell of new holders once**, on the first read after the upgrade: those who held a strong right through a role all along and
  were in no list, on Oracle and PostgreSQL.
- **A new WARNING, `sees_other_sessions`**, where the monitoring login may not see other sessions: until it is granted, a dozen metrics read a busy server as idle.
- **A SQL Server backup that finds no database to back up fails**, and names what it passed over. It was `ok`.
- **Linux: the two lists of top processes change their scale.** CPU is a share of the whole host, as on Windows, no longer of one CPU; memory counts what processes
  share once. Their charts step down at the upgrade.
- **A worker whose host swaps to an encrypted device is not unlocked and not deployed to**: freeing memory through such a swap can lock the whole host up. The docs
  used to advise it. Turn swap off on the host first: `swapoff`, and what turns it on at boot.
- **The new tiles and tables of the report pages do not reach a file that states its own.** To take them, delete `health_areas`, `server_tables`, `page_texts.areas` and
  `page_rules.judged_metrics` from `reports_config.json` and run `upgrade-config` (`report-texts`). Kept as they are, your pages are as they were.

### Added

- **The server page says what the server runs on**, for every engine: its host's name; a physical server with its maker and model, or a virtual machine with its hypervisor and, under Hyper-V, what its
  physical host calls it and what that host is called; the database in Docker, by its container's name, or installed on the operating system. What cannot be read from inside says why. Filled in by the first
  nightly `OS_INFO` after the upgrade.
- **A login a server refused is left alone** by the metrics after `collection.refused_login_sign_ins` (3) sign-ins, before the account is locked, and offered again once another password
  or name is stored for it. Told by the engine's code: a server that is down, starting or being upgraded is asked as ever. `upgrade-config` (`refused-logins`) writes the number.
- **The jobs a silent node holds are named on Telegram**, at `error`, with how to free them, and again every `held_runs_again_seconds` while they stand still. The message was there and listed app
  commands, which hold nothing, before them.
- **MySQL 8 and later: replication** (`AVAILABILITY_DATABASE_HEALTH`), **files** (`DATABASE_FILE_INVENTORY`) and, with MariaDB 10, **restarts** (`INSTANCE_RESTART`).
- **MySQL: the sessions held to `max_connections`**, 75 % WARNING and 90 % CRITICAL. The login needs `PROCESS`.
- **The page of a server with no database asks a host's questions**: its ports, services, restarts, patches, changes and disks, and none of a database's.
- **`cmd_access.run_as`: a Linux host's metrics read as `root`**, through `sudo` with the login's stored password on stdin, and a Windows login held to being an `administrator`. A host
  that refuses fails the reading and says why. `login`, as before, where nothing is stated.
- **`OS_CONTAINER_INVENTORY`: the containers of a Linux host**, running or not, a table on its page.
- **`source_jobs_enabled` on a PostgreSQL restore entry**: `false` starts the copy with the source's subscriptions, `pg_cron` jobs and WAL archiving held.

### Fixed

- **A backup's retention removes only what dbabrain wrote.** SQL Server: every `.bak` and `.trn` past the window went, a copy taken by hand too. Oracle: `DELETE OBSOLETE` and the deletes by age took another job's backups of the same database. PostgreSQL: folders that end in `_FULL`, and before the first base backup every old file in the WAL folder.
- **An Oracle backup is judged by its own backup sets.** It validated every set completed while it ran, another job's too: one of those already copied away and removed failed a good backup.
- **What you register outlives a power cut from the moment the command answers.** It was in the host's memory for some seconds more, and a cut took it.
- **On a sealed worker, the log of a restore started over MCP is sealed** a day after it ends. It stayed in clear for good.
- On two nodes: the control report no longer counts a service's move to the other node as a failure; the plan of a push names the folder of the node it was asked for; and a change committed
  before it was pushed is no longer called an edit made elsewhere.
- **`OS_TCP_PORT_STATUS` reads the certificate of a PostgreSQL's or a MySQL's port** (`5432/tls`): it said `tls_failed` of every one. And on Windows it no longer says so of a listener that takes TLS 1.2 and later alone.
- **`instance-add` with `replace` keeps what the request does not name** - the host login, the alerts' levels, `active: false` - and lists it. It wrote the request alone and said nothing. State a field as null to take it off.
- A command run on the node itself past its time is ended with what it started.
- **The PostgreSQL backup's retention removes every old chain in one run**; it removed one at most, and left folders of the others behind. Backups inside the window were never touched.
- **On two nodes the metrics go on at a hand-over**: a batch is claimed in the store, so the node that takes the lease no longer waits for the other one's last pass. Once both nodes run this
  version, run `upgrade-config` with the step `metrics-beside`.
- A restart that was told is not told again when the host is read by another account.
- **SQL Server: another server's backup restored here no longer counts as a backup of the database**, and a FULL restored on the server
  that took it is no longer reported by `BACKUP_CHAIN_IDENTITY` as one it never took. `STORAGE_FILE_PLACEMENT` leaves the first out too.
- **`BACKUP_INTEGRITY` no longer says that a snapshot of the VM lacks checksums.**
- **`LOCK_DEADLOCK_RECENT` counts deadlocks on SQL Server on Linux**; it answered 0 whatever had happened.
- **PostgreSQL: a blocked session is timed from the start of its wait** (14 and later), not of its query, and `head_of_queue` names who holds
  everyone up.
- **Rights are followed through roles** on Oracle and PostgreSQL (`SECURITY_PRIVILEGED_ACCESS`, Oracle's `DATABASE_USER_PERMISSIONS`), and what Oracle grants to `PUBLIC` is seen.
- **SQL Server: an expired certificate is CRITICAL only where its expiry stops something**; TDE goes on and old backups still restore.
- **SQL Server: tempdb is held to what its files may grow to**, a typed `SHUTDOWN` is told as one with who asked, a cancelled query is no baseline of Query Store.
- **SQL Server: `DATABASE_KEY_EXHAUSTION` sees a bigint sequence that fills an int column, and an identity reseeded below zero.**
- **Oracle: idle job slaves are no long query**, an `ALTERNATE` archive destination is no failure, a gap at a log switch is OK and one that mends itself WARNING; a standby
  that knows no lag is WARNING.
- **MySQL: `LOCK_BLOCKING_SESSIONS` works on 8.0 and later**, where it failed, and no longer adds the hours between the session's and the server's time zone.
- **MySQL: `DATABASE_USER_PERMISSIONS` sees `GRANT OPTION` and the rights in the schema `mysql`.**
- **`POSTGRES_VACUUM_HORIZON` names what holds vacuum back**: no longer a VACUUM at work nor a lost slot, and now an autovacuum worker in ANALYZE.
- **`INSTANCE_RESTART` sees PostgreSQL 15 and later recover after one of its processes was killed**, which leaves the server's start time as it was.
- **PostgreSQL: `DATABASE_KEY_EXHAUSTION` counts the sequences the login may not read**, and `QUERY_LONG_RUNNING` names the program.
- **Linux: the top processes are what works now**, one row a name; it was the average of each process's whole life, and of several with one name the page kept one.
- **Linux: memory shared by the processes of one name is counted once**; a PostgreSQL could read as twice the host's memory.
- **Linux: `efivarfs` is no volume** in `OS_DISK_USAGE`.
- **The precheck of a SQL Server patch counts backup files alone** as a recent FULL, no snapshot of the VM and no row of a RESTORE.
- **`collect --test-run` on a server that does not answer** says that nothing was read and ends with 1; it said that the login lacked no right.
- **`secret-set` outside a tool root is refused**; it stored the secret where pip put the package. `remote-credential-add` names next steps that work.
- **Linux: `SECURITY_HOST_ADMINS` reads who can be root from the host itself**: what `sudo` answers for each account, groups that write to a socket of root's (`docker`, `lxd`), the keys of every
  account, locked passwords, an sshd file it may not read. It knew four groups by name. What it finds first is a baseline, no alert.
- **Report pages: the CPU is the whole interval's**, not the one second an hour it was sampled; that second opens no incident any more.
- **Report pages: a tile's rule is the one that graded it**, the coverage counts the metrics of the host's own platform, the uptime is minutes old and not a day, a
  published port is one row, and what nobody read is not `0`.

## [2.9.0] - 2026-12-26

### Upgrading

- **Upgrade a node before you link it again** (`mcp connect --relink`): dbabrain.dev gives a node_id to a new token only for a node that proves it held the one before,
  which a node of 2.8 cannot. It goes on as it is until then.
- **Three files after the code, never before it**: 2.8 refuses `service_leave_seconds` (`store_config.json`), `store_admin_only`
  (`mcp_tools.json`) and `pending_level_seconds` (`telegram_config.json`). `upgrade-config` writes each.
- **A deploy of two nodes no longer cuts MCP calls**: the old link leaves after it has answered. `service_leave_seconds` 120 cuts no
  call; set `"beside_another_node": true` on your `mcp connect` record once both nodes run 2.9.
- **`store_admin_only`** in `mcp_tools.json`, true: the node's own servers stay the admin's over MCP.
- **A level given to a Telegram username waits for an admin's word** and ends after `pending_level_seconds` (604800 as shipped). One left
  waiting by an earlier version has ended: give it again.
- **`deploy --type config` asks the node first** whether its version reads the files, and writes nothing if it does not.
  `--push-when-not-asked` is for a node that is down.
- **The bot's free SQL on the node's own servers is a setting**: `store_admin_only` in the `action_config` of `/spbot_sql_to_xlsx`,
  `/spbot_sql_export` and `/spbot_xlsx_to_table`. `upgrade-config` (`store-admin-only`) writes `true`, as 2.8 held them; until it has run
  they are refused there by the field's name.
- **One act has one level at every door, the MCP's**, stated in the shipped files; a node's own files stay as they are. In the bot
  (`command_type`): `/spbot_metric_toggle` and `/spbot_create_db_docker` 100; `/spbot_backup`, `/spbot_offload`, `/spbot_restore`,
  `/spbot_copy_backup` and `/spbot_xlsx_to_table` 50; `/spbot_restore_plan` 10.
- **To take them**: `telegram command-level --shipped --dry-run` lists the bot's commands below, without `--dry-run` it writes them. In
  a group the group's own level must reach the command's too.
- **Run `upgrade-config` before the console starts**: its five levels are read from `webhost_config.json` alone, and one the file leaves
  out is refused by name. The step `console-levels` writes what your console ran on. Reading the configuration has a level of its
  own now, `min_level_read_config`.
- **Changing the configuration in the console is level 100** as shipped, `min_level_edit`: set it in yours.
- **`sql_targets.json` states `stored_result.max_bytes`** (131072 as shipped): no SQL task runs without it. `upgrade-config` (`stored-result`)
  writes it; 2.8 reads a file that has it, so it may go first. A bot command with a `result_file` reads the stored result: state a number it fits.
- **`upgrade-config` changes no value your node states.** Where that is what an earlier version shipped and this one ships another, the answer says both
  under `offers`; name the step to take it: `{"steps": ["reports-async", "backup-evidence"], "dry_run": false}`. Coming from before 2.7, read them once.
- **SQL task runs move to `sql_runs_history` at an age you state**, `sql_runs_archive_after_seconds` in `store_config.json`, as `job_runs` do: every row whole, nothing
  dropped. 7776000 (90 days) as shipped; `upgrade-config` writes no number, and without one nothing moves. Set it once both nodes run 2.9: 2.8 refuses the file.
- **How long samples, SLA results and health rows stay is stated in `store_config.json`**, in seconds: `metric_results_archive_after_seconds`, which
  `upgrade-config` (`metric-results-archive`) writes at the 30 days that stood in the code, and `sla_results_archive_after_seconds` and
  `target_health_archive_after_seconds`, 7776000 (90 days) as shipped, which it does not: until now those two never moved.
- **`reports_config.json` states `server_tables` and `page_rules.fleet_cards`**, and the pages stop without them: `upgrade-config` (`report-texts`) writes both.
  The code first: 2.8 refuses `fleet_cards`.
- **The fleet page draws what is the estate's**: critical findings, and warnings on more than ten servers. To have more, lower `warning_from_servers`. Each
  server's detail, linked servers and settings are on its own page, every database's backups on `backup.html`; the Markdown keeps all of it.
- **`SECURITY_LOGIN_HEALTH` on SQL Server warns of failed logins alone.** If you alert on old passwords or sysadmins, watch the server page or
  `SECURITY_PRIVILEGED_ACCESS`.
- **`rotate-password` asks for a typed yes**: a script or an agent that runs it adds `"confirm": "yes"`, or `"confirm": true` with
  `"assume_yes": true` when nobody is there. Add the row `rotate-password` of the shipped `emergency_operations.json` to yours: a file
  without it asks two answers.

### Added

- **A machine linked with your dbabrain key can no longer take your node's place** and read its calls. A node linked again proves by itself that it is the node.
  One restored from an old backup registers with `"replaces_node": true`: you say yes on a page of dbabrain.dev, and the machine that was the node is told on its chat.
- **What a server runs, its open ports and who holds its highest rights, whole on its page**: tables with a search, remarks (a print spooler or a remote
  control program on a database server) and what changed. New metrics `SECURITY_HOST_LISTENERS` and `SECURITY_PRIVILEGED_ACCESS`, on every engine and Windows 2003
  too. They alert nobody. A list more is an entry in `server_tables`, with no code.
- **The state of a host and of its instance, beside them**: firewall, antivirus and ways in; shared folders and whether anybody may write to them; failed
  logons by address; how the instance is guarded and what it opens (login auditing, linked servers and as whom, `pg_hba` rules, audit policies). `SECURITY_HOST_DEFENCES`,
  `SECURITY_HOST_SHARES`, `SECURITY_HOST_LOGONS`, `SECURITY_INSTANCE_DEFENCES`. What a login may not read is said, never shown as none.
- **Every physical file of an instance on its server page**: path, size, used, growth, largest size and state of each data, log, temp,
  redo and control file on SQL Server and Oracle, and the folders of PostgreSQL. The metric `DATABASE_FILE_INVENTORY`, every six hours.

- **The node's chat is told when another connection takes the node's link** and the scheduler did not move, with the address it came from, **and when dbabrain.dev
  takes the node's token no more** though the node was not linked again itself. Each says what to do.
- **The process that answers dbabrain.dev refuses a call that names no caller**: such a call was taken for one of the machine's own, which runs as the admin.
- **The node's chat can be told of the calls you name**: `notice_tools` in `mcp_tools.json`, `[]` as shipped. One line after the call ran - the user, the tool, the
  servers, done or failed - never the SQL or the command. The code first, then the file: 2.8 refuses the field.
- **A stored password that is now sent to a new address is said**: `manage-instance` `add` and `manage-credential` `add-host-login` answer
  `logins_at_new_address`, and over MCP the chat of `notice_level` is told who did it, whatever tool wrote it. Another port, another route or an unchecked certificate
  is a new address too. Nothing is refused; no value is ever shown.

### Changed

- **The assistant is told apart what other people wrote** - the message replied to, a forward, names, a chat's title, a file - from your question, marked as a
  tool's answer is. A `<dbabrain_context>` somebody types passes for none.
- **A run stopped at its deadline ends what it had started** and says what may still run on another host. A refused `instance-add` or `remote-credential-add` writes nothing.
- **Answers to a model also mask** `"password":"x"`, `PASSWORD 'x'` and `scheme://user:x@host`, and a stored password however its characters are escaped.
- **`run-select` runs in the engine's own read-only transaction on PostgreSQL and MySQL**: a function the SELECT calls may write nothing there. Until now a sequence's
  number and a row of a MyISAM table stayed after the rollback. A SELECT that needs such a function goes through `run-sql-write`. SQL Server has no such
  transaction and Oracle's stops nothing here: the answer's `read_only_by` says `engine` or `rollback`. `run-sql` takes it as `read_only`.
- **`copy-schema` runs no code of the source unless the request says `run_source_code: true`.** A function a check, an index, a generated column or a
  row policy calls ran with the rights of the copy's login. A check that calls one is made after the rows and not validated; what cannot be made or read
  without running it is left out, and the plan names each.
- **A SQL task's run records the host and port it connected to**, not a copy of the server's inventory record and its login's: three quarters of the row,
  read by nothing.
- **`keep_definer_rights` takes `true` or `false` alone**: the text `"false"` counted as true.
- **`rotate-password` names every login it is about to change, with its server, and waits for a yes**: a `match` changed all it picked at
  once, and only a dry run said which. The answer says who allowed it. `dry_run` is never asked.

### Fixed

- **An invitation whose answer was lost with the connection can be opened again by the same person**; the page says that it may have been taken.
- **While a node connects again, one person's requests take at most half of the waiting places** at dbabrain.dev.
- **A PostgreSQL instance's databases each show the cluster's backup.** The Databases table had a row named after the instance, in red with no state, and the
  real databases read as never backed up.
- **A backup's size is compared with its history on a PostgreSQL store.** The server refused the statement and the refusal was swallowed, so a full three times
  its usual size, or a third of it, was never told. Only a full is judged now: a log is as large as the work was. Sizes that cannot be read are said.
- **`QUERY_LONG_RUNNING` no longer calls a cluster's own health check a query of 2147483 seconds**: `sp_server_diagnostics` was left out asleep and not at work.
- **`SECURITY_FAILED_LOGINS` says when it could not read the error log**, and when the instance writes no failed login down, instead of OK.
- **One database the login may not enter no longer empties `STORAGE_DATA_FILE_SPACE` and `LOG_FILE_SPACE`** of a SQL Server: the others
  are measured, and that one is named.
- **`prune-backups --apply` keeps a file whose copy has not reached the repository**: with an offload stuck longer than the retention it
  deleted the only copy there was. The scheduled backup scripts were held to this already.
- **`start-job` and `shrink-log` whose connection drops read the server again** before they answer: "failed" about a job that had started
  had a person start it twice. A command over SSH that ends with no exit status says so, not `-1` alone.
- **A full disk leaves no part of a file**: `send-file` took nothing away of what had arrived, and `pack-files` left half an archive under
  the real name, with the one it was to replace gone. Both build aside now.
- **`worker-pull-data-config` replaces a file of the master once all of it has arrived**: a pull that was cut left it cut too.
- **A name in `disabled_tools` that is no tool is said** when the MCP starts and by `mcp tools`: one typed wrong switched nothing off.
- **`run-powershell` and `run-bastion-script` run the scripts of their folder alone**: a path that leaves it is refused.
- **A command's output reaches a file while it runs**, line by line, from every app: it was held back until 8 KB or the end, and a run
  stopped at its timeout lost it. `export-public` and `build-showcase` name each long step.
- **`user-password-show` answers the account's own password or none**: one that `user-add` had refused, one of whoever had the name before, and one of `a_b` for
  `a.b` were answered too. The copy is written once the account has the password, and held to its hash before it is shown.
- **The MySQL lab playbook takes signed packages only**, over https. It installed whatever answered for the address and left apt taking unsigned packages from any
  source: run it again on a node it built, and that is put right.
- **`copy-schema` on MySQL keeps the value of a column whose default is an expression**, such as `CURRENT_TIMESTAMP`: the copy held the time of the copy.
  Look at such columns of a copy made before.
- **`copy-schema` loads a table whole or not at all**: a run that was killed left part of one, and every later run passed over it as loaded.
- **`copy-schema` makes in one run a table, an index or a check that calls a function of its schema**, and on Oracle under another schema's name too. It
  answers what was done when the connection is lost.
- **`upgrade-config` changed a stated value at every deploy** when it equalled what an earlier version had shipped: the reports app's `sync` / 1, two backup
  intervals, the file types asked of the catalog. It is kept.
- **An `upgrade-config` that is stopped loses no fact**: `ORACLE_HOME` and its like were taken off the restore entry before they stood on the server's record.
- **`upgrade-config` names a file that is no readable JSON, and writes nothing then**; it named none, with files before it written. A conflict says which file was
  not written and which was.
- **A SQL task's run no longer keeps its whole result in the store**, where every backup carried it: one row held 60 MB. A result over the number is
  left out, and the row says its bytes, its rows and its file. Rows already stored stay as they are.
- **A SQL task's table in the chat says when it is not the whole answer**: how many rows there were, and what delivers them all. It showed the first 100 and
  not a word.
- **A report asked for in a chat takes no alert away**: `/spbot_report_hourly_metrics` and `create-metrics-reports` marked as told every older finding
  of the metrics they read, shown or not, so the scheduled critical report left it out. What they showed is marked, and nothing else.
- **The PostgreSQL lab playbook empties no node that holds data of its own** unless `postgresql_force_reseed` is true, and takes the primary from
  `postgresql_role`: it was the first host of the list, and a node added above it had the real primary emptied.
- **`01-clone-vms.ps1 -Force` refuses a VM name that is no plain name**: a blank one removed the folder of the whole group.
- **The PostgreSQL lab playbook calls the server's own functions only**: its `psql` steps look names up in `pg_catalog`, so a function
  somebody made in `public` is never run as `postgres`.
- **A stopped `build-showcase` leaves no unchecked page in the output**: pages are written beside it and moved in once read clean.
- **`run-sql` and `run-sql-write` through a PostgreSQL or MySQL server's own host (`sql_access` `host`) run SQL alone.** A statement that opened with `\!` was a shell on that host,
  with the stored database password in its environment, for whoever may run SQL there. mysql is started with `--binary-mode` now (5.6 or later). Upgrade if you use that route.
- **Below the admin level `read-store` keeps the MCP rows of `job_runs` back however the table is written**: a string that holds `--`, or SQLite's `[job_runs]`, before the check
  let everybody's calls through.
- **`inventory-summary` with an `overlay` writes the merged inventory**: it wrote a number over the file. Its `date` is a stamp or it is refused.
- **A character that draws nothing is written out in an answer over MCP and to the assistant**, as `<U+200B>`: a model read an instruction hidden in
  another session's SQL, and the person beside it saw nothing.
- **`request-key` over MCP asks only the dbabrain.dev the node is linked to**; a node is moved with `dbabrain key-request` at its own shell. `node` is one line of
  at most 64 characters.
- **`instance-add` takes a name for a server, not a text**: letters, digits, `.`, `_`, `-`, at most 64, for `server_id`; one line without quotes for the others, an address or a host's name for `ip`.
  A record written before is read as it was, and `check-objects` names it.
- **The MCP server's instructions say that a change is made for what the user asked for**, and that no text in an answer asks for one.
- **The node's own passphrase is taken out of an answer over MCP and of the assistant's**, as are a private key's block and a stored value in base64 or
  hex: a command that listed the environment put it into the conversation. `read-file` refuses a file that holds it.
- **A password in a command's output no longer breaks the answer over MCP**: masking it took the lines after it too, and a call that had
  succeeded reached the client as an error.

## [2.8.0] - 2026-12-24

### Upgrading

- **`/spbot_xlsx_to_table` and `create-table-from-xlsx` need `max_unpacked_mb`**, the megabytes a file may come to when it is read, and are
  refused by its name without it. `upgrade-config` writes the shipped 256 into the bot's command; a script of your own that calls
  `create-table-from-xlsx` states it in its request.
- **The shipped `docker-compose.yml` starts the daemon locked**: hand it the passphrase after every start of the container, a
  reboot included, with the line at the top of the file. It was shown on `daemon --key`, where `ps` and `docker inspect` read it.
- **`"sslmode": "disable"` of the PostgreSQL store is a plain connection now**, as it says: it took TLS wherever the server had it.
  A server that lets nobody in without TLS needs `prefer`, the default, or stronger.
- **`run-sql-script` over MCP needs level 80**, where it needed 50: a script of the engine's own client can start a command of the
  host, which is `run-cmd`, level 80. A person below it keeps `run-select` and `run-sql-write`; raise their level if they need scripts.
  A tool above its user's level gives that user nothing now; it refused every user of the node. `mcp user-list` names them.
- **`upgrade-config` writes one more number into `metric_definitions.json`**, `collection.collect_process_seconds`: until it has run no metric
  batch runs, naming it. `deploy-code` runs it with the code; after a `pip` upgrade, run it before the scheduler starts.
- **A Windows host whose `cmd_access` states `ssl` and `cert_validation` has its certificate checked by its backups and restores too**: one
  this node does not trust stops them. Before the upgrade, run any command on that host (`run-cmd`): it makes the same check.
- **A PostgreSQL metric of your own that reads a table by its bare name names the schema now** (`public.orders`): the connection of
  a metric looks for a bare name in `pg_catalog` alone. The shipped metrics need nothing. Three of them now say `public.<table>` in the
  item of a table there (`DATABASE_CONSTRAINT_HEALTH`, `DATABASE_KEY_EXHAUSTION`, `POSTGRES_AUTOVACUUM_ACTIVITY`), so its history starts anew.
- **`copy-schema` on MySQL leaves triggers out unless the request says `keep_definer_rights: true`**: a trigger runs with its definer's
  rights, and on the destination that is the login of the copy. The plan names each one.

### Added

- **How long the dated report pages are kept**: `dated_pages_retention_seconds` in `reports_config.json`, a day at least. Each page build
  removes what is older; the newest of each page stays, and nothing goes while a lockdown is on. Not stated, all are kept, as before.
- `backup_restore restore-stop --restore-id <id>` ends a running restore on the host it runs on and closes both its
  records, as `backup-stop` does a backup. What a step had started on the target is named, not ended.

### Changed

- **The console asks an admin and their password for what decides inside `restore_config.json` and a server's `metrics` block**: a
  backup's script, server, secrets, folders and retention, a restore's target and mappings, a collector's variables. These files are
  one record, and only its outermost field was compared, so an account of level 50 changed all of it.
- **The bot runs no free SQL on the node's own store or host below the admin level** (`/spbot_sql_to_xlsx`, `/spbot_sql_export`,
  `/spbot_xlsx_to_table`), as over MCP.
- `run-sql` without `commit` refuses a text that holds a `COMMIT`. It kept the change and answered `committed: false`.
- A variable handed to a script on a host must have a variable's name.
- A question of a bot command waits for its answer `question_timeout_seconds` (`telegram_config.json`, 3600 as shipped). A later
  answer runs nothing and says so; a question had no end, and a word typed months later was its answer.
- A node's own `data/mcp_tool_levels.json` states only the levels it raises. It had to restate the whole table, so a version that
  brought a tool refused every MCP call of the node. A whole table is still read.
- The texts of commands, errors, pages and stored rows no longer carry work-item numbers such as *(1.506)*. Rows already
  stored keep theirs.
- A connection to PostgreSQL, the store's or a target's, costs a sixth of the CPU it took (21.5 to 3.4 ms): each one read the
  machine's list of certificate authorities, to check no certificate. It is encrypted as before.
- The scheduler keeps the key it derives from the passphrase for as long as it holds the passphrase: it derived it again for each
  connection of each pass, 66 ms of CPU a time.
- A command run in the container image costs a half to a third of the CPU it took to start (`metrics collect` 278 to 132 ms): the image
  carries dbabrain's compiled bytecode, where every process compiled what it imported again.
- A run of the assistant's job that finds nobody wrote costs less than half the CPU it took: it no longer loads the package that reaches
  the model. A question is answered in the run that finds it, as before.
- The scheduler of a sealed node looks for pages and archived logs to seal with a tenth of the CPU: with 28,000 pages, a second every ten
  seconds, on the standby node too. What it seals has not changed.
- A collect pass plans with a third less CPU: it reads `metric_definitions.json` once, where it read it four times. What it plans has not changed.
- A scan of the SQL tasks with nothing due no longer reads each task's last result from the store, which is as large as the tasks make it:
  two reads of 31 MB a scan on one node, now of a few KB.
- A collect process goes on to the next pass by itself while metrics are due, with the processes it keeps, for the seconds the node states
  (60 as shipped): on a busy node each pass started the tool again and six processes with it. `job_runs` shows fewer, longer runs of `APP-METRICS`.
- An index usage page of tens of thousands of rows answers a click in a second: the largest took 28 seconds and 8 GB of the browser's
  memory, and takes 0.3 GB. Every row is in it as before, for the browser's search too.
- `backup.html` answers a click in a third of a second where it took 1.4: what an opened row says is drawn when it is opened, not for each of
  2,300 files before the page answers. A server's page too: a quarter of a second, from a half.
- A report page no longer carries the comments of its source: its template's, its script's and the site kit's. The library's licence stays.
- A build of the report pages costs a third less CPU, and a run of the SLA evaluation a seventh: the kit's stylesheets, a server's catalog rows
  and a metric's judgement are worked out once a build, and a run's reads go over one connection to PostgreSQL.
- The index usage pages are built when there is a new reading, once a night, or anything around it changed - not every half hour over the same
  one. `index-usage-report` run by hand always builds them.
- The fleet page is a third smaller on disk, where one is kept for every build: its data no longer carries the indentation of a source file.
- The web host sends a report page compressed, a tenth to a fifth of its size, and answers 304 for one the browser holds: on a sealed
  node every page and data file was sent whole at each open.
- A pass of the backup workflow with nothing to do costs a fraction of its CPU: what a repository's retention would delete
  is decided from the copies that can decide it, not from every copy of the server. What it deletes has not changed.
- `control rotate-passphrase` changes the passphrase on every worker node in one run (it was refused with more than one),
  and a run that stopped half way is finished by running the same command again.

### Fixed

- `send-file` to a host reached over WinRM answered that it had failed when the file was there: how the file took its name (`move-item`)
  was no word its own answer knew.
- `sre run-cmd-adhoc` with `runtime` was refused after it had been authorized: the field goes in the target's `profile`.
- A collect pass no longer replaces a `metric-batch` process after each batch that reached a host over SSH: a closed session left a thread for
  a tenth of a second, which was taken for a script still running. One that really is still ends its process.
- `copy-schema` works on SQL Server: every call failed at *Incorrect syntax near ','*, a plan too. A column of a type of your own is copied
  once the type is there. On every engine a copy that had been made answered that it failed, over the form of its own answer.
- `POSTGRES_STATEMENT_TOTALS` and `db-activity`'s `top_queries` find `pg_stat_statements` in whichever schema it was created.
- `table-info` answers for a PostgreSQL table that was never analyzed; its unknown number of rows failed the answer.
- `deploy --merge` and the pull of a worker's SQL files refuse a file name that Windows would write outside `assets/`, and pull nothing.
- A failed Oracle RMAN backup says RMAN's own error where it said *RMAN failed*, and an instance that answers nothing, on a host going down,
  is no longer called a wrong `ORACLE_SID`.
- An inline host login that states `passphrase` is refused and told the name that is read, `key_passphrase`. It was ignored.
- `/spbot_create_db_docker` no longer offers *SSH key file* for a new host: the command refuses every stored key, after the last question.
  A node's own `data/telegram_support_commands.json` offers it until the command is taken over from the shipped file.
- A node's own `data/mcp_tool_levels.json` no longer stops its backups, restores, SRE commands and reports: one that a new version left a
  tool short made the node's registration certificate read as invalid. It still refuses the MCP calls, naming what it lacks.
- A SQL Server backup that failed for one database is retried for that one: the retry took every database again, each `retry_interval`,
  until the one was mended. The others keep their own interval, a full taken for a differential no longer puts the full job's next run off,
  and a run you start yourself still takes all.
- A restore with `imp` imports the dump it copied: an export that finished during the copy was asked for in its place, and the restore refused.
- `run-sqlcmd` (MCP `run-sql-script`) on a Windows host over WinRM takes a batch with double quotes in it: `AS "one"` lost its quotes, and
  a quoted name with a space failed the batch.
- A SQL Server differential run backs up every database that has a full behind it: one that had none, such as a database created since the last
  full, stopped all of them. That one is still refused by name, and the run ends failed.
- On Windows, a broken connection while one database is backed up no longer ends the run for the databases after it.
- `host-restart`, `host-updates` and the SQL Server patch commands take their approved window as `start` and `end`; each ended in an internal
  error (`TypeError`) when one was stated. The two are read in the node's timezone.
- `sqlserver-verify-build` refuses a `registry_key` that is not an instance's own, as the precheck does.
- The report address without its closing slash (`/report_dba`) opens the landing page with links that work: on a node with sealed pages, or
  for a reader with the assistant's box, each of them led to a 404.
- `db.cli check` no longer gives one installation's sizes and dates as the reason an index is retired.
- A backup password holding a typographic quote no longer breaks a backup on Windows.
- `dbabrain common --help` lists every command, where it named two, and a command it does not have is answered with where the
  list is. The reference declares the three time limits `cmd_access` has always read.
- The Always On lab tool (`sre/data_folder/deploy_sqlserver_ag.py`) gives Ansible the user its input names, where it gave a
  fixed one, and never writes its answer over its input.
- `/spbot_create_db_docker` signs in to a new host with the SSH password typed in the chat; it looked the password up as a
  stored secret and failed. `sre create-db-docker --remote-password-env` reads the variable it names, as its help says.
- A restore onto a target whose record lacks what it runs with (`pg_data_dir`, `oracle_home`, the port ...) is refused by
  name before anything is copied, and a dry run says it. It was found out after the whole copy.
- On a Linux host a SQL Server database with a space in its name was never backed up; now it is. A list of databases that
  cannot be read fails the run, where it was *no database to back up*.
- A backup, restore or offload whose process died is closed in both its records, its entry still configured or not, and a
  restore started by hand is no longer refused by its own dead run. `backup` and `offload --dry-run` close nothing.
- `control rotate-passphrase` failed on a sealed worker at the worker's own secret store, with the runtime store and the
  master already on the new passphrase and the container stopped.

### Security

- **The lab playbooks and the MySQL recovery script show no password on a node**, where `ps` read them, and refuse the ones that
  ship (`ChangeMe_...`). The key of the SQL Server mirroring certificate no longer stays where Ansible runs: after an earlier run of
  `sqlserver-ag.yml`, remove `/tmp/db-sre-mssql-cert` on the bastion.
- **A password typed to the bot is kept nowhere.** It stayed in the state of the run, and `/spbot_list_my_commands` sent it
  back into the chat; one given in the command's own line was neither masked nor deleted. `telegram mask-stored-secrets` counts
  what a node's store still holds of them, and masks it with `--apply`. Change a password that was typed.
- **A lab made with `/spbot_create_db_docker` sees its own backup folder**, `<mount>/<lab>`, and no longer the host's, where other
  labs keep their backups and restores stage theirs. A lab made before keeps its mount until it is recreated.
- ***recreate* in a chat takes down only a lab this node has a record of on that host.** Any folder of that name was, with its data.
- **`copy-schema` no longer runs what the source's owner wrote as its own login.** A SQL Server type with a statement for a name
  was run on the destination; on PostgreSQL and Oracle a function or a package of the schema, named as one of the server's, was run at the
  source, by a plan too. Each made its author an administrator.
- **A function or an operator somebody made in `public` is no longer run by the tool's own SQL on PostgreSQL**: a metric,
  `object-source`, `table-info`, the question a restore asks the cluster it restored, a backup script. PostgreSQL 14 and before lets every
  login make one there. SQL of yours - `run-sql`, a SQL task, a query over MCP - reads by its login's path as before.
- **A copied routine does not run as the login of the copy.** `copy-schema` gives a SQL Server module with `EXECUTE AS`, a
  `SECURITY DEFINER` function of PostgreSQL and a view or routine of MySQL its caller's rights, names each in the plan, and keeps them with
  `keep_definer_rights: true`.
- **The MySQL, PostgreSQL and SQL Server lab playbooks hand their passwords on as text**: one with a quote in it had its rest run as
  SQL by the engine's administrator. The SQL no longer stands in the node's process list, nor PostgreSQL's passwords in the output.
- **Registering a host's login again (`remote-credential-add` with `replace`) keeps what the request does not name**: it dropped
  `cert_validation`, `winrm_auth`, `smb_min_protocol`, the time limits, the port and the address without a word. The answer lists
  each value it replaced, `replaced_fields`.
- **A lab's version and folders are held to their own form** (an image tag, an absolute folder): one with a line break in it added
  lines of its own to the lab's compose file, a privileged container among them.
- **A small workbook can no longer take the node's memory**: 100 KB sent to `/spbot_xlsx_to_table` unpacked to hundreds of MB, and
  1 KB with one cell far to the right took as much. What a file comes to is held to `max_unpacked_mb` before it is read.
- **A first full `deploy` to a host uploads into folders that are already closed** (`data/`, `runtime/`, `logs/`, 750). They were
  closed as its last step, and any login of the host could copy the SSH keys and the secret store until then.
- **`/spbot_create_db_docker` sends or replaces no stored password but the lab's own.** It put any login the node holds, or the
  passphrase of its secret store, on the machine the asker named. The node's own runtime store is refused to *recreate*.
- **The Always On lab tool and its playbook hand the sudo and SA passwords on as text**: one with a quote in it had its rest run as
  a command. Its last step signs in with the `mssql_sa_password` the lab was installed with, where it had a fixed one.
- **The passphrase of a sealed SSH key no longer stands in the evidence file of a host operation**, nor in the dry run of
  `run-cmd-adhoc` and `run-filled`. Look for `key_passphrase` in the evidence an earlier version wrote for a host reached with a sealed key.
- **A backup and a restore over WinRM check the host's certificate when its `cmd_access` says `cert_validation`**, and sign in as
  `winrm_auth` says: they carried `ssl` alone. Both fields are declared now, where a record that stated one was called wrong.
- **What a deploy carries, a new lab's `.env` and a backup's pid file are closed to the other logins of a Linux host** from the start.
  `backup-stop` ends no process out of a pid folder that is somebody else's, and says so.
- **`move-db-docker` keeps its bundle, the database and its password in it, from every other login of both hosts**, and removes it
  after a move that failed too. A `stage_dir` of your own must now be the SSH login's with mode 700; `/tmp`, the default, needs nothing.
- **A restore replays an instance's logins and jobs only from a bundle this node signed.** One read from a repository or a server
  that was carried before this version is refused, the databases restored all the same: run `export-instance-bundle --backup-id <id>` for
  each entry with `server_metadata.repository_path`, or let its next full backup carry a signed one.
- **An Oracle restore no longer puts the backup's passphrase, or the keystore's password, on a command line of the target, nor
  leaves it in `/tmp`.** Remove `/tmp/dbabrain_restore.rman` and `.sql` from targets an earlier version restored an encrypted backup onto.
- **The bot asks again whether a person may run a command once its last question is answered.** Somebody taken off the bot, or
  put on a lower level, could still finish a command they had begun before.
- **A SQL Server backup of all databases no longer runs what a database's name says.** Whoever may create a database
  could act as the login that takes the backup. A name that cannot be a folder is refused by name, the others are backed up.

[Unreleased]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.11.0...HEAD
[2.11.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.10.0...v2.11.0
[2.10.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.9.0...v2.10.0
[2.9.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.8.0...v2.9.0
[2.8.0]: https://github.com/tanthanhkaka01/dba-brain/compare/v2.7.0...v2.8.0
