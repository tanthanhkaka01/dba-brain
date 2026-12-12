"""What each MCP tool says it does - its own sentence, a verb first, and which sibling to take instead (1.3.0, 1.439).

Glama's TDQS review of 1.2.0 (2026-11-27, C 2.5/5): *many tool families overlap heavily - fetch/send/pull/push/relay/
copy-files, run-sql / run-sql-write / run-sqlcmd, delete-file / delete-verified-files / delete-empty-folders ... an
agent can easily pick the wrong variant.* Until 1.3.0 a tool's description was its request entry's ``one_line`` - a
sentence written to describe a REQUEST - opened by ``dbabrain common.cli `x`:``, which pushed what the tool does out
of the first words an agent reads.

ORD 516 (the operator, 2026-12-08) made the tools one per object (``lib.mcp_tools.TOOLS``). The operator's condition
for grouping, from 2026-12-02: *a grouped tool's description gets long and the AI runs the wrong thing - e.g. deletes
a folder that still has files*. So a tool of several operations says each one's effect in one line, the destructive
ones first, each with its own guard (``empty-folders: ... only if empty``) - never one sentence for all of them.

The reference's ``one_line`` stays what it is for: describing a request (``read-config-reference``, ``--help``).
"""

from __future__ import annotations

#: ``run-sql-write`` - the write half of run-sql, its own tool.
#: What run-sql and run-sql-write answer for a server the inventory reaches on its host (1.517).
HOST_ROUTE_TEXT = ("A server the inventory reaches on its own host (sql_access host) is run there by the engine's "
                   "client, signed in as the host's OS user (login: os in the answer): values come back as text on "
                   "Oracle, PostgreSQL and MySQL, and params / named_params are refused - put the values in the SQL.")

SQL_WRITE_TEXT = ("Run one statement that changes data or schema on one server (INSERT, UPDATE, DELETE, DDL), kept "
                  "only when the request says `commit` (or `autocommit`) true - otherwise rolled back. A SELECT goes "
                  "by run-select; a whole script (GO batches, a .sql file) by run-sql-script." + "\n" + HOST_ROUTE_TEXT)

TOOL_TEXT: dict[str, str] = {
    # --- read ---------------------------------------------------------------------------------------------------
    "list-targets": "List every server this node can address - its server_id, engine, host and whether it is "
                    "active. Start here: every other tool names a server by this server_id.",
    "list-objects": "List what one instance holds, with the state the engine reports. `view`:\n"
                    "- databases: the instance's databases (online, restoring, read-only ...);\n"
                    "- schemas: one database's schemas;\n"
                    "- jobs: the jobs of the instance's own scheduler (SQL Server Agent, Oracle's scheduler, pg_cron, MySQL "
                    "events) "
                    "and whether each is enabled.\n"
                    "One table's columns or an object's source: read-object.",
    "list-files": "List files where they lie, without hashing them. `view`:\n"
                  "- folder: every entry under a folder on a host - kind, bytes, modified time;\n"
                  "- share-folder: every file under a folder of a Windows share, with size and modified time;\n"
                  "- backup-sets: the backup files a directory holds, by database and kind (full, diff, log) with "
                  "their times;\n"
                  "- prune-plan: which of those backup files a retention rule would remove - a plan, nothing is "
                  "deleted.\n"
                  "To hash or read a file: read-file. To delete: delete-files.",
    "read-instance": "Read what one database instance is doing now, by asking the engine; changes nothing. `view`:\n"
                     "- status: reachable, and each database queryable at the depth asked - a real statement is run, "
                     "not a state column read (SQL Server, PostgreSQL, Oracle, MySQL);\n"
                     "- requests / blocking / waits: what runs now, who blocks whom, what it waits on;\n"
                     "- top-queries: the top queries since their plans were cached;\n"
                     "- transactions: every open transaction, oldest first, with its age, the locks it holds, whom it blocks "
                     "and the application user behind it (SQL Server's context_info, PostgreSQL's application_name, "
                     "Oracle's client identifier and module);\n"
                     "- deadlocks: the last deadlocks the engine keeps (SQL Server: system_health; MySQL: the latest, from "
                     "InnoDB) - each one's statement, the locks it held and the one it waited for;\n"
                     "- errorlog: the engine's error log, newest line first (SQL Server's; PostgreSQL's log files, "
                     "logging_collector on; Oracle's alert log; MySQL's performance_schema.error_log) - log_number "
                     "0 is the current log, search filters the lines.\n"
                     "An engine without a view answers so, naming the engine. To end a session: kill-session.",
    "read-object": "Read one database object's definition. `view`:\n"
                   "- table: its columns (type, length, nullable, identity, computed, default), its indexes (keys, "
                   "included columns, filter, unique, disabled), row count and reserved MB;\n"
                   "- source: the definition of a procedure, function, view or trigger by name (on Oracle also a "
                   "package or type).\n"
                   "A statement's plan: read-query-plan. The databases and schemas themselves: list-objects.",
    "read-query-plan": "Read one statement's estimated plan without running it: SQL Server SHOWPLAN_XML with cost, top "
                       "operators and missing indexes; PostgreSQL and MySQL EXPLAIN without ANALYZE; Oracle EXPLAIN PLAN "
                       "as DBMS_XPLAN prints it, rolled back.",
    "read-file": "Read files on a host, their bytes proven. `view`:\n"
                 "- content: one small file's bytes, proven by size and sha256 (a node's own secret files are "
                 "refused);\n"
                 "- sha256: hash files on the host that holds them (or on this node), one sha256 each.\n"
                 "To list a folder: list-files. To copy a file here: fetch-file.",
    "read-host": "Read one host's state; changes nothing. `view`:\n"
                 "- facts: OS, uptime, CPU, memory, disks, and the state of the services named - over the host's OS "
                 "login;\n"
                 "- ports: which management ports (SSH, WinRM, RDP ...) answer - no login used.\n"
                 "To start, stop or restart: manage-host. To run a command: run-cmd.",
    "read-node": "Read this dbabrain node itself. `view`:\n"
                 "- status: what this installation is - version, host, role, CPU, memory, disk and the app commands it "
                 "schedules - read from the machine, without the store;\n"
                 "- key: this node's dbabrain key, read offline (holder, expiry), and dbabrain.dev asked whether it is "
                 "still good.\n"
                 "To get or renew the key: request-key.",
    "read-store": "Read dbabrain's own runtime store (job runs, metrics, the backup catalog, SLA). `view`:\n"
                  "- schema: its tables and their columns, or one table's columns with types (`table`);\n"
                  "- query: one read-only SELECT (`sql`), rows capped at `max_rows`, always rolled back.\n"
                  "A live server is read by read-instance or run-select.",
    "read-config-reference": "Read what a config object's fields mean, from the reference this version ships - a "
                             "shared block (time_window, notify, cmd_access ...) or a whole record (backup_entry, "
                             "sql_command, db_instance ...). To check this node's files against it: check-config.",
    "read-guide": "Read this build's operating guide for agents and operators - how a node is set up, run and checked. "
                  "Printed only; write it where you need it.",
    "check-config": "Check this node's configuration and what it could leak; changes nothing. `check`:\n"
                    "- objects: required fields and values against the reference this version ships (config alone);\n"
                    "- references: pointers from one file into another that land nowhere (config alone);\n"
                    "- credentials: every target resolves a login (config alone);\n"
                    "- secrets: LOGS IN to the host or database each stored secret belongs to, and reports which "
                    "authenticate;\n"
                    "- secret-literals: a folder tree scanned for this node's secret values written in plain text;\n"
                    "- identifiers: a folder tree scanned for this estate's real identifiers (addresses, server_ids, "
                    "credentials, people) before files are shared.",
    "check-instance": "Check one instance against what it should be, read-only; a verdict and what differs. `check`:\n"
                      "- restore: restored databases are really usable - not left RESTORING, MOUNTED or in recovery - "
                      "by asking the engine;\n"
                      "- metadata: the instance compared with an exported metadata bundle (copy-instance-metadata) - every "
                      "login of the bundle there, no orphaned user (SQL Server) or orphaned definer (MySQL);\n"
                      "- patch-precheck: whether it is safe to apply a SQL Server cumulative update now (host, "
                      "installer, SQL gates, maintenance window);\n"
                      "- patch-build: whether it reached the build the update should give;\n"
                      "- compare-databases: two databases side by side, on one instance or two - their tables, each one's rows (counted with exact), and what one has that the other lacks; read only.\n"
                      "To apply the update: apply-patch.",

    # --- write: SQL and commands ----------------------------------------------------------------------------------
    "run-select": "Run one SELECT on one server and return its rows - checked to be a single SELECT, always rolled "
               "back. To change data use run-sql-write; for a whole script (GO batches, RESTORE ...), "
               "run-sql-script.\n" + HOST_ROUTE_TEXT,
    "run-sql-write": SQL_WRITE_TEXT,
    "run-sql-script": "Run one script whole with the engine's own client where the server runs (its host or its "
                      "container) - sqlcmd for SQL Server (GO-separated T-SQL), psql for PostgreSQL, mysql for MySQL, "
                      "sqlplus for Oracle; it stops at the first error. It cannot be rolled back. A single "
                      "statement goes by run-select or run-sql-write.",
    "run-cmd": "Run one shell command or script on a host over its OS login (SSH, or WinRM on Windows) and return "
               "its output. To read a host's state: read-host; to start or stop a service: manage-host.",
    "run-backup": "Run or stop one backup on the host the database runs on. `operation`:\n"
                  "- stop: stops a running backup - its process tree first, then its database sessions;\n"
                  "- start: runs one backup (full, diff or log) and reports whether it really completed.\n"
                  "The files a backup wrote: list-files view backup-sets.",
    "run-restore": "Run one restore step on one engine. `operation`, in this order:\n"
                   "- key: before full - SQL Server: imports the backup-encryption certificate an encrypted "
                   "backup can only be restored with; Oracle: places the source's TDE keystore in the target's "
                   "WALLET_ROOT/tde and opens it (never over the target's own); PostgreSQL and MySQL have no "
                   "engine key;\n"
                   "- full: the full backup (on PostgreSQL the base backup chain);\n"
                   "- diff: a differential or incremental on top of the full;\n"
                   "- log: logs, WAL or archived logs, to the latest or a point in time;\n"
                   "- metadata: applies named .sql files (logins, roles, permissions, jobs) to a restored SQL Server, "
                   "in the order given.\n"
                   "Staging first: manage-staging. Then check-instance check restore.",
    "run-metric-batch": "Run one target's metric items one after another and return each raw answer - the metrics "
                        "app's own execution step. Metric settings: manage-metric.",

    # --- write: one object, several operations --------------------------------------------------------------------
    "manage-staging": "Get a restore's staging folder ready on its target. `operation`:\n"
                      "- finish: gives each backup file that travelled its source's times and opens the folder to the "
                      "engine that restores from it;\n"
                      "- prepare: makes the folder ready and says which backup files still have to travel there; "
                      "copies and removes nothing.\n"
                      "The files travel by copy-files; the restore is run-restore.",
    "manage-instance": "Change one registered database instance in this node's inventory. `operation`:\n"
                       "- remove: removes its record from db_instances.json, and clears what points at it - a plan "
                       "unless apply;\n"
                       "- remove-from-report: takes it off the report's canonical inventory only (not off "
                       "db_instances.json) - a plan unless apply;\n"
                       "- set-active: switches it on or off for every app at once; nothing is removed;\n"
                       "- add: registers a new instance and its login (db_instances.json, users.json).\n"
                       "Its login alone: manage-credential. Any other list record: manage-config remove-entry.",
    "manage-credential": "Change one login this node keeps. `operation`:\n"
                         "- rotate-password: CHANGES the database login's password ON THE SERVER, re-authenticates on "
                         "a new connection, then stores it;\n"
                         "- remove: removes one login from users.json by its credential_name - a plan unless apply;\n"
                         "- add-host-login: registers an OS login (SSH or WinRM) for a host, and the cmd_access that "
                         "uses it, so run-cmd and read-host can reach that host;\n"
                         "- add-share-login: stores the login Windows uses for a host's share paths (cmdkey);\n"
                         "- seal-ssh-key: seals an SSH private key (or generates and seals one), its passphrase kept "
                         "as a secret ref.\n"
                         "A password itself never travels through MCP: it is typed at the node (secret-set).",
    "manage-sql-task": "Register a scheduled SQL task. `operation`:\n"
                       "- add-command: its script - what it runs - by name;\n"
                       "- add-target: a server for a registered script to run on, when, and where its output and "
                       "alerts go.\n"
                       "To remove one: manage-config remove-entry.",
    "manage-metric": "Change how one instance's metrics are collected and graded. `operation`:\n"
                     "- switch: a metric, a collector type or all metrics on or off;\n"
                     "- set-severity: remaps how one metric's statuses are graded (warning -> ok ...), one remap or a "
                     "list;\n"
                     "- set-env: sets or removes the inputs a collector script reads (a folder, a service list, a "
                     "port).\n"
                     "To run the items now: run-metric-batch.",
    "manage-app-command": "Change one scheduled app command. `operation`:\n"
                          "- set: its schedule or state, field by field.",
    "manage-config": "Change this node's config files as a whole; connects nowhere. `operation`:\n"
                     "- remove-entry: removes one record from a data/*.json list that has no tool of its own, found "
                     "by matching fields - a plan unless apply (an instance or a login: manage-instance / "
                     "manage-credential remove, which also clear what points at it);\n"
                     "- upgrade: moves the files to this version's shapes after an upgrade - a plan unless dry_run is "
                     "false;\n"
                     "- standardize-names: rewrites data/*.json to the standard field names (enabled -> active ...) - "
                     "a plan unless dry_run is false;\n"
                     "- lift-example: copies one config file into its *.example.json, this estate's values replaced;\n"
                     "- encrypt-secrets: encrypts the plaintext secret file into the encrypted store - after every "
                     "edit of it.",
    "manage-host": "Restart a host or change its services, and prove the state reached. `operation`:\n"
                   "- restart-host: restarts the whole machine and proves it came back with its named services "
                   "running;\n"
                   "- install-updates: installs the OS updates the host is waiting for (dry_run: true lists them), "
                   "says what is left and whether a reboot is needed - restart: true reboots it;\n"
                   "- stop-service / restart-service: stops or restarts the named services and waits for the state;\n"
                   "- start-service: starts the named services and waits for them.\n"
                   "Each is an emergency action, confirmed and with a reason. To only read: read-host.",
    "manage-job": "Act on one job of the instance's own scheduler - an emergency action, confirmed and with a reason. "
                  "`operation`:\n"
                  "- disable: its schedule stops firing until someone re-enables it; a run in progress is NOT "
                  "stopped (SQL Server Agent, Oracle's scheduler, pg_cron, MySQL events - their definer kept). "
                  "Re-enabling is run-sql-write with commit: SQL Server EXEC msdb.dbo.sp_update_job @job_name = "
                  "N'<job>', @enabled = 1; Oracle BEGIN DBMS_SCHEDULER.ENABLE('<owner>.<job>'); END; "
                  "(DBMS_JOB: DBMS_JOB.BROKEN(<id>, FALSE)); pg_cron SELECT cron.alter_job(<jobid>, active := true) "
                  "in pg_cron's database; MySQL ALTER DEFINER = <its definer> EVENT <db>.<event> ENABLE (a bare "
                  "ALTER EVENT makes the login running it the definer);\n"
                  "- start: hands it to the scheduler now, on top of the load already there - started, not finished "
                  "(SQL Server Agent, Oracle's scheduler; pg_cron and MySQL events have no run-now).\n"
                  "The jobs and their state: list-objects view jobs.",
    "manage-lab-database": "Build or move a lab database instance in Docker (PostgreSQL, MySQL, SQL Server, Oracle). "
                           "`operation`:\n"
                           "- move: moves one lab instance, data included, to another host;\n"
                           "- create: builds one, here or on an Ubuntu host over SSH.",

    # --- write: one operation -------------------------------------------------------------------------------------
    "kill-session": "Kill one session by its session_id (SQL Server's spid, PostgreSQL's pid, Oracle's SID, "
                    "MySQL's connection id) - an emergency action, shown first, confirmed and with a reason; its "
                    "open transaction rolls back, and the engine's own sessions are refused. Who holds what: read-instance view transactions or blocking.",
    "shrink-log": "Shrink one SQL Server database's transaction log file - an emergency action, confirmed and with "
                  "a reason.",
    "apply-patch": "Apply a staged cumulative update to one SQL Server instance - it is stopped and patched, and a CU "
                   "cannot be uninstalled. Run check-instance check patch-precheck first and patch-build after.",
    "copy-schema": "Reproduce one schema from one instance on another of the same engine - SQL Server, "
                   "PostgreSQL, MySQL, Oracle - tables, indexes, constraints, modules, data of the tables named - printing "
                   "the "
                   "plan unless plan is false.",
    "copy-instance-metadata": "Carry an instance's logins and what they are granted to another instance of its engine "
                              "- SQL Server's server level (logins, roles, permissions, linked servers, Agent jobs); "
                              "PostgreSQL's roles, memberships and role settings; Oracle's users, roles and grants; "
                              "MySQL's accounts and grants - each login with its password hash where the engine "
                              "gives one. `operation`:\n"
                              "- replay: applies an exported bundle to a target instance, in dependency order; a "
                              "login already there is left as it is;\n"
                              "- export: reads the instance and writes its metadata as SQL files and a manifest.\n"
                              "To compare an instance with a bundle: check-instance check metadata. Named .sql files "
                              "onto a restored instance: run-restore metadata.",
    "copy-files": "Copy files from one host to another, nothing removed. `operation`:\n"
                  "- direct: named files host to host directly - the backup repository copy, optionally encrypted on "
                  "the way;\n"
                  "- relay: one file through this node, its SHA-256 checked at both ends.\n"
                  "To this node: fetch-file; from this node: send-file.",
    "fetch-file": "Copy one file from elsewhere to this node. `operation`:\n"
                  "- file: one named file from a host;\n"
                  "- archive: one packed backup archive from a host, hashed on both sides - a mismatch is refused;\n"
                  "- share-file: one file from a Windows share to a local path.\n"
                  "From this node: send-file; host to host: copy-files.",
    "send-file": "Copy one file from this node to a host. `operation`:\n"
                 "- file: one named file;\n"
                 "- archive: one packed backup archive, hashed on both sides - a mismatch is refused.\n"
                 "To this node: fetch-file; host to host: copy-files.",
    "delete-files": "Delete files or folders on a host or a share, each by its own guard. `operation`:\n"
                    "- stray-file: one file by force, inside a folder it must be under (`must_be_under`);\n"
                    "- verified: a list of files, each only if its name, size and sha256 on the host match the "
                    "request; no wildcards, and the first that does not match stops the list;\n"
                    "- empty-folders: a list of folders, each only if it is EMPTY (hidden entries count), deepest "
                    "first; never recursive, and the first not deleted stops the list;\n"
                    "- share-file: one file on a Windows share - one exact path, never a pattern.\n"
                    "stray-file, verified and empty-folders take `dry_run` stated, true or false - true answers what "
                    "would go and deletes nothing; there is no default. share-file deletes when called. To see what is "
                    "there first: list-files.",
    "pack-files": "Pack files on the host that holds them into one archive, hashed there. `operation`:\n"
                  "- files: named files, one by one, into one archive with its SHA-256;\n"
                  "- backup-folder: a backup folder (or a list of its files) into one tar or zip, so a backup set "
                  "travels as one file.\n"
                  "Then fetch-file or send-file with operation archive.",
    "encrypt-file": "Encrypt one file with age where it lies on the repository host, for a key's public half; its "
                    "size and sha256 must match the request first.",
    "load-table": "Load a spreadsheet or CSV into a new table on one server - the table created from its header, "
                  "every row loaded.",
    "request-key": "Get or renew this node's dbabrain key: an email sign-in on dbabrain.dev approved in a browser; "
                   "the new key is kept in the encrypted store, replacing any old one. To read it: read-node view key.",
    "create-tool-root": "Create a new dbabrain tool root in a directory: config, a SQLite store, an empty inventory "
                        "and the files to edit next; nothing is overwritten without force.",
    "export-config": "Write this node's whole configuration (optionally its secrets and assets) to one bundle file, "
                     "for import-config on another machine.",
    "import-config": "Apply a bundle written by export-config to a tool root, so this machine runs the same estate - "
                     "a plan when plan_only.",
    "build-showcase": "Build a copy of the published HTML reports with every estate identifier replaced by a stable "
                      "fake one, for showing to outsiders.",
    "build-inventory-summary": "Build the inventory's dated *-summary.md (every instance, its engine and state), "
                               "optionally merging a health overlay into the inventory JSON first.",
}


# --------------------------------------------------------------------------- #
# The grouped set (ORD 516, Phase 3; mcp_tools.json tool_set "grouped")
# --------------------------------------------------------------------------- #
#: The 22 tools' texts. A tool of many values reads long, and the operator's worry (2026-12-08) was that an agent then
#: picks the wrong one or leaves out what a value needs. So every value is one line that starts with the value, says
#: its effect (the destructive ones with their guard), and a sibling is named as ``tool value``, never by a by-object
#: name the agent cannot call. What a value alone requires is said by the schema's choosing field.
GROUPED_TEXT: dict[str, str] = {
    # --- read ---------------------------------------------------------------------------------------------------
    "list-targets": TOOL_TEXT["list-targets"],
    "read-instance": "Read one database instance by asking its engine; changes nothing. `view`:\n"
                     "- status: reachable, and each database queryable at the depth asked - a real statement is run;\n"
                     "- requests / blocking / waits: what runs now, who blocks whom, what it waits on;\n"
                     "- top-queries: the top queries since their plans were cached;\n"
                     "- transactions: every open transaction, oldest first - its age, locks, whom it blocks and the "
                     "application user behind it;\n"
                     "- deadlocks: the last deadlocks the engine keeps (SQL Server system_health; MySQL InnoDB's latest);\n"
                     "- errorlog: the engine's error log, newest line first - log_number 0 is the current log, search "
                     "filters the lines;\n"
                     "- databases: the instance's databases and their state (online, restoring, read-only ...);\n"
                     "- schemas: one database's schemas (database_name);\n"
                     "- jobs: the jobs of its own scheduler (SQL Server Agent, Oracle's scheduler, pg_cron, MySQL "
                     "events) and whether each is enabled;\n"
                     "- check-restore: restored databases are really usable - not left RESTORING, MOUNTED or in recovery;\n"
                     "- check-metadata: the instance against an exported metadata bundle (copy-database "
                     "export-metadata) - every login there, no orphaned user or definer;\n"
                     "- patch-precheck: SQL Server only - whether a cumulative update can be applied now;\n"
                     "- patch-build: SQL Server only - whether it reached the build the update should give;\n"
                     "- compare-databases: two databases side by side, on one instance or two - their tables, each one's rows (counted with exact), and what one has that the other lacks; read only.\n"
                     "An engine without a view answers so, naming the engine. One table, a module's source or a "
                     "statement's plan: read-object. To act on the instance: manage-instance.",
    "read-object": "Read one object in a database; changes nothing. `view`:\n"
                   "- table: its columns (type, length, nullable, identity, computed, default), its indexes, row count "
                   "and reserved MB;\n"
                   "- source: the definition of a procedure, function, view or trigger by name (on Oracle also a "
                   "package or type);\n"
                   "- query-plan: one statement's estimated plan, never run - SQL Server SHOWPLAN_XML, PostgreSQL and "
                   "MySQL EXPLAIN without ANALYZE, Oracle EXPLAIN PLAN rolled back.\n"
                   "The databases and schemas themselves: read-instance.",
    "read-files": "List or read files where they lie; changes nothing. `view`:\n"
                  "- folder: every entry under a folder on a host - kind, bytes, modified time;\n"
                  "- share-folder: every file under a folder of a Windows share, with size and modified time;\n"
                  "- backup-sets: the backup files a directory holds, by database and kind (full, diff, log);\n"
                  "- prune-plan: which of those backup files a retention rule would remove - a plan, nothing deleted;\n"
                  "- content: one small file's bytes, proven by size and sha256 (a node's own secret files refused);\n"
                  "- sha256: hash files on the host that holds them, one sha256 each.\n"
                  "To copy: copy-files. To delete, pack or encrypt: manage-files.",
    "read-host": "Read one host's state; changes nothing. `view`:\n"
                 "- facts: OS, uptime, CPU, memory, disks, and the state of the services named - over the host's OS "
                 "login;\n"
                 "- ports: which management ports (SSH, WinRM, RDP ...) answer - no login used.\n"
                 "To run a command, restart it or change a service: manage-host.",
    "read-node": "Read this dbabrain node - its state, its key, its configuration and the verdicts on it, the "
                 "reference and the guide; changes nothing. `view`:\n"
                 "- status: version, host, role, CPU, memory, disk and the app commands it schedules;\n"
                 "- key: this node's dbabrain key (holder, expiry), and whether dbabrain.dev still takes it;\n"
                 "- check-objects: required fields and values against the reference this version ships;\n"
                 "- check-references: pointers from one config file into another that land nowhere;\n"
                 "- check-credentials: every target resolves a login (config alone);\n"
                 "- check-secrets: LOGS IN to the host or database each stored secret belongs to, and reports which "
                 "authenticate;\n"
                 "- check-secret-literals: a folder tree scanned for this node's secret values in plain text;\n"
                 "- check-identifiers: a folder tree scanned for this estate's real identifiers before files are "
                 "shared;\n"
                 "- config-reference: what a config object's fields mean (time_window, notify, cmd_access, "
                 "db_instance ...);\n"
                 "- guide: this build's operating guide for agents and operators - printed only.\n"
                 "To change the configuration: manage-config. To get the key: manage-node request-key.",
    "read-store": "Read dbabrain's own runtime store (job runs, metrics, the backup catalog, SLA). `view`:\n"
                  "- schema: its tables and their columns, or one table's columns with types (`table`);\n"
                  "- query: one read-only SELECT (`sql`), rows capped at `max_rows`, always rolled back.\n"
                  "A live server is read by read-instance or run-select.",

    # --- write ----------------------------------------------------------------------------------------------------
    "run-select": TOOL_TEXT["run-select"].replace("run-sql-script", "run-sql-write script"),
    "run-sql-write": "Change something with SQL on one server. `operation` is required - there is no default:\n"
               "- write: one statement that changes data or schema (INSERT, UPDATE, DELETE, DDL), kept only when "
               "`commit` (or `autocommit`) is true - otherwise rolled back;\n"
               "- script: one script run whole by the engine's own client where the server runs (sqlcmd, psql, "
               "mysql, sqlplus), stopping at the first error - it cannot be rolled back.\n" + HOST_ROUTE_TEXT,
    "manage-instance": "Act on a running database instance - each an emergency action, shown first, confirmed and "
                       "with a reason. `operation`:\n"
                       "- kill-session: ends one session by session_id (spid, pid, SID, connection id); its open "
                       "transaction rolls back, the engine's own sessions are refused;\n"
                       "- shrink-log: SQL Server only - shrinks one database's transaction log file;\n"
                       "- disable-job: its schedule stops firing; a run in progress is NOT stopped. Re-enabling is "
                       "run-sql-write write with commit: SQL Server EXEC msdb.dbo.sp_update_job @job_name = N'<job>', "
                       "@enabled = 1; Oracle BEGIN DBMS_SCHEDULER.ENABLE('<owner>.<job>'); END; pg_cron SELECT "
                       "cron.alter_job(<jobid>, active := true); MySQL ALTER DEFINER = <its definer> EVENT "
                       "<db>.<event> ENABLE;\n"
                       "- start-job: hands it to the scheduler now - started, not finished (SQL Server Agent, "
                       "Oracle's scheduler; pg_cron and MySQL events have no run-now);\n"
                       "- apply-patch: SQL Server only - stops the instance and applies a staged cumulative update, "
                       "which cannot be uninstalled; read-instance patch-precheck first, patch-build after.\n"
                       "Who holds what: read-instance transactions or blocking; the jobs: read-instance jobs. The "
                       "inventory record is manage-inventory.",
    "copy-database": "Bring into a database what comes from elsewhere. `operation`:\n"
                     "- schema: one schema reproduced from one instance on another of the same engine - tables, "
                     "indexes, constraints, modules, the data of the tables named - a plan unless plan is false;\n"
                     "- export-metadata: an instance's logins and what they are granted, written as SQL files and a "
                     "manifest;\n"
                     "- replay-metadata: an exported bundle applied to a target instance in dependency order; a login "
                     "already there is left as it is;\n"
                     "- spreadsheet: a spreadsheet or CSV loaded into a new table, created from its header.\n"
                     "To compare an instance with a bundle: read-instance check-metadata.",
    "manage-backup": "A backup and what is done with it, on the host the database runs on. `operation`:\n"
                     "- start: runs one backup (full, diff or log) and reports whether it really completed;\n"
                     "- stop: stops a running backup - its process tree first, then its database sessions;\n"
                     "- pack: a backup folder (or a list of its files) into one tar or zip, so it travels as one file.\n"
                     "To restore one: run-restore. The files there: read-files backup-sets.",
    "run-restore": "Restore a backup onto a target instance, one step at a time - a restore replaces what it lands on. "
                   "`operation`, in this order:\n"
                   "- prepare-staging: makes the restore target's folder ready and says which files still have to "
                   "travel there; copies and removes nothing;\n"
                   "- key: before full - SQL Server's backup certificate, or Oracle's TDE keystore, placed on the "
                   "target;\n"
                   "- full: the full backup (on PostgreSQL the base backup chain);\n"
                   "- diff: a differential or incremental on top of the full;\n"
                   "- log: logs, WAL or archived logs, to the latest or a point in time;\n"
                   "- metadata: SQL Server only - named .sql files (logins, roles, jobs) applied in order;\n"
                   "- finish-staging: gives each file that travelled its source's times and opens the folder to "
                   "the engine.\n"
                   "The files travel by copy-files; after a restore: read-instance check-restore.",
    "manage-host": "Act on one host over its OS login (SSH, or WinRM on Windows). `operation`:\n"
                   "- restart-host: restarts the whole machine and proves it came back with its named services "
                   "running - an emergency action;\n"
                   "- install-updates: installs the OS updates the host is waiting for (dry_run: true lists them), "
                   "says what is left and whether a reboot is needed - an emergency action;\n"
                   "- stop-service / restart-service / start-service: the named services, waiting for the state - "
                   "an emergency action;\n"
                   "- create-db-container: builds a lab database instance in Docker, here or on an Ubuntu host;\n"
                   "- move-db-to-container: moves one lab instance, data included, to another host.\n"
                   "To only read the host: read-host; to run a shell command on it: run-cmd.",
    "run-cmd": TOOL_TEXT["run-cmd"],
    "copy-files": "Copy a file from one place to another - the direction is in the value; nothing is removed. "
                  "`operation`:\n"
                  "- host-to-host: named files directly between two hosts (the backup repository copy), optionally "
                  "encrypted on the way;\n"
                  "- relay: one file between two hosts through this node, its SHA-256 checked at both ends;\n"
                  "- fetch: one named file from a host to this node;\n"
                  "- fetch-archive: one packed backup archive from a host to this node, hashed on both sides;\n"
                  "- fetch-share-file: one file from a Windows share to a local path;\n"
                  "- send: one named file from this node to a host;\n"
                  "- send-archive: one packed backup archive from this node to a host, hashed on both sides.\n"
                  "To pack first: manage-files pack or manage-backup pack.",
    "delete-files": TOOL_TEXT["delete-files"].replace("list-files", "read-files"),
    "manage-files": "Change files where they lie, nothing removed. `operation`:\n"
                    "- pack: named files, one by one, into one archive with its SHA-256;\n"
                    "- encrypt: one file with age for a key's public half, its size and sha256 matched first.\n"
                    "To see what is there first: read-files; to delete: delete-files.",
    "manage-inventory": "Change what this node knows of the estate - its instances and the logins that reach them. "
                        "`operation`:\n"
                        "- add-instance: registers a new instance and its login (db_instances.json, users.json);\n"
                        "- remove-instance: removes its record and clears what points at it - a plan unless apply;\n"
                        "- set-instance-active: switches it on or off for every app at once; nothing removed;\n"
                        "- remove-from-report: takes it off the report's inventory only - a plan unless apply;\n"
                        "- rotate-password: CHANGES the login's password ON THE SERVER, proves it, then stores it;\n"
                        "- remove-credential: removes one login from users.json - a plan unless apply;\n"
                        "- add-host-login: registers an OS login (SSH or WinRM) for a host, and its cmd_access;\n"
                        "- add-share-login: stores the login Windows uses for a host's share paths;\n"
                        "- seal-ssh-key: seals an SSH private key (or generates one), its passphrase a secret ref.\n"
                        "A password never travels through MCP: it is typed at the node (secret-set).",
    "manage-metric": "Metrics of one instance: switch, grade and run them. `operation`:\n"
                     "- switch: a metric, a collector type or all metrics on or off;\n"
                     "- set-severity: remaps how one metric's statuses are graded (warning -> ok ...);\n"
                     "- set-env: sets or removes the inputs a collector script reads;\n"
                     "- run-batch: runs one target's metric items now, one after another, and returns each raw "
                     "answer.",
    "manage-config": "Change this node's config files; connects to no server. `operation`:\n"
                     "- add-sql-command: registers a scheduled SQL task's script by name;\n"
                     "- add-sql-target: a server for a registered script, when it runs and where its output goes;\n"
                     "- set-app-command: one scheduled app command's schedule or state, field by field;\n"
                     "- remove-entry: removes one record from a list that has no tool of its own - a plan unless "
                     "apply (an instance or a login: manage-inventory remove-instance / remove-credential);\n"
                     "- upgrade: moves the files to this version's shapes - a plan unless dry_run is false;\n"
                     "- standardize-names: rewrites data/*.json to the standard field names - a plan unless dry_run "
                     "is false;\n"
                     "- lift-example: copies one config file into its *.example.json, this estate's values replaced;\n"
                     "- encrypt-secrets: encrypts the plaintext secret file into the encrypted store;\n"
                     "- export: writes the whole configuration (optionally secrets and assets) to one bundle file;\n"
                     "- import: applies such a bundle to a tool root - a plan when plan_only.\n"
                     "To check it: read-node check-objects / check-references.",
    "manage-node": "This dbabrain node itself and what it builds. `operation`:\n"
                   "- request-key: gets or renews its dbabrain key - an email sign-in on dbabrain.dev approved in a "
                   "browser;\n"
                   "- create-tool-root: creates a new tool root (config, a store, an empty inventory); nothing "
                   "overwritten without force;\n"
                   "- build-showcase: a copy of the published HTML reports with every estate identifier replaced;\n"
                   "- build-inventory-summary: the inventory's dated *-summary.md, optionally merging a health "
                   "overlay first.\n"
                   "To read the node: read-node.",
}
