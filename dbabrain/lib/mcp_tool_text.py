"""What each MCP tool says it does - its own sentence, a verb first, and which sibling to take instead (1.3.0).

Glama's TDQS review of 1.2.0 (2026-11-27, C 2.5/5): *many tool families overlap heavily - fetch/send/pull/push/relay/
copy-files, run-sql / run-sql-write / run-sqlcmd, delete-file / delete-verified-files / delete-empty-folders ... an
agent can easily pick the wrong variant.* Until 1.3.0 a tool's description was its request entry's ``one_line`` - a
sentence written to describe a REQUEST - opened by ``dbabrain common.cli `x`:``, which pushed what the tool does out
of the first words an agent reads.

2.1 made the tools one per object (``lib.mcp_tools.TOOLS``). The operator's condition for grouping, from 2026-12-02:
*a grouped tool's description gets long and the AI runs the wrong thing - e.g. deletes a folder that still has
files*. So a tool of several operations says each one's effect in one line, the destructive ones first, each with its
own guard (``empty-folders: ... only if empty``) - never one sentence for all of them.

The reference's ``one_line`` stays what it is for: describing a request (``read-config-reference``, ``--help``).
"""

from __future__ import annotations

#: ``run-sql-write`` - the write half of run-sql, its own tool.
#: What run-sql and run-sql-write answer for a server the inventory reaches on its host.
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
                 "- sha256: hash files on the host that holds them (or on this node), one sha256 each (below the admin level "
                 "no secret file).\n"
                 "To list a folder: list-files.",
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
                  "Below the admin level only the open tables are read - schema lists them - and the MCP calls' rows "
                  "of job_runs are the admin's.\n"
                  "A live server is read by the tools that read a server, where you have them.",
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
                    "credentials, people) before files are shared.\n"
                    "Below the admin level credentials and secrets answer for the servers you reach, and secret-literals is the "
                    "admin's.",
    "check-instance": "Check one instance against what it should be, read-only; a verdict and what differs. `check`:\n"
                      "- restore: a restore entry's plan, read only - the backup chain it would restore, where it "
                      "lands, the room on the target, the steps (restore_id; its host and names are the entry's, and below the "
                      "admin level both its servers must be granted to you);\n"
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
    "run-restore": "Restore one configured entry, as the schedule runs it - a restore replaces what it lands on. "
                   "`operation`:\n"
                   "- entry: restore_id and dry_run (and point_in_time): the key, the backup chain, the metadata "
                   "and the check, each from the entry in restore_config.json; true answers the plan, false starts "
                   "the restore on the node and answers how to follow it in read-store.\n"
                   "Its plan alone: check-instance check restore; a staging folder by hand: manage-staging.",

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
                         "a new connection, then stores it - an emergency action, confirmed and with a reason: every "
                         "login its match names is changed at once, so show the person what dry_run: true lists first;\n"
                         "- remove: removes one login from users.json by its credential_name - a plan unless apply;\n"
                         "- add-host-login: registers an OS login (SSH or WinRM) for a host, and the cmd_access that "
                         "uses it, so run-cmd and read-host can reach that host;\n"
                         "- add-share-login: stores the login Windows uses for a host's share paths (cmdkey);\n"
                         "- seal-ssh-key: seals an SSH private key (or generates and seals one), its passphrase kept "
                         "as a secret ref.\n"
                         "A password itself never travels through MCP: it is typed at the node (`dbabrain secret-set`).",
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
                     "port).",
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
                  "(SQL Server Agent, Oracle's scheduler; pg_cron and MySQL events cannot be started now).\n"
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
                              "To compare an instance with a bundle: check-instance check metadata. A restore applies "
                              "its entry's metadata itself: run-restore entry.",
    "copy-files": "Copy files from one host to another, nothing removed. `operation`:\n"
                  "- direct: named files host to host directly - the backup repository copy, optionally encrypted on "
                  "the way;\n"
                  "- relay: one file through this node, its SHA-256 checked at both ends.\n"
                  "From this node: send-file.",
    "send-file": "Copy one file from this node to a host. `operation`:\n"
                 "- file: one named file;\n"
                 "- archive: one packed backup archive, hashed on both sides - a mismatch is refused.\n"
                 "Host to host: copy-files.",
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
    "encrypt-file": "Encrypt one file with age where it lies on the repository host, for a key's public half; its "
                    "size and sha256 must match the request first.",
    "request-key": "Get or renew this node's dbabrain key: an email sign-in on dbabrain.dev, at the https address "
                   "the request states (server - no default), approved in a browser; the new key is kept in the "
                   "encrypted store, replacing any old one. To read it: read-node view key.",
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

