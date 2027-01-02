"""``upgrade-config`` — carry an existing ``data/`` forward after dbabrain is upgraded.

A new version can rename a field or move one; every reader then takes both the old and the new
shape, and every writer writes the new one. That leaves an estate's own files - written by hand, by
the bot, by an older version's registrars - in the old shape, readable but reported ``deprecated``
by ``check-objects`` and invisible to anything that only knows the new name. This command is the
one step an operator runs after ``pip install --upgrade dbabrain`` to close that gap, instead of
learning which migrations each release carried.

**Every step is idempotent.** A file already in the new shape plans nothing, so the command can be
run after every upgrade without knowing which version the files came from.

**A plan first.** ``dry_run`` defaults to true. A write keeps a copy of every file it changes under
``runtime/config_upgrade/<UTC stamp>/`` beside ``data/`` - ``runtime/`` is generated and never
shipped - so an upgrade that went wrong is one copy back.

**A value is never chosen.** Where a record carries two spellings that disagree, the step reports a
conflict and leaves that file whole. Where a moved value is itself wrong - a restore's ``target.id``
that names no instance - it is moved as it is and ``check-references`` names it afterwards: fixing a
label is a decision about the estate, not about a file format.
"""

from __future__ import annotations

import contextlib
import functools
import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.common import field_migration
from dbabrain.lib import coerce, config_references, earlier_defaults, field_names, package_rename, sealed_tree, shared_objects
from dbabrain.lib import integrity as restore_integrity
from dbabrain.lib import offload as offload_rules
from dbabrain.lib import backup_scope
from dbabrain.lib.restore import kind as restore_kind
from dbabrain.lib.restore import landing as restore_landing
from dbabrain.lib.restore import stated as restore_stated
from dbabrain.lib import cleanup_retention
from dbabrain.lib import ai_assist as ai_assist_rules
from dbabrain.lib import mcp_tools as mcp_tools_rules
from dbabrain.lib import sla_scope, sla_tiers
from dbabrain.lib import metric_inputs_upgrade, store_reads_upgrade
from dbabrain.lib import report_policy, sql_target_logins
from dbabrain.lib import backup_evidence_upgrade
from dbabrain.lib import scheduler_lease as scheduler_lease_rule
from dbabrain.lib.file_lock import FileLock
from dbabrain.lib.json_io import atomic_write_text, indent_of
from dbabrain.lib.moved_commands import MOVED_COMMANDS
from dbabrain.lib.paths import PACKAGED_CATALOGUE
from dbabrain.lib.time_window import window_of

USAGE = """\
Usage: python -m dbabrain.common.cli upgrade-config '<json>'|@file|-

Run after upgrading dbabrain: move this node's data/*.json from the shapes an older version wrote
to the ones this version writes. Every reader already takes both; this moves the files.

  {}                                  // PLAN ONLY - nothing is written
  {"dry_run": false}                  // write it; each changed file is copied first to
                                      //   runtime/config_upgrade/<UTC stamp>/
  {"data_dir": "D:/other/data"}       // another root
  {"steps": ["field-names"]}          // only some steps

A value this node states is kept. Where an earlier version shipped another one than this version does, and
the node still states it, the answer says both under `offers`: nobody can tell a value that was chosen from
one that was left. To take the shipped one, name the step: {"steps": ["reports-async"], "dry_run": false}.

A file of data/ that is no readable JSON stops the run before anything is written, by its name.

Steps, in order (each one idempotent - a file already moved plans nothing):
  reference-files     data/shared_config_objects.json and data/config_references.json replaced by
                      this version's copies. They are reference, identical on every node - an
                      older copy does not know the new names and reports every moved field
  package-rename      0.29.0 renamed the package: every module path, path into the package, the
                      tools/ alias and the name of an environment variable this version reads are
                      pointed at the new name. A value that only looks like one - the store's
                      schema and tables, a host folder, an id, a secret ref - is left as it is
                      (the rules: dbabrain/lib/package_rename.py)
  field-names         enabled->active, env->environment, ord/app_ord/menu_order->sort_order,
                      database/db_name->database_name, sql_name->display_name, a restore's
                      databases->database_mappings, ... (the table: dbabrain/lib/field_names.py);
                      config_catalog.json's label_field / key_fields follow the same renames
  restore-machine-ids a restore's source.id (or source.server_id) / target.id -> server_id /
                      target_server_id on the entry, and its blocks' other old spellings (password_env...)
                      in the sources[] form too
  earlier-defaults    0.29.0 renamed a default: the name of the certificate a SQL Server backup is
                      encrypted with. A backup job or a restore that named none has been running
                      on the earlier name, so that name is written into the record - env
                      BACKUP_CERT_NAME, or source.backup_certificate.name - and the record does
                      what it did. A record that states a name keeps it. The same for the file
                      that marks a restore's staging folder: an entry with a target_backup_dir
                      and no staging_marker is told the name its folder already carries. And the
                      two folders lab databases live in, which were constants in the code and
                      are a node's to state since 0.29.0: written into sre_config.json
                      (sre.docker_db) where it states none. And (2.10.0) as whom each host is
                      read: cmd_access.run_as "login", the account that signs in
                      (the rules: dbabrain/lib/earlier_defaults.py)
  telegram-active    a Telegram group's or user's status "active" -> active true (anything else ->
                      false), the switch every other record carries
  inventory-into-reports  APP-REPORTS-INVENTORY-WORKFLOW becomes the report rp_inventory_health in
                      reports_config.json, with this node's own active and time_window; its timeout
                      is added to APP-REPORTS-CREATE's, whose pass now builds it; the app command
                      and the console's reference to it are removed
  moved-commands      a command line naming a command that moved to another CLI is pointed at it:
                      "dbabrain.db.cli", "self-status" -> "dbabrain.common.cli", "self-status", and
                      "ops-status" the other way, as it reads the store, which only db.cli opens
  console-apps        an app this version's console lists and webhost_config.json does not is
                      added to it. Only added: an entry the file already holds is left as it is
  unread-report-keys  an instance's report_policy loses enabled, severity_overrides,
                      disabled_event_codes and disabled_report_events - read by nothing, ever.
                      Only an empty default is removed; one holding a value is a conflict, named
                      for the operator, since whatever it was meant to do never happened
  retired-alerts      2026-12-21: an instance's alerts field is retired -
                      report_policy.disabled_metric_codes is the one switch for a machine's alerts
                      (["*"]: every metric). An alerts that says what the record's reports says
                      changes nothing and is removed; one that says otherwise (alerts off on a
                      machine still reported) is a conflict, named, and the file is not written:
                      ["*"] also leaves the machine out of the hourly messages, so that choice is
                      the operator's (dbabrain/lib/report_policy.py)
  stated-integrity    a restore entry with no integrity block is given one: copy_max_retry 3,
                      30 s between copies, the source hashed before the copy, sha256 (0.34.0 -
                      mandatory on every entry), and "action": "restore" into an entry that
                      states none (copy_only is the other); every backup entry its offload_*
                      fields (offload off, as it ran) and every restore entry "restore_from":
                      "server"; and every backup job its databases as a list - env
                      MSSQL_DATABASES moved into databases, all_databases true where none was
                      named; and every script-driven SQL Server restore entry the databases it
                      restores - env MSSQL_DATABASES moved into database_mappings, each name
                      mapped to itself, restore_all_databases true where none was named
                      (0.39.0); and every restore entry, backup entry and backup job each field
                      that decided its run from a default, at the value it had been running on
                      (0.39.0) - a restore's allow_production_target false, checkdb true,
                      copy_selection chain, space_check on at factor 2, active true, notify both
                      rules on, checkdb_timeout_seconds 3600, checkdb_jobs 1, tier null, env {},
                      copy_mode auto, a share-driven target's sql_instance localhost and its
                      timeouts; a backup entry's active, env_secrets {}, scrub_files_per_run 20;
                      a job's active, env {} and notify (its entry's rules); every one's
                      time_window repeat_interval 300, retry_interval its repeat interval (else
                      60) and timeout 0 - no limit, never reaped; since 2.10 a Linux backup entry's
                      backup_files_readable_by everyone and an Oracle RMAN one's
                      oracle_rman_configure (its jobs' env.RMAN_CONFIGURE, else apply): choose the
                      least that serves afterwards. What is stated is left as it is
                      (dbabrain/lib/integrity.py, dbabrain/lib/offload.py,
                      dbabrain/lib/backup_scope.py, dbabrain/lib/restore/landing.py,
                      dbabrain/lib/restore/stated.py)
  stated-ai-assist    0.34.0: a node with no ai_assist.json is given the shipped one (off, no key,
                      nobody switched on); a node's own file gets every field it does not state at
                      its shipped value - a user row's missing "active" is false, so nobody is
                      switched on by an upgrade - and its old chat_ids list becomes the level
                      (telegram_chat, "ai_assist") on each listed group that has no level yet; a
                      group with another level is a conflict, named. What is stated is left as it
                      is (dbabrain/lib/ai_assist.py). 0.38.0: the assistant's name is one of
                      those fields (assistant_name, at the shipped name). 2.6.0: the fields of
                      the assistant's own tools, dropped (store_query_*, files_enabled, file_roots,
                      run_sql_*, bot_commands_enabled, backup_runbook_enabled ...), are taken out -
                      its tools are the MCP server's that only read. 2.7.0: each person's tools run
                      as an MCP user of the node - mcp_user_id on each users[] entry and web_users[]
                      (the console's accounts) are written as null and [], never guessed, the people
                      named as nobody listed; store_admin_level, which their user's level replaces,
                      is taken out
  one-place           2.1: each backup field in one place - an entry's field (backup_dir,
                      cleanup_retention, env_secrets, server_metadata, ...) never on its job, a
                      job's (notify, env, time_window, script, databases) never on its entry. A
                      job's copy equal to its entry's is removed; one the entry lacks and every job
                      agrees on is moved up; an entry's notify is written into each job that states
                      none. Two values for one field are a conflict, named; the file is not written
  retention-per-type  0.35.0: each backup entry states cleanup_retention once, for the folder its
                      jobs write - the jobs' values moved onto the entry. Jobs that agree become
                      the integer (nothing changes); jobs that differ become the per-type object,
                      each job's value on the types it writes, and the change says so: until then
                      the shortest job's window cut every type. An entry it cannot fold is a
                      conflict, named (dbabrain/lib/cleanup_retention.py)
  stated-mcp-tools    0.38.0: a node with no mcp_tools.json is given the shipped one (every tool on,
                      each call logged); a node's own file gets every field it does not state at
                      its shipped value. What is stated is left as it is (dbabrain/lib/mcp_tools.py).
                      2.3: so do the relay's security_level, tunnel_key_seconds, invite_seconds,
                      local_user_id, certificate_warn_days (the days before the node's
                      registration certificate ends that its admin is warned) and
                      pass_clock_slack_seconds (the slack for this machine's clock when a
                      relayed frame's pass is read), at the shipped file's values
                      (dbabrain/lib/mcp_users.py). 2.90.07: so do redirect_hosts (where a
                      tunnel key's sign-in may have sent its code) and redirect_host_required.
                      2.7.0: so do unsigned_tools (the changing tools that need no signature at
                      security_level signed) and signed_call_seconds (how far off a signed call's
                      deadline may be). 2.7.0: so does notice_level (whose Telegram chat
                      hears every change of the MCP users; critical, as it was). 2.9: so does
                      store_admin_only, true: that the node's own servers are the admin's for
                      what does not only read, which 2.8 held in the code; and notice_tools, []:
                      the tools whose calls the chat of notice_level is told of. An earlier version
                      refuses both fields: the code first
  report-texts        0.39.0: the texts a report page shows are data - they were tables in the
                      code. metric_definitions.json: a metric that states no What to do sentence
                      (report_policy.action, action_by_platform, action_by_db_type) or no label
                      (report_policy.label) is given the shipped catalogue's; so is (2.7.0) one
                      that names no summary_items - its rows that only sum up the others, which the
                      pages do not count beside them. reports_config.json:
                      each health area and each fleet card page_texts does not state is given
                      the shipped text, and (2.5) the table of which metric belongs to which
                      health area (health_areas) where the file states none; so are (2.9) the lists
                      the server page shows whole (server_tables). What a node states is
                      left exactly as it is (dbabrain/lib/report_texts.py, health_areas.py)
  menu-descriptions   0.39.0: the bot's menu is read from telegram_support_commands.json - each
                      command's own line, menu_description - and no longer from the md document.
                      A command that states none is given the shipped catalogue's line for the
                      same command; a command the catalogue does not know is left for its owner
                      (dbabrain/lib/bot_menu.py)
  sla-database-scope  2.1.0: an SLA policy that counts items (current_state, finding_inventory) states
                      which databases it counts - "user" leaves the engine's system databases out
                      of the count, "all" counts every item. A policy that states none is given
                      "all", how it counted until then; choosing "user" is the operator's
                      (dbabrain/lib/sla_scope.py)
  sla-tiers           2.1.0: an SLA policy counted in minutes, or of restore drills, states
                      objective_from_tier (grade each unit against its tier) and - minutes only -
                      unreachable_is_down (a minute every connection was refused in, the collector
                      working, is down). A policy that states none is given false, how it was judged
                      until then; a file with no tiers is given the shipped ones, and one with no
                      tier_assignments an empty list - which tier an instance is in is the
                      operator's (dbabrain/lib/sla_tiers.py)
  store-reads         2.1.0: a metric's change_alert is read by nothing - the comparison of two
                      reads is a store metric of its own, <CODE>_CHANGE. Each change_alert is
                      removed and its levels written into that metric's collector_env
                      (CHANGE_ADDED_STATUS / CHANGE_REMOVED_STATUS / CHANGE_CHANGED_STATUS, NONE for
                      a kind not stated); a source that stated none gets its change metric switched off, as
                      no change was reported. A change metric the node has is left as it is, and
                      collection.store_reads_max_reads is stated at the shipped cap once a metric
                      reads the store. 2.2.0: every store_reads states its source - metric_results on
                      a declaration made before it - and POSTGRES_BACKUP_LAST_RESULT takes the shipped
                      grader that reads the backup catalog (dbabrain/lib/store_reads_upgrade.py)
  metric-inputs       2.1.0: the engine grades no row (R58). metric_definitions.json: a metric's
                      report_policy.clock is read by nothing - its levels go into the metric's
                      collector_env (CLOCK_WARNING_SECONDS / CLOCK_CRITICAL_SECONDS), its
                      reference_timeout_seconds into the shipped grader, the shipped store_reads
                      (an 8i reading's zone) beside them; POSTGRES_REPLICATION's variants state
                      expected_replica_count as shipped. db_instances.json: a target's
                      metrics.expected_replica_count moves to metrics.metric_overrides.
                      POSTGRES_REPLICATION.sql_settings, where the SQL reads it. A node's own
                      numbers move as they are (dbabrain/lib/metric_inputs_upgrade.py)
  reports-async       2.2: app_commands.json: APP-REPORTS-CREATE from sync / max_parallel 1 to
                      async / 3 - a pass claims each report, so a page build no longer holds the
                      alerts. Written when this step is named, offered otherwise. A node that
                      chose another mode keeps it
  metrics-beside      2.10: app_commands.json: APP-METRICS states beside_another_node true, so the node
                      that takes the lease collects at once and not after the other one's last pass.
                      Written when this step is named, offered otherwise: name it once both nodes run
                      2.10 or later. On one node it changes nothing
  smb-entries         2.2: restore_config.json: an SMB entry (source.backup_share) is not run -
                      it chose its files by the names and times on the share; a restore reads
                      its chain by LSN from the catalog. Each is named as a conflict with how to
                      restate it as a script entry; nothing is written (its source folder on
                      the host is not in the entry, and is not guessed)
  job-runs-archive    2.3: store_config.json: job_runs_archive_after_seconds stated as 1296000 (15
                      days) - the move age of job_runs into job_runs_history, a constant in the
                      daemon until 2.3; without it nothing moves. A node's own value is kept
  batch-workers       2.7: metric_definitions.json: a collect pass keeps a few metric-batch
                      processes and hands them its batches, instead of a process a batch. The
                      collection block states batch_workers (the most it keeps - written as the
                      node's own max_parallel_servers, 1 where it states none: a pass is as wide
                      as it was), batch_worker_max_batches (a process is ended after that many),
                      batch_worker_leave_seconds (how long one asked to leave is waited for)
                      and, since 2.8, collect_process_seconds (how long one collect process goes
                      on from pass to pass) - these three as the shipped catalog states them.
                      Without them no batch runs. A node's own values are kept
  table-file-limit    2.8: telegram_support_commands.json: a bot command that loads a file into a table
                      (action_type create_table_from_xlsx) states max_unpacked_mb in its action_config,
                      the megabytes the file may come to when it is read - a workbook of 100 KB can
                      unpack to gigabytes. One that states none is given the shipped command's and is
                      refused until then; a node's own value is kept. An earlier version does not
                      read the field (dbabrain/lib/earlier_defaults.py)
  metric-history-limit  2.11: telegram_support_commands.json: the bot command that runs metric-history-report
                      states maximum on its hours, the most a chat may ask for, and runs in the
                      background. What it leaves out is given the shipped command's; what it states
                      is kept (dbabrain/lib/earlier_defaults.py)
  store-admin-only    2.9: telegram_support_commands.json: a bot command that runs SQL of the sender's own
                      (action_type sql_to_xlsx, create_table_from_xlsx) states store_admin_only in its
                      action_config: true, it is an admin's alone on the server of dbabrain's store and
                      on the node's host; false, its command_type alone decides. One that states neither
                      is given true, as 2.8 held it, and is refused there until then. An earlier
                      version does not read the field (dbabrain/lib/earlier_defaults.py)
  console-levels      2.9: webhost_config.json: the web block states each of the console's five levels
                      (min_level_view, min_level_read_config, min_level_edit, min_level_run,
                      min_level_admin). One it leaves out is written as the console ran on it -
                      reading the configuration took the level that edits it - and the console does
                      not start until then. A level the file states is kept: this raises none
                      (dbabrain/lib/earlier_defaults.py)
  pending-level-limit 2.9: telegram_config.json: pending_level_seconds, how long a level given to a Telegram
                      username waits for its owner to write. One waited without an end until 2.9, so
                      a file that states none is given the shipped number, and no level is given to a
                      username until then. A node's own value is kept. An earlier version refuses the
                      field: the code first (dbabrain/lib/earlier_defaults.py)
  backup-level        2.5: restore_config.json: every backup job states its level (full,
                      diff or log) - the kind of backup whose list of steps its run follows. Read
                      from its env.BACKUP_LEVEL in its engine's word, else from the files its
                      script writes (WAL, archivelog: log). A job neither tells, or whose level
                      and BACKUP_LEVEL disagree, is a conflict and its file is not written - a
                      level is never read off the job's name (dbabrain/lib/backup_level.py)
  stated-sql-target-login
                      2.7.0 (2026-12-21): sql_targets.json: every SQL target states its
                      credential_name - no instance's default_credential_name stands in for it any
                      more. A target that named none is given the one it ran with until now, its
                      instance's default_credential_name; one whose instance names none, or whose
                      server runs several instances it does not choose between, is a conflict,
                      named, and the file is not written (dbabrain/lib/sql_target_logins.py)
  backup-evidence     2.7: backup_policy.json states what a verdict may rest on -
                      evidence_late_after_intervals, evidence_late_status, catalog_unread_status,
                      copy_failed_status, system_databases, system_databases_at_most - each
                      required and without a default. metric_definitions.json: BACKUP_LAST_RESULT and
                      STORAGE_FILE_PLACEMENT read the backup catalog and PERFORMANCE_IO_LATENCY_INTERVAL
                      its own earlier samples, each through its grader, and BACKUP_LAST_RESULT is
                      collected every 30 minutes where it had the shipped two hours. 2.7.0: an
                      Oracle of before 10g is read, an export counts where it is the only backup, and
                      POSTGRES_BACKUP_LAST_RESULT asks the catalog for the log backups and the copies,
                      every 30 minutes where it had the shipped hour. 2.7.0:
                      restore_drill_policy.json states never_drilled_status. 2.7.0:
                      reports_config.json's backup_exempt_databases is taken out - the policy
                      alone says which databases a backup is asked of. A node's own
                      values are kept (dbabrain/lib/backup_evidence_upgrade.py). The disk latency
                      limits leave reports_config.json's page_rules with the report-texts step
  scheduler-lease     2.7: which node schedules is a lease in the store, so two nodes can
                      share it. store_config.json: the scheduler_lease block (lease_seconds 60,
                      renew_seconds 10, handover_wait_seconds 1800, service_leave_seconds 120) - a daemon whose node states
                      none starts nothing; a node with app commands and no store_config.json is
                      given one holding the block alone. app_commands.json: every command states
                      on_standby (every node runs it - the console) and beside_another_node (the
                      lease holder may start it while another node's run of it is open - SQL tasks
                      and backup / restore, which claim each unit in the store). A node's own
                      values are kept; a command the node made is given false / false
                      (dbabrain/lib/scheduler_lease.py)
  service-leave       2.9: store_config.json: the scheduler_lease block states service_leave_seconds,
                      how long a service of a node that lost the lease - the link to dbabrain.dev -
                      may go on answering what it holds. A block that leaves it out is given 5, what
                      a daemon gave every process it stopped; the shipped file states 120, so that no
                      call is cut. A daemon does not start without it. A node's own value is kept. An
                      earlier version refuses the field: the code first (dbabrain/lib/earlier_defaults.py)
  held-runs           2.10: store_config.json: the scheduler_lease block states held_runs_again_seconds
                      (900), how often the jobs held by a node that stopped reporting are named on
                      Telegram again. Left out they are named once. An earlier version refuses the
                      field: the code first (dbabrain/lib/scheduler_lease.py)
  refused-logins      2.10: metric_definitions.json: the collection block states
                      refused_login_sign_ins (3): after so many sign-ins a server refused, the metrics
                      leave that login alone until another password or name is stored for it. Left out
                      it is offered at every pass, as until 2.10
  stored-result       2.9: sql_targets.json states stored_result.max_bytes, the largest result a run
                      of a SQL task keeps in its row of the store; a larger one is left out, and the
                      row says its bytes, its rows and its file. A result had no limit until 2.9, so
                      there is no number a node ran on: a file that states none is given the shipped
                      one. No SQL task runs without it. A node's own value is kept. An earlier
                      version reads the file and does not use the block: either may go first
  metric-results-archive
                      2.9: store_config.json: metric_results_archive_after_seconds stated as 2592000
                      (30 days) - the move age of metric_results into metric_results_archive, a default
                      of `metrics collect --archive-days` until 2.9; without it nothing moves. A node's
                      own value is kept. An earlier version refuses the field: the code first
  notify-warning      2.3 (2026-12-18): restore_config.json, sql_targets.json: every notify object
                      states alert_on_warning, the rule a warning goes by - written as a copy of
                      that object's own alert_on_error, which its warnings went by until now. One
                      with no alert_on_error to copy is a conflict and its file is not written
                      (dbabrain/lib/earlier_defaults.py)
  instance-facts      2.2: a restore entry's env.ORACLE_HOME, ORACLE_SID, PGDATA,
                      PG_BIN_DIR and PGPORT restated its target machine's own facts; they are the
                      target's db_instances.json record's (oracle_home, instance_name / sid,
                      pg_data_dir, pg_bin_dir, port). Each is written onto the target when it
                      states none and taken off the entry; one the target states differently is a
                      conflict and that entry moves nothing (dbabrain/lib/instance_fields.py)

A record whose two spellings DISAGREE is a conflict: its file is not written, and the answer names
the record. After a write, check-objects and check-references are run and their counts reported -
a moved value that names nothing (an old target.id label) is theirs to name, not this command's
to guess at.

data: {"dry_run", "steps": [{"step", "files": [{"file", "changes", "conflicts", "offers", "written"}],
       "records_changed", "conflicts"}], "backup_dir", "check_objects", "check_references"}
Exit code 1 when a conflict left a file unwritten.
"""

STEPS = ("reference-files", "package-rename", "field-names", "restore-machine-ids", "earlier-defaults",
         "telegram-active", "inventory-into-reports", "moved-commands", "console-apps",
         "unread-report-keys", "retired-alerts", "one-place", "backup-level", "stated-integrity", "stated-ai-assist",
         "retention-per-type", "stated-mcp-tools", "report-texts", "menu-descriptions", "sla-database-scope", "sla-tiers",
         "store-reads", "metric-inputs", "reports-async", "metrics-beside", "smb-entries", "instance-facts",
         "job-runs-archive", "notify-warning", "stated-sql-target-login", "scheduler-lease",
         "batch-workers", "backup-evidence", "table-file-limit", "console-levels",
         "store-admin-only", "pending-level-limit", "service-leave", "held-runs", "refused-logins", "stored-result",
         "metric-results-archive", "metric-history-limit")


#: The app command that was a report (0.22.0), and the report it becomes.
INVENTORY_APP = "APP-REPORTS-INVENTORY-WORKFLOW"
INVENTORY_REPORT = "rp_inventory_health"
REPORTS_APP = earlier_defaults.REPORTS_APP


def _inventory_into_reports(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """The inventory is a report, not an app: move the app command into reports_config.json.

    Idempotent - a node with no such app command plans nothing. A reports_config that already
    carries the report keeps its own entry; the app command still goes, because two schedulers
    for one build is the double run this step exists to prevent.
    """
    commands_path, reports_path = root / "app_commands.json", root / "reports_config.json"
    if not commands_path.is_file() or not reports_path.is_file():
        return {"files": []}
    commands = json.loads(commands_path.read_bytes().decode("utf-8-sig"))
    rows = commands.get("app_commands") or []
    app = next((r for r in rows if isinstance(r, dict) and r.get("app_code") == INVENTORY_APP), None)
    if app is None:
        return {"files": []}
    reports = json.loads(reports_path.read_bytes().decode("utf-8-sig"))
    entries = reports.setdefault("reports", [])
    days = re.search(r"--days\s+(\d+)", str(app.get("command_text") or ""))
    window = dict(app.get("time_window") or {})
    files: list[dict[str, Any]] = []
    if not any(isinstance(e, dict) and e.get("report_code") == INVENTORY_REPORT for e in entries):
        entries.append({
            "report_code": INVENTORY_REPORT,
            "display_name": "Inventory health + summary",
            "metric_max_age_seconds": int(days.group(1) if days else 2) * 86400,
            "active": coerce.as_bool(app.get("active"), default=True),
            "time_window": window,
            "note": "Moved from the app command " + INVENTORY_APP + " by upgrade-config (0.22.0): the "
                    "inventory is a report, built by the reports app's own pass.",
        })
        files.append({"file": reports_path.name, "records_changed": 1, "conflicts": [],
                      "changes": [{"field": "reports[]", "to": INVENTORY_REPORT, "action": "added"}]})
    reports_app = next((r for r in rows if isinstance(r, dict) and r.get("app_code") == REPORTS_APP), None)
    changes = [{"field": INVENTORY_APP, "to": "reports_config.json:" + INVENTORY_REPORT, "action": "removed"}]
    # Both timeouts as the scheduler reads them (rules R20): a legacy spelling of either still adds.
    moved = window_of(app, context=INVENTORY_APP)
    if reports_app is not None and moved is not None and moved.timeout:
        # The reports pass now builds the inventory too, and a timeout is the budget for the WHOLE
        # pass: kept as it was, the first inventory build would be killed at the old limit.
        own = dict(reports_app.get("time_window") or {})
        current = window_of(reports_app, context=REPORTS_APP)
        before = (current.timeout if current is not None else None) or 0
        own["timeout"] = before + moved.timeout
        reports_app["time_window"] = own
        changes.append({"field": REPORTS_APP + ".time_window.timeout", "to": own["timeout"],
                        "action": f"raised from {before}"})
    commands["app_commands"] = [r for r in rows if r is not app]
    files.append({"file": commands_path.name, "records_changed": 1, "conflicts": [], "changes": changes})
    web_path = root / "webhost_config.json"
    web = json.loads(web_path.read_bytes().decode("utf-8-sig")) if web_path.is_file() else None
    web_changed = False
    for block in (web or {}).get("apps") or []:
        ids = block.get("app_command_ids") if isinstance(block, dict) else None
        if isinstance(ids, list) and INVENTORY_APP in ids:
            block["app_command_ids"] = [i for i in ids if i != INVENTORY_APP]
            web_changed = True
    if web_changed:
        files.append({"file": web_path.name, "records_changed": 1, "conflicts": [],
                      "changes": [{"field": "apps[].app_command_ids", "to": "-", "action": "removed " + INVENTORY_APP}]})
    if not dry_run:
        # The app command last: it is what a run looks for, so one stopped before it is taken up again whole.
        written = [(reports_path, reports)] if files[0]["file"] == reports_path.name else []
        written += ([(web_path, web)] if web_changed else []) + [(commands_path, commands)]
        for path, document in written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=indent_of(path)) + "\n")
    for item in files:
        item["written"] = not dry_run
    return {"files": files}

#: The files whose records switched on with a STRING status, and the list each keeps them in.
_STATUS_FILES = (("telegram_groups.json", "telegram_groups"), ("telegram_users.json", "telegram_users"))


def _telegram_active(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """``status: "active"`` -> ``active: true``, in place; a record carrying both is left alone
    when they disagree, because which one the operator meant is not a format question."""
    from dbabrain.lib.target_flags import is_record_active

    files: list[dict[str, Any]] = []
    for base, list_key in _STATUS_FILES:
        for name in (base, base.replace(".json", ".example.json")):
            path = root / name
            if not path.is_file():
                continue
            document = json.loads(path.read_bytes().decode("utf-8-sig"))
            records = document.get(list_key) if isinstance(document, dict) else None
            if not isinstance(records, list):
                continue
            changes: list[dict[str, Any]] = []
            conflicts: list[dict[str, Any]] = []
            for index, record in enumerate(records):
                if not isinstance(record, dict) or "status" not in record:
                    continue
                where = f"{list_key}[{index}]"
                as_bool = str(record["status"]).strip().lower() == "active"
                if "active" in record and is_record_active({"active": record["active"]}) != as_bool:
                    conflicts.append({"where": where, "standard": "active",
                                      "values": {"status": record["status"],
                                                 "active": record["active"]}})
                    continue
                records[index] = {("active" if key == "status" else key):
                                  (as_bool if key == "status" else value)
                                  for key, value in record.items() if not (
                                      key == "active" and "status" in record)}
                changes.append({"where": where, "field": "status", "to": "active",
                                "value": as_bool})
            written = bool(changes) and not conflicts and not dry_run
            if written:
                before_write(path)
                # The file's own text first, so a hand-formatted example keeps its layout; trusted
                # only when it parses to exactly the migrated document.
                raw = path.read_bytes().decode("utf-8-sig")
                text = re.sub(r'"status"(\s*):(\s*)"active"', r'"active"\1:\2true', raw)
                if json.loads(text) != document:
                    text = json.dumps(document, ensure_ascii=False,
                                      indent=indent_of(path, default=2)) + "\n"
                atomic_write_text(path, text)
            files.append({"file": name, "records_changed": len(changes), "changes": changes,
                          "conflicts": conflicts, "written": written})
    return {"files": files}

def _moved_commands(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Point every command line that names a moved command at the CLI that has it now.

    Only the argv form - ``["{python}", "-m", "dbabrain.common.cli", "self-status", ...]`` - which is
    how a bot command and an app command state what they run. The rewrite is on the file's own
    text, so its layout survives, and it is trusted only when the result parses to exactly the
    document the same rewrite gives structurally.
    """
    files: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        if path.name in REFERENCE_FILES:
            continue
        raw = path.read_bytes().decode("utf-8-sig")
        if not any(f'"{module}"' in raw for module, _command in MOVED_COMMANDS):
            continue
        try:
            document = json.loads(raw)
        except ValueError:
            continue
        changes: list[dict[str, Any]] = []

        def walk(value: Any, where: str) -> None:
            if isinstance(value, dict):
                for key, item in value.items():
                    walk(item, f"{where}.{key}" if where else str(key))
            elif isinstance(value, list):
                for index in range(len(value) - 1):
                    new_module = (MOVED_COMMANDS.get((value[index], value[index + 1]))
                                  if isinstance(value[index], str) and isinstance(value[index + 1], str)
                                  else None)
                    if new_module:
                        changes.append({"where": f"{where}[{index}]", "command": value[index + 1],
                                        "from": value[index], "to": new_module})
                        value[index] = new_module
                for index, item in enumerate(value):
                    walk(item, f"{where}[{index}]")

        walk(document, "")
        written = bool(changes) and not dry_run
        if written:
            before_write(path)
            text = raw
            for (module, command), new_module in MOVED_COMMANDS.items():
                text = re.sub(rf'"{re.escape(module)}"(\s*,\s*)"{re.escape(command)}"',
                              lambda match, new=new_module, cmd=command: f'"{new}"{match.group(1)}"{cmd}"',
                              text)
            if json.loads(text) != document:
                text = json.dumps(document, ensure_ascii=False, indent=indent_of(path, default=2)) + "\n"
            atomic_write_text(path, text)
        if changes:
            files.append({"file": path.name, "records_changed": len(changes), "changes": changes,
                          "conflicts": [], "written": written})
    return {"files": files}


@functools.lru_cache(maxsize=1)
def _env_names() -> frozenset[str]:
    """The environment variables this version reads - read off its own source, every file of it.

    A list kept by hand would be one more place to forget a variable; the package is the authority
    on what it reads, and it is installed beside this module.
    """
    names: set[str] = set()
    package = Path(package_rename.__file__).resolve().parents[1]
    for path in package.rglob("*"):
        if path.suffix in (".py", ".sh", ".ps1", ".sql", ".json") and path.is_file():
            names |= package_rename.env_names_in(path.read_text(encoding="utf-8", errors="replace"))
    return frozenset(names)


def _package_rename(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Point what a node's ``data/`` says about the code at the package's 0.29.0 name.

    Every string in every file is offered to :func:`package_rename.renamed`; a file changes only
    where the rules say. The rewrite is on the file's own text, so its layout survives, and it is
    trusted only when the result parses to exactly the document the same rewrite gives value by
    value - otherwise the document is written out whole.
    """
    env_names = _env_names()
    files: list[dict[str, Any]] = []
    for path in sorted(root.glob("*.json")):
        if path.name in REFERENCE_FILES:
            continue
        raw = path.read_bytes().decode("utf-8-sig")
        if package_rename.OLD_PACKAGE not in raw and package_rename.OLD_ENV_PREFIX not in raw:
            continue
        try:
            document = json.loads(raw)
        except ValueError:
            continue
        changes: list[dict[str, Any]] = []

        def walk(value: Any, where: str) -> Any:
            if isinstance(value, dict):
                moved = {}
                for key, item in value.items():
                    new_key = package_rename.renamed(key, env_names) if isinstance(key, str) else key
                    if new_key != key:
                        changes.append({"where": f"{where}.{key}" if where else key, "from": key, "to": new_key})
                    moved[new_key] = walk(item, f"{where}.{new_key}" if where else str(new_key))
                return moved
            if isinstance(value, list):
                return [walk(item, f"{where}[{index}]") for index, item in enumerate(value)]
            if isinstance(value, str):
                new = package_rename.renamed(value, env_names)
                if new != value:
                    changes.append({"where": where, "from": value, "to": new})
                return new
            return value

        document = walk(document, "")
        written = bool(changes) and not dry_run
        if written:
            before_write(path)
            text = package_rename.renamed(raw, env_names)
            try:
                same = json.loads(text) == document
            except ValueError:
                same = False
            if not same:
                text = json.dumps(document, ensure_ascii=False, indent=indent_of(path, default=2)) + "\n"
            atomic_write_text(path, text)
        if changes:
            files.append({"file": path.name, "records_changed": len(changes), "changes": changes,
                          "conflicts": [], "written": written})
    return {"files": files}


#: The console's layout file, and the list in it that grows when a version adds a component.
CONSOLE_FILE = "webhost_config.json"


def _console_apps(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Add the console apps this version ships and this node's ``webhost_config.json`` lacks.

    `init` writes the file once, from the package. A node carried forward - by `pip install
    --upgrade`, or filled from another node's bundle - keeps the list it had, so a component a
    later version added is never offered: a node filled by bundle had no `transport` app, which
    0.24.0 introduced.

    **Only added, never changed.** An entry the file already holds is the operator's - renamed,
    re-ordered, its app commands edited - and stays as it is; an entry is new by its `app_code`
    alone. The bot's commands are deliberately not treated this way: a command has no off switch
    but its level, so adding one widens what the bot does - that file is the operator's to edit
    (`telegram.cli command-level`).
    """
    from dbabrain.common import scaffold

    shipped = scaffold.packaged_default("data/" + CONSOLE_FILE)
    path = root / CONSOLE_FILE
    if not isinstance(shipped, dict) or not path.is_file():
        return {"files": []}
    document = json.loads(path.read_bytes().decode("utf-8-sig"))
    apps = document.get("apps") if isinstance(document, dict) else None
    if not isinstance(apps, list):
        return {"files": []}
    held = {str(item.get("app_code")) for item in apps if isinstance(item, dict)}
    missing = [item for item in shipped.get("apps") or []
               if isinstance(item, dict) and item.get("app_code")
               and str(item["app_code"]) not in held]
    written = bool(missing) and not dry_run
    if written:
        before_write(path)
        apps.extend(json.loads(json.dumps(item)) for item in missing)
        atomic_write_text(path, json.dumps(document, ensure_ascii=False,
                                           indent=indent_of(path)) + "\n")
    return {"files": [{"file": CONSOLE_FILE, "records_changed": len(missing), "conflicts": [],
                       "changes": [{"field": "apps[]", "to": str(item["app_code"]),
                                    "action": "added"} for item in missing],
                       "written": written}]}


#: An instance's ``report_policy`` keys no code has read. ``severity_overrides`` had a reader in the
#: policy engine (``_apply_instance_policy``, removed in 0.34.0) that nothing called; the other three
#: had none at all. Each with the values that mean "nothing set". ``disabled_metric_codes`` stays:
#: since 0.34.0 the alert reports read it (``reports.metrics_reports._report_disabled_metric_codes``).
UNREAD_REPORT_KEYS = {"enabled": (True, None), "severity_overrides": ({}, None),
                      "disabled_event_codes": ([], None), "disabled_report_events": ([], None)}
INSTANCES_FILE = "db_instances.json"


def _unread_report_keys(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Remove the four ``report_policy`` keys of an instance that nothing reads (0.34.0).

    Found on 2026-10-23 looking for what silences an alert on one server: 25 records carried
    ``enabled``, ``severity_overrides``, ``disabled_event_codes`` and ``disabled_report_events``, all
    at their empty defaults, and none of them did anything - a reader of the file could believe an
    override was in force. Only an empty default goes; a key holding a value is a conflict and its
    file is left as it is, because what it was meant to do never happened and the operator says
    whether it should (``metrics.severity_map`` / ``metric_overrides`` is what lowers a status).
    """
    files: list[dict[str, Any]] = []
    for name in (INSTANCES_FILE, INSTANCES_FILE.replace(".json", ".example.json")):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        records = document.get("db_instances") if isinstance(document, dict) else None
        if not isinstance(records, list):
            continue
        changes: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        for index, record in enumerate(records):
            policy = record.get("report_policy") if isinstance(record, dict) else None
            if not isinstance(policy, dict):
                continue
            where = f"db_instances[{index}] {record.get('server_id') or ''}".strip()
            held = {key: policy[key] for key in UNREAD_REPORT_KEYS
                    if key in policy and policy[key] not in UNREAD_REPORT_KEYS[key]}
            if held:
                conflicts.append({"where": where, "values": held,
                                  "reason": "a value in a report_policy key nothing reads"})
                continue
            gone = [key for key in UNREAD_REPORT_KEYS if key in policy]
            for key in gone:
                del policy[key]
            if gone:
                changes.append({"where": where, "field": "report_policy", "removed": gone})
        written = bool(changes) and not conflicts and not dry_run
        if written:
            before_write(path)
            # The file's own text first, so a hand-formatted example keeps its layout; trusted
            # only when it parses to exactly the migrated document.
            text = _without_unread_report_lines(path.read_bytes().decode("utf-8-sig"))
            if json.loads(text) != document:
                text = json.dumps(document, ensure_ascii=False,
                                  indent=indent_of(path, default=2)) + "\n"
            atomic_write_text(path, text)
        files.append({"file": name, "records_changed": len(changes), "changes": changes,
                      "conflicts": conflicts, "written": written})
    return {"files": files}


def _retired_alerts(root: Path, *, dry_run: bool, before_write: Any) -> list[dict[str, Any]]:
    """``db_instances.json`` and its example without the instance field ``alerts``.

    The file's own text first, as :func:`_unread_report_keys` writes it, so a hand-formatted file keeps its layout;
    trusted only when it parses to exactly the migrated document. A conflict leaves its file unwritten."""
    files: list[dict[str, Any]] = []
    for name in (INSTANCES_FILE, INSTANCES_FILE.replace(".json", ".example.json")):
        path = root / name
        if not path.is_file():
            continue
        raw = path.read_bytes().decode("utf-8-sig")
        document = json.loads(raw)
        changes, conflicts = report_policy.retire_alerts(document)
        written = bool(changes) and not conflicts and not dry_run
        if written:
            before_write(path)
            text = report_policy.without_alerts_lines(raw)
            if json.loads(text) != document:
                text = json.dumps(document, ensure_ascii=False, indent=indent_of(path, default=2)) + "\n"
            atomic_write_text(path, text)
        files.append({"file": name, "records_changed": len(changes), "changes": changes,
                      "conflicts": conflicts, "written": written})
    return files


_UNREAD_LINE = re.compile(
    r'^[ \t]*"(?:enabled|severity_overrides|disabled_event_codes|disabled_report_events)"'
    r'[ \t]*:[ \t]*(?:true|\{[ \t]*\}|\[[ \t]*\])[ \t]*,?[ \t]*\r?\n', re.M)
_REPORT_POLICY_BLOCK = re.compile(r'("report_policy"[ \t]*:[ \t]*\{)([^{}]*(?:\{[ \t]*\}[^{}]*)*)(\})')


def _without_unread_report_lines(raw: str) -> str:
    """Each ``report_policy`` block of ``raw`` without the lines of its unread empty keys.

    Line by line inside the block, so the rest of the file - inline arrays, blank lines - is left
    exactly as written; a comma left dangling before the closing brace is taken off.
    """
    def block(match: "re.Match[str]") -> str:
        body = _UNREAD_LINE.sub("", match.group(2))
        body = re.sub(r",([ \t]*\r?\n[ \t]*)$", r"\1", body)
        return match.group(1) + body + match.group(3)

    return _REPORT_POLICY_BLOCK.sub(block, raw)


#: The files this version ships as REFERENCE rather than configuration: nobody edits them, every node
#: holds the same bytes, and the other steps are checked against them. They go first, because an
#: older copy calls every field the next step moves an unknown one.
REFERENCE_FILES = ("shared_config_objects.json", "config_references.json")


def _same_reference(path: Path, shipped: Path) -> bool:
    """Whether a node's reference file says what this version ships.

    Compared as documents, not bytes: `init` writes these through `json.dumps` in text mode, so a
    root this version created on Windows holds the same reference with CRLF and a different indent,
    and a byte comparison called it an older version's on the day it was written - one node's
    `init` announced three records to move, two of them these. A file that does not parse is not
    the shipped one.
    """
    try:
        return (json.loads(path.read_bytes().decode("utf-8-sig"))
                == json.loads(shipped.read_bytes().decode("utf-8-sig")))
    except (OSError, ValueError):
        return False


def _reference_files(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    for name in REFERENCE_FILES:
        shipped = PACKAGED_CATALOGUE / name
        for candidate in (name, name.replace(".json", ".example.json")):
            path = root / candidate
            if not path.is_file() or not shipped.is_file():
                continue
            if _same_reference(path, shipped):
                continue
            written = not dry_run
            if written:
                before_write(path)
                atomic_write_text(path, shipped.read_bytes().decode("utf-8"))
            files.append({"file": candidate, "records_changed": 1,
                          "changes": [{"field": "(whole file)", "to": f"this version's {name}"}],
                          "conflicts": [], "written": written})
    return {"files": files}

#: Where a restore entry's machines live since 0.22.0: (block, legacy key inside it, the entry's key). The
#: parser refuses each legacy key by name since 2.1 phase 4, so this step is how a file written before reads.
_RESTORE_IDS = (("source", "id", "server_id"), ("source", "server_id", "server_id"),
                ("target", "id", "target_server_id"))
_RESTORE_ENTRY_PATHS = ("backup_restore.restores[]", "backup_restore.sources[]", "backup_restore")


def _rename_block_spellings(entry: dict[str, Any], *, label: str, changes: list[dict[str, Any]],
                            conflicts: list[dict[str, Any]]) -> int:
    """Rename the old spellings inside ``entry``'s ``source`` / ``target`` (lib.field_names.RENAMES), each key
    in its place; a block holding both spellings with two values is a conflict and left as it is. 1 when the
    entry changed."""
    changed = 0
    for block_name in ("source", "target"):
        block = entry.get(block_name)
        # An SMB entry's blocks have no renames since 2.2.0: the entry is not run, only named.
        renames = field_names.RENAMES.get(f"restore_{block_name}", {})
        if not isinstance(block, dict) or not any(name in block for name in renames):
            continue
        clash = [name for name in renames if name in block and renames[name] in block
                 and block[renames[name]] != block[name]]
        if clash:
            conflicts.extend({"where": label, "standard": f"{block_name}.{renames[name]}",
                              "values": {f"{block_name}.{name}": block[name],
                                         f"{block_name}.{renames[name]}": block[renames[name]]}} for name in clash)
            continue
        rebuilt: dict[str, Any] = {}
        for key, value in block.items():
            standard = renames.get(key, key)
            if standard != key:
                changes.append({"where": label, "field": f"{block_name}.{key}", "to": f"{block_name}.{standard}",
                                "value": value})
            rebuilt.setdefault(standard, block.get(standard, value))
        entry[block_name] = rebuilt
        changed = 1
    return changed


def _restore_machine_ids(root: Path, *, dry_run: bool,
                         before_write: Any) -> dict[str, Any]:
    """Move ``source.id`` (or ``source.server_id``) / ``target.id`` onto the restore entry as ``server_id`` /
    ``target_server_id``, and write each block's other old spellings (``password_env``...) in the one read.

    field-names renames those on ``restores[]`` from the reference's paths; the ``sources[]`` form is read
    too, and a reference path no file holds is refused (its guard), so this step names the blocks itself."""
    files: list[dict[str, Any]] = []
    for name in ("restore_config.json", "restore_config.example.json"):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        changes: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        records = 0
        # The sources[] form (each item inheriting the block's own source / target) is read too, so it is moved
        # too: an entry the parser refuses by a field's name must be one this step writes.
        entries = [found for where in _RESTORE_ENTRY_PATHS for found in shared_objects.walk_records(document, where)]
        for label, entry in entries:
            if not isinstance(entry, dict):
                continue
            renamed = _rename_block_spellings(entry, label=label, changes=changes, conflicts=conflicts)
            moves = []
            for block_name, legacy, standard in _RESTORE_IDS:
                block = entry.get(block_name)
                if not isinstance(block, dict) or legacy not in block:
                    continue
                # The entry's own value, or one an earlier legacy key of this entry is moving there.
                held = entry.get(standard, next((entry[b][k] for b, k, s in moves if s == standard), None))
                if held is not None and held != block[legacy]:
                    conflicts.append({"where": label, "standard": standard,
                                      "values": {f"{block_name}.{legacy}": block[legacy], standard: held}})
                    continue
                moves.append((block_name, legacy, standard))
            if not moves:
                records += renamed
                continue
            records += 1
            rebuilt: dict[str, Any] = {}
            for key, value in entry.items():
                gone = {legacy for block_name, legacy, _ in moves if block_name == key}
                if gone:
                    value = {k: v for k, v in value.items() if k not in gone}
                rebuilt[key] = value
                if key == "restore_id":
                    for block_name, legacy, standard in moves:
                        rebuilt.setdefault(standard, entry.get(standard, entry[block_name][legacy]))
            for block_name, legacy, standard in moves:
                rebuilt.setdefault(standard, entry[block_name][legacy])
                changes.append({"where": label, "field": f"{block_name}.{legacy}", "to": standard,
                                "value": entry[block_name][legacy]})
            entry.clear()
            entry.update(rebuilt)
        written = bool(changes) and not conflicts and not dry_run
        if written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False,
                                               indent=indent_of(path)) + "\n")
        files.append({"file": name, "records_changed": records, "changes": changes,
                      "conflicts": conflicts, "written": written})
    return {"files": files}


def _smb_entries(root: Path) -> list[dict[str, Any]]:
    """Each SMB entry of the node's restore file, named as a conflict (2.2): none runs since 2.2, and none is
    restated here - the folder on the source host its share serves is not in the entry, and a guess at it would
    copy from the wrong place. The answer says how to restate it; the file is not written."""
    files: list[dict[str, Any]] = []
    for name in ("restore_config.json",):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        section = document.get("backup_restore") if isinstance(document, dict) else None
        items = section.get("restores") if isinstance(section, dict) else None
        conflicts = [{"where": f"restores[{item.get('restore_id') or index}]",
                      "why": restore_kind.SMB_RETIRED.format(restore_id=item.get("restore_id") or f"restores[{index}]")}
                     for index, item in enumerate(items or [])
                     if isinstance(item, dict) and not restore_kind.is_script_restore(item)]
        files.append({"file": name, "records_changed": 0, "changes": [], "conflicts": conflicts, "written": False})
    return files


def _earlier_defaults(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """State, in each record, the value it has been leaving to a default this version renamed.

    After the steps that move a record's shape, so it reads ``db_type``, ``jobs`` and ``env`` where
    this version keeps them. The example file is not touched: it is the shipped one's copy, and
    nothing runs from it.
    """
    files: list[dict[str, Any]] = []

    def stated(path: Path, document: Any, changes: list[dict[str, str]]) -> None:
        written = bool(changes) and not dry_run
        if written:
            if path.is_file():
                before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False,
                                               indent=indent_of(path) if path.is_file() else 2) + "\n")
        files.append({"file": path.name, "records_changed": len({item["where"] for item in changes}),
                      "changes": changes, "conflicts": [], "written": written})

    path = root / "restore_config.json"
    if path.is_file():
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        stated(path, document, earlier_defaults.state_backup_certificate(document)
               + earlier_defaults.state_staging_marker(document))

    path = root / "app_commands.json"
    if path.is_file():
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        stated(path, document, earlier_defaults.state_app_commands(document))

    path = root / "db_instances.json"
    if path.is_file():
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        stated(path, document, earlier_defaults.state_run_as(document))

    # The lab folders were constants in the code, so every node ran on them. The code holds none
    # now and refuses a lab command that finds none stated: each node is told the two it used. A
    # node with no sre_config.json is given the shipped one, which states them - a file holding
    # that block alone would not be a sre_config.json anything else could read.
    path = root / "sre_config.json"
    if path.is_file():
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        stated(path, document, earlier_defaults.state_lab_folders(document))
    else:
        shipped = Path(earlier_defaults.__file__).resolve().parents[1] / "sre" / "catalogue" / path.name
        if shipped.is_file():
            if not dry_run:
                atomic_write_text(path, shipped.read_bytes().decode("utf-8-sig"))
            files.append({"file": path.name, "records_changed": 1, "conflicts": [], "written": not dry_run,
                          "changes": [{"where": path.name, "field": "(the file)",
                                       "value": "created from the shipped one, which states sre.docker_db"}]})
    return {"files": files}


def _instance_facts(root: Path, *, dry_run: bool, before_write: Any) -> list[dict[str, Any]]:
    """A restore entry's env facts of its target machine onto that machine's record (2.2):
    lib.instance_fields.move_entry_facts. A conflict writes nothing.

    The machine's record first: a run stopped between the two files leaves the fact in both, and the next one takes it
    off the entry. The other way round it stood in neither - a disk that filled there lost an ``ORACLE_HOME``, and the
    next run found nothing to move."""
    from dbabrain.lib import instance_fields

    files: list[dict[str, Any]] = []
    for restores_name, instances_name in (("restore_config.json", "db_instances.json"),
                                          ("restore_config.example.json", "db_instances.example.json")):
        restores_path, instances_path = root / restores_name, root / instances_name
        if not restores_path.is_file() or not instances_path.is_file():
            continue
        restores = json.loads(restores_path.read_bytes().decode("utf-8-sig"))
        instances = json.loads(instances_path.read_bytes().decode("utf-8-sig"))
        changes, conflicts = instance_fields.move_entry_facts(restores, instances)
        written = bool(changes) and not conflicts and not dry_run
        if written:
            for path, document in ((instances_path, instances), (restores_path, restores)):
                before_write(path)
                atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=indent_of(path)) + "\n")
        files.append({"file": restores_name, "records_changed": len({change["where"] for change in changes}),
                      "changes": changes, "conflicts": conflicts, "written": written})
    return files


def _one_place(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Each backup field in its one home: lib.restore.stated.place_fields. Before
    stated-integrity, which would otherwise state an entry field the entry lacks while a job holds it."""
    files: list[dict[str, Any]] = []
    for name in ("restore_config.json", "restore_config.example.json"):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        changes, conflicts = restore_stated.place_fields(document)
        written = bool(changes) and not conflicts and not dry_run
        if written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False,
                                               indent=indent_of(path)) + "\n")
        files.append({"file": name, "records_changed": len({change["where"] for change in changes}),
                      "changes": changes, "conflicts": conflicts, "written": written})
    return {"files": files}


def _backup_level(root: Path, *, dry_run: bool, before_write: Any) -> list[dict[str, Any]]:
    """Every backup job states its ``level`` (2.5.0): ``lib.restore.stated.state_backup_levels``. A
    job it cannot read one from is a conflict and its file is not written - a level is never guessed."""
    files: list[dict[str, Any]] = []
    for name in ("restore_config.json", "restore_config.example.json"):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        changes, conflicts = restore_stated.state_backup_levels(document)
        written = bool(changes) and not conflicts and not dry_run
        if written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=indent_of(path)) + "\n")
        files.append({"file": name, "records_changed": len(changes), "changes": changes, "conflicts": conflicts,
                      "written": written})
    return files


def _stated_integrity(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Write ``integrity`` into every restore entry that states none (0.34.0), and every field a
    backup or restore record left to a default at the value it ran on (0.39.0).

    The example file too: it is the worked entry a person copies, and an example without the
    block would teach the one shape check-objects now refuses.
    """
    files: list[dict[str, Any]] = []
    for name in ("restore_config.json", "restore_config.example.json"):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        changes = (restore_integrity.state_restore_integrity(document)
                   + offload_rules.state_offload(document)
                   + backup_scope.state_backup_databases(document)
                   # 0.39.0: a script-driven SQL Server restore states which databases it
                   # restores and the name each lands under - what its env.MSSQL_DATABASES said.
                   + restore_landing.state_restore_landing(document)
                   # 0.39.0: the fields that decided a run from a default, at the value the
                   # record had been running on - for a restore production as a target, the
                   # consistency check, what the copy takes and the room it must find; for every
                   # restore entry, backup entry and backup job its switch, schedule and notify rules
                   # (lib.restore.stated has the four tables).
                   + restore_stated.state_restore_fields(document))
        written = bool(changes) and not dry_run
        if written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False,
                                               indent=indent_of(path)) + "\n")
        # Records, not fields: one entry given both integrity and action is one record changed.
        files.append({"file": name, "records_changed": len({change["where"] for change in changes}),
                      "changes": changes, "conflicts": [], "written": written})
    return {"files": files}


def _notify_warning(root: Path, *, dry_run: bool, before_write: Any) -> list[dict[str, Any]]:
    """Every notify object states ``alert_on_warning``: a copy of its own ``alert_on_error``, the rule its warnings went
    by until then (``lib.earlier_defaults.state_warning_rules``) - the restore file and the SQL targets, each with its
    example. A file with a conflict is not written: one object with nothing to copy is named, and the others wait for
    it, as every step treats a conflict."""
    files: list[dict[str, Any]] = []
    for stem in ("restore_config.json", "sql_targets.json"):
        for name in (stem, stem.replace(".json", ".example.json")):
            path = root / name
            if not path.is_file():
                continue
            document = json.loads(path.read_bytes().decode("utf-8-sig"))
            changes, conflicts = earlier_defaults.state_warning_rules(document)
            written = bool(changes) and not conflicts and not dry_run
            if written:
                before_write(path)
                atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=indent_of(path)) + "\n")
            files.append({"file": name, "records_changed": len(changes), "changes": changes,
                          "conflicts": conflicts, "written": written})
    return files


def _stated_sql_target_login(root: Path, *, dry_run: bool, before_write: Any) -> list[dict[str, Any]]:
    """Every SQL target states its ``credential_name``: the login it ran with until then - its instance's
    ``default_credential_name`` - written on the target (``lib.sql_target_logins.state_target_logins``). A file with a
    conflict is not written, as every step treats one."""
    files: list[dict[str, Any]] = []
    inventory = root / INSTANCES_FILE
    instances = (json.loads(inventory.read_bytes().decode("utf-8-sig")).get("db_instances") or []
                 if inventory.is_file() else [])
    for name in ("sql_targets.json", "sql_targets.example.json"):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        changes, conflicts = sql_target_logins.state_target_logins(document, instances)
        written = bool(changes) and not conflicts and not dry_run
        if written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=indent_of(path)) + "\n")
        files.append({"file": name, "records_changed": len(changes), "changes": changes,
                      "conflicts": conflicts, "written": written})
    return files


#: The block of ``sql_targets.json`` that bounds what a run's row keeps of its result (2.9).
STORED_RESULT_BLOCK = "stored_result"


def _state_stored_result(document: Any, shipped: dict[str, Any]) -> list[dict[str, str]]:
    """What the shipped ``stored_result`` states and the node's leaves out, written above the targets. A result had no
    limit until 2.9, so no number a node ran on exists: the value is the shipped file's. What a node states stays; a
    block that is no object is left for ``check-objects`` to name."""
    block = document.get(STORED_RESULT_BLOCK, {}) if isinstance(document, dict) else None
    if not isinstance(block, dict):
        return []
    missing = {name: value for name, value in shipped[STORED_RESULT_BLOCK].items() if name not in block}
    if not missing:
        return []
    rest = dict(document)
    rest.pop(STORED_RESULT_BLOCK, None)
    targets = {name: rest.pop(name) for name in ("sql_targets",) if name in rest}
    document.clear()
    document.update({**rest, STORED_RESULT_BLOCK: {**block, **missing}, **targets})
    return [{"where": STORED_RESULT_BLOCK, "field": name,
             "value": f"{value} (the largest result a run keeps in its row - as the shipped file states it; until now it had no limit)"}
            for name, value in missing.items()]


def _retention_per_type(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Each backup entry states ``cleanup_retention`` once, for the folder its jobs write (0.35.0):
    the jobs' values folded onto the entry - lib.cleanup_retention.fold_entry says how, and
    names every entry whose behaviour that changes. A dry run first is the way to read that list."""
    files: list[dict[str, Any]] = []
    for name in ("restore_config.json", "restore_config.example.json"):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        changes, conflicts = cleanup_retention.fold_into_entries(document)
        written = bool(changes) and not dry_run
        if written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False,
                                               indent=indent_of(path)) + "\n")
        files.append({"file": name, "records_changed": len(changes), "changes": changes,
                      "conflicts": conflicts, "written": written})
    return {"files": files}


def _report_texts(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """The shipped texts of the report pages written into a node's own files where it states none
    (0.39.0, lib.report_texts): each metric's What to do sentences, label and summary items in
    ``metric_definitions.json``, the ``health_areas`` table, the ``server_tables``, each ``page_rules`` setting, each area's and fleet card's text and
    the environments whose asked restarts are no news in ``reports_config.json``, the horizons of ``capacity_policy.json`` - the
    examples beside them too, as the other steps treat a worked example."""
    from dbabrain.common import scaffold
    from dbabrain.lib import capacity_forecast, health_areas, page_rules, report_texts, server_tables

    plans = (("metric_definitions.json", scaffold.packaged_catalogue(), report_texts.state_metric_texts),
             ("capacity_policy.json", scaffold.packaged_default("data/capacity_policy.json") or {}, capacity_forecast.state_horizons),
             ("reports_config.json", scaffold.packaged_default("data/reports_config.json") or {},
              lambda document, shipped: (health_areas.state_health_areas(document, shipped)
                                         + server_tables.state_server_tables(document, shipped)
                                         + page_rules.state_page_rules(document, shipped)
                                         + report_texts.state_page_texts(document, shipped)
                                         + report_texts.state_quiet_restarts(document, shipped))))
    files: list[dict[str, Any]] = []
    for stem, shipped, state in plans:
        files.extend(_state_shipped_texts(root, stem, shipped, state, dry_run=dry_run, before_write=before_write))
    return {"files": files}


def _menu_descriptions(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Each bot command's menu line written into a node's commands where it states none (0.39.0,
    lib.bot_menu): the menu is read from the commands file, so a command without its line would be
    left out of it."""
    from dbabrain.common import scaffold
    from dbabrain.lib import bot_menu

    shipped = scaffold.packaged_default("data/telegram_support_commands.json") or {}
    return {"files": _state_shipped_texts(root, "telegram_support_commands.json", shipped,
                                          bot_menu.state_menu_descriptions, dry_run=dry_run,
                                          before_write=before_write)}


def _state_shipped_texts(root: Path, stem: str, shipped: dict[str, Any], state: Any, *, dry_run: bool,
                         before_write: Any) -> list[dict[str, Any]]:
    """One file of :func:`_report_texts` and its example: read, stated, written when it changed.

    What ``state`` marks ``offered`` it has not written: a value the node states and this version ships differently
    (:func:`upgrade`, ``take``). It is answered beside the changes and is none."""
    files: list[dict[str, Any]] = []
    for name in (stem, stem.replace(".json", ".example.json")):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        said = state(document, shipped)
        changes = [item for item in said if not item.get("offered")]
        written = bool(changes) and not dry_run
        if written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False,
                                               indent=indent_of(path)) + "\n")
        files.append({"file": name, "records_changed": len(changes), "changes": changes,
                      "conflicts": [], "written": written,
                      "offers": [{key: value for key, value in item.items() if key != "offered"}
                                 for item in said if item.get("offered")]})
    return files


def _refuse_unreadable(root: Path) -> None:
    """Every JSON file of the folder parsed before a step writes the first one; those that do not are named together.

    A step that met one stopped the run with a line and a column and no name, the steps before it written; two others
    passed it over in silence, so the names it held stayed the old ones. The reference files are not asked: the first
    step replaces a broken one."""
    broken = []
    for path in sorted(root.glob("*.json")):
        if path.name.replace(".example.json", ".json") in REFERENCE_FILES:
            continue
        try:
            json.loads(path.read_bytes().decode("utf-8-sig"))
        except ValueError as exc:
            broken.append(f"{path.name} ({exc})")
    if broken:
        raise ValueError(f"{len(broken)} file(s) of {root} are no readable JSON: {'; '.join(broken)}. Nothing was written: "
                         "mend them, or move one that is not this node's out of the folder, and run this again.")


def _conflicts_said(results: list[dict[str, Any]], *, dry_run: bool) -> str:
    """``"; 2 CONFLICT(S) - ..."``: which files were left as they were, and which were written without what is in conflict."""
    held = [(step["step"], item) for step in results for item in step["files"] if item["conflicts"]]
    if not held:
        return ""
    count = sum(len(item["conflicts"]) for _step, item in held)
    names = {written: ", ".join(sorted({f"{item['file']} ({step})" for step, item in held if bool(item.get("written")) == written}))
             for written in (False, True)}
    if dry_run:
        return f"; {count} CONFLICT(S) in {names[False]}"
    said = [f"not written: {names[False]}"] if names[False] else []
    said += [f"written, without what is in conflict: {names[True]}"] if names[True] else []
    return f"; {count} CONFLICT(S) - {'; '.join(said)}"


def _offers_said(results: list[dict[str, Any]]) -> str:
    """What the node states and this version ships differently, said with the way to take it."""
    offered = {step["step"]: sum(len(item.get("offers") or []) for item in step["files"]) for step in results}
    offered = {step: count for step, count in offered.items() if count}
    if not offered:
        return ""
    return (f"; {sum(offered.values())} value(s) this node states are kept where this version ships another - see offers; to take the "
            f"shipped ones: {json.dumps({'steps': sorted(offered), 'dry_run': False})}")


def _stated_ai_assist(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Every field of ``ai_assist.json`` stated (0.34.0, R50): the shipped file where a node has
    none, the missing fields of its own file where it has one."""
    files: list[dict[str, Any]] = []
    path = root / ai_assist_rules.FILE_NAME
    if not path.is_file():
        shipped = Path(ai_assist_rules.__file__).resolve().parents[1] / "telegram" / "catalogue" / path.name
        if shipped.is_file():
            if not dry_run:
                atomic_write_text(path, shipped.read_bytes().decode("utf-8-sig"))
            files.append({"file": path.name, "records_changed": 1, "conflicts": [], "written": not dry_run,
                          "changes": [{"where": path.name, "field": "(the file)",
                                       "value": "created from the shipped one: off, no key, nobody switched on"}]})
        return {"files": files}
    groups_path = root / "telegram_groups.json"
    for name in (ai_assist_rules.FILE_NAME, "ai_assist.example.json"):
        path = root / name
        if not path.is_file():
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        changes: list[dict[str, Any]] = []
        conflicts: list[dict[str, Any]] = []
        # Early builds named the assistant's chats by id. A chat is named by its level now, on its
        # own row: each listed group with no level takes the assistant's, then the list goes.
        chat_ids = document.get(ai_assist_rules.RETIRED_CHAT_IDS)
        if chat_ids is not None and name == ai_assist_rules.FILE_NAME:
            # telegram_chat may be a list of levels since 2026-11-04; the retired ids were one chat.
            level = (ai_assist_rules.chat_levels(document.get("telegram_chat"))
                     or (ai_assist_rules.AI_ASSIST_LEVEL,))[0]
            if groups_path.is_file():
                groups_document = json.loads(groups_path.read_bytes().decode("utf-8-sig"))
                rows = groups_document.get("telegram_groups") or []
                groups_changed = False
                for chat_id in chat_ids:
                    row = next((item for item in rows if str(item.get("group_id")) == str(chat_id)), None)
                    if row is None:
                        continue
                    current = str(row.get("notify_level") or "").strip().lower()
                    if current == level:
                        continue
                    if current:
                        conflicts.append({"where": f"telegram_groups.json[{chat_id}]", "field": "notify_level",
                                          "value": f"is {current!r}; the assistant's chat needs {level!r} - "
                                                   "set it with telegram group-level"})
                        continue
                    row["notify_level"] = level
                    groups_changed = True
                    changes.append({"where": f"telegram_groups.json[{chat_id}]", "field": "notify_level",
                                    "value": f"{level} (was chat_ids in {name})"})
                if groups_changed and not dry_run:
                    before_write(groups_path)
                    atomic_write_text(groups_path, json.dumps(groups_document, ensure_ascii=False,
                                                              indent=indent_of(groups_path)) + "\n")
            document.pop(ai_assist_rules.RETIRED_CHAT_IDS, None)
            changes.append({"where": name, "field": ai_assist_rules.RETIRED_CHAT_IDS,
                            "value": "removed - the chat is the group with notify_level telegram_chat"})
            if "telegram_chat" not in document:
                # The node's own chats, moved to that level: telegram_chat names it. Since 2.2.0
                # the shipped value is empty, and the shipped value written below would leave them unanswered.
                document["telegram_chat"] = level
                changes.append({"where": name, "field": "telegram_chat", "value": f"{level} (its chats' level)"})
        elif chat_ids is not None:
            document.pop(ai_assist_rules.RETIRED_CHAT_IDS, None)
            changes.append({"where": name, "field": ai_assist_rules.RETIRED_CHAT_IDS, "value": "removed"})
        # The assistant's own tools are gone, their fields with them - a file still stating one is
        # refused as stating a field nobody declares (R50), so they are taken out here.
        for field in ai_assist_rules.RETIRED_TOOL_FIELDS:
            if field in document:
                document.pop(field)
                changes.append({"where": name, "field": field,
                                "value": "removed - the assistant's tools are the MCP server's that only read"})
        for field, why in ai_assist_rules.RETIRED_FIELDS.items():
            if field in document:
                was = document.pop(field)
                changes.append({"where": name, "field": field, "value": f"removed (it said {was!r}): {why}"})
        stated = ai_assist_rules.state_ai_assist(document)
        changes += [{"where": name, "field": field, "value": "the shipped value"} for field in stated]
        if any(field == "web_users" or field.endswith(f".{ai_assist_rules.MCP_USER_FIELD}") for field in stated):
            # Which MCP user a person is cannot be read from anywhere - a guess would hand them another's
            # rights. They are listed here, once, and each answer they get says it until an administrator names them.
            nobody = ai_assist_rules.nobody_is(document)
            changes.append({"where": name, "field": ai_assist_rules.MCP_USER_FIELD, "value": (
                (f"null for {'; '.join(nobody)} - " if nobody else "")
                + "the assistant runs no tool for a person named as no MCP user: set mcp_user_id on each users[] entry, "
                  "and list each console account that asks in web_users[] as {username, mcp_user_id} "
                  "(`dbabrain mcp user-list` names the users; `dbabrain telegram ai-ask` runs as local_user_id of "
                  "mcp_tools.json)")})
        written = bool(changes) and not dry_run
        if written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=indent_of(path)) + "\n")
        files.append({"file": name, "records_changed": 1 if changes else 0, "changes": changes,
                      "conflicts": conflicts, "written": written})
    return {"files": files}


def _shipped_relay_fields() -> dict[str, Any]:
    """The relay's fields of the shipped ``mcp_tools.json`` (2.3, ``lib.mcp_tools.RELAY_FIELDS``) - the values live
    in that file alone."""
    from dbabrain.common import scaffold

    shipped = scaffold.packaged_default(f"data/{mcp_tools_rules.FILE_NAME}") or {}
    return {field: shipped[field] for field in mcp_tools_rules.RELAY_FIELDS if field in shipped}


def _stated_mcp_tools(root: Path, *, dry_run: bool, before_write: Any) -> dict[str, Any]:
    """Every field of ``mcp_tools.json`` stated (0.38.0, R50): the shipped file where a node has none,
    the missing fields of its own file (and of its example) where it has one - and a field this version no longer
    reads taken out (``lib.mcp_tools.RETIRED_FIELDS``: ``tool_set``)."""
    files: list[dict[str, Any]] = []
    path = root / mcp_tools_rules.FILE_NAME
    relay = _shipped_relay_fields()
    if not path.is_file():
        if not dry_run:
            atomic_write_text(path, json.dumps({**mcp_tools_rules.DEFAULTS, **relay}, ensure_ascii=False,
                                               indent=2) + "\n")
        files.append({"file": path.name, "records_changed": 1, "conflicts": [], "written": not dry_run,
                      "changes": [{"where": path.name, "field": "(the file)",
                                   "value": "created from the shipped one: every tool on, each call logged"}]})
    for name in (mcp_tools_rules.FILE_NAME, "mcp_tools.example.json"):
        path = root / name
        if not path.is_file() or (name == mcp_tools_rules.FILE_NAME and files):
            continue
        document = json.loads(path.read_bytes().decode("utf-8-sig"))
        changes = [{"where": name, "field": field, "value": "the shipped value"}
                   for field in mcp_tools_rules.state_mcp_tools(document)]
        for field, value in relay.items():
            # 2.3: how a relayed call's user is proved - the shipped file's values, never a value in code.
            if field not in document:
                document[field] = value
                changes.append({"where": name, "field": field, "value": "the shipped value"})
        for field, why in mcp_tools_rules.RETIRED_FIELDS.items():
            # A field this version no longer reads is refused by name, so it is taken out here.
            if field in document:
                was = document.pop(field)
                changes.append({"where": name, "field": field, "value": f"removed (it said {was!r}): {why}"})
        written = bool(changes) and not dry_run
        if written:
            before_write(path)
            atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=indent_of(path)) + "\n")
        files.append({"file": name, "records_changed": 1 if changes else 0, "changes": changes,
                      "conflicts": [], "written": written})
    return {"files": files}


def _scheduler_lease(root: Path, *, dry_run: bool, before_write: Any) -> list[dict[str, Any]]:
    """2.7: the lease block of ``store_config.json`` and the two placement fields of every app
    command (``lib.scheduler_lease``).

    A node that schedules (it has ``app_commands.json``) and has no ``store_config.json`` runs on the
    built-in SQLite store: its daemon would refuse to start for want of a lease, so it is given the file,
    holding the block alone - every other setting of its store stays where it was read from until now.

    Where a shipped command runs is read from the shipped ``app_commands.json`` - the one place that
    states it. A package that does not hold that file readable is refused by its name: a placement
    written from nothing would be a guess about which node runs the console.
    """
    from dbabrain.common import scaffold

    written_as = "data/app_commands.json"
    shipped_commands = scaffold.packaged_default(written_as)
    if (root / "app_commands.json").is_file() and not scheduler_lease_rule.shipped_placement(shipped_commands):
        raise ValueError(
            f"step {scheduler_lease_rule.UPGRADE_STEP}: the shipped app commands "
            f"({scaffold.PACKAGE_ROOT / scaffold.PACKAGED_DEFAULTS[written_as]}) could not be read, or state no "
            f"{scheduler_lease_rule.ON_STANDBY_FIELD} / {scheduler_lease_rule.BESIDE_FIELD}: where each shipped "
            "command runs on two nodes is read from that file, and nothing was written.")
    files = _state_shipped_texts(root, "store_config.json", None, scheduler_lease_rule.state_lease,
                                 dry_run=dry_run, before_write=before_write)
    store_file = root / "store_config.json"
    if not store_file.is_file() and (root / "app_commands.json").is_file():
        document: dict[str, Any] = {}
        changes = scheduler_lease_rule.state_lease(document)
        if not dry_run:
            atomic_write_text(store_file, json.dumps(document, ensure_ascii=False, indent=2) + "\n")
        files.append({"file": store_file.name, "records_changed": len(changes),
                      "changes": [{**changes[0], "value": changes[0]["value"]
                                   + " (the file is new: this node ran on the built-in store location)"}],
                      "conflicts": [], "written": not dry_run})
    files += _state_shipped_texts(root, "app_commands.json", shipped_commands, scheduler_lease_rule.state_placement,
                                  dry_run=dry_run, before_write=before_write)
    return files


#: The files the bot, the console and the operator's own commands change under their lock (``lib.file_lock``), in the order
#: ``telegram.updates`` takes two of them.
LOCKED_FILES = ("telegram_groups.json", "telegram_support_commands.json", "telegram_users.json")


def upgrade(request: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Every step, with the locks of :data:`LOCKED_FILES` held while it writes: a level given between a step's read and its write
    was put back to what the step had read."""
    root = shared_objects.data_root(request.get("data_dir") or None)
    with contextlib.ExitStack() as held:
        if request.get("dry_run", True) is False:
            for name in LOCKED_FILES:
                if (root / name).is_file():
                    held.enter_context(FileLock(root / name))
        return _upgrade(root, request)


def _upgrade(root: Path, request: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    dry_run = request.get("dry_run", True) is not False
    wanted = request.get("steps") or list(STEPS)
    unknown = [step for step in wanted if step not in STEPS]
    if unknown:
        raise ValueError(f"unknown step(s) {unknown}; the steps are {list(STEPS)}.")
    _refuse_unreadable(root)
    # A value the node states is moved to the shipped one only where a person named the step. A run of them all - every
    # deploy makes one - moved it whenever it equalled what an earlier version shipped, so whoever chose that very value
    # had it changed again each time.
    take = bool(request.get("steps"))

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_dir = root.parent / "runtime" / "config_upgrade" / stamp
    if sealed_tree.tree_from_env() is not None:
        # A sealed worker (2.0.0): runtime/ is the host's disk and a copy there would be clear configuration
        # left behind. Memory instead; the way back is deploy-code's tar of the sealed tree.
        backup_dir = root.parent / "runtime" / "sealed_open" / "config_upgrade" / stamp
    backed_up: list[str] = []

    def before_write(path: Path) -> None:
        # One copy per file per run, of the file as it was before THIS run touched it.
        if path.name in backed_up:
            return
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup_dir / path.name)
        backed_up.append(path.name)

    results: list[dict[str, Any]] = []
    for step in STEPS:
        if step not in wanted:
            continue
        if step == "reference-files":
            files = _reference_files(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "package-rename":
            files = _package_rename(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "field-names":
            if not dry_run:
                # Back up what the step is about to write, before it writes.
                _, plan = field_migration.standardize({"data_dir": str(root)})
                for item in plan["files"]:
                    if item["changes"] and not item["conflicts"]:
                        before_write(root / item["file"])
            _, data = field_migration.standardize({"data_dir": str(root), "dry_run": dry_run})
            files = data["files"]
        elif step == "restore-machine-ids":
            files = _restore_machine_ids(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "earlier-defaults":
            files = _earlier_defaults(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "telegram-active":
            files = _telegram_active(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "moved-commands":
            files = _moved_commands(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "console-apps":
            files = _console_apps(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "unread-report-keys":
            files = _unread_report_keys(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "retired-alerts":
            files = _retired_alerts(root, dry_run=dry_run, before_write=before_write)
        elif step == "one-place":
            files = _one_place(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "backup-level":
            files = _backup_level(root, dry_run=dry_run, before_write=before_write)
        elif step == "stated-integrity":
            files = _stated_integrity(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "retention-per-type":
            files = _retention_per_type(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "stated-ai-assist":
            files = _stated_ai_assist(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "stated-mcp-tools":
            files = _stated_mcp_tools(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "report-texts":
            files = _report_texts(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "menu-descriptions":
            files = _menu_descriptions(root, dry_run=dry_run, before_write=before_write)["files"]
        elif step == "sla-database-scope":
            files = _state_shipped_texts(root, "sla_policies.json", None, sla_scope.state_database_scope,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "sla-tiers":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "sla_policies.json",
                                         scaffold.packaged_default("data/sla_policies.json") or {},
                                         sla_tiers.state_tiers, dry_run=dry_run, before_write=before_write)
        elif step == "store-reads":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "metric_definitions.json", scaffold.packaged_catalogue(),
                                         store_reads_upgrade.state_store_reads, dry_run=dry_run,
                                         before_write=before_write)
        elif step == "metric-inputs":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "metric_definitions.json", scaffold.packaged_catalogue(),
                                         metric_inputs_upgrade.state_metric_inputs, dry_run=dry_run,
                                         before_write=before_write)
            files += _state_shipped_texts(root, "db_instances.json", None, metric_inputs_upgrade.state_replica_counts,
                                          dry_run=dry_run, before_write=before_write)
        elif step == "smb-entries":
            files = _smb_entries(root)
        elif step == "instance-facts":
            files = _instance_facts(root, dry_run=dry_run, before_write=before_write)
        elif step == "reports-async":
            files = _state_shipped_texts(root, "app_commands.json", None,
                                         functools.partial(earlier_defaults.state_reports_async, take=take),
                                         dry_run=dry_run, before_write=before_write)
        elif step == "metrics-beside":
            files = _state_shipped_texts(root, "app_commands.json", None,
                                         functools.partial(earlier_defaults.state_metrics_beside, take=take),
                                         dry_run=dry_run, before_write=before_write)
        elif step == "job-runs-archive":
            files = _state_shipped_texts(root, "store_config.json", None, earlier_defaults.state_job_runs_archive,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "metric-results-archive":
            files = _state_shipped_texts(root, "store_config.json", None, earlier_defaults.state_metric_results_archive,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "batch-workers":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "metric_definitions.json", scaffold.packaged_catalogue(),
                                         earlier_defaults.state_batch_workers,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "table-file-limit":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "telegram_support_commands.json",
                                         scaffold.packaged_default("data/telegram_support_commands.json") or {},
                                         earlier_defaults.state_table_file_limit,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "metric-history-limit":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "telegram_support_commands.json",
                                         scaffold.packaged_default("data/telegram_support_commands.json") or {},
                                         earlier_defaults.state_metric_history_limit,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "store-admin-only":
            files = _state_shipped_texts(root, "telegram_support_commands.json", {},
                                         lambda document, _shipped: earlier_defaults.state_store_admin_only(document),
                                         dry_run=dry_run, before_write=before_write)
        elif step == "pending-level-limit":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "telegram_config.json", scaffold.TELEGRAM_CONFIG,
                                         earlier_defaults.state_pending_level_limit,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "service-leave":
            files = _state_shipped_texts(root, "store_config.json", {},
                                         lambda document, _shipped: earlier_defaults.state_service_leave(document),
                                         dry_run=dry_run, before_write=before_write)
        elif step == "refused-logins":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "metric_definitions.json", scaffold.packaged_catalogue(),
                                         earlier_defaults.state_refused_login_sign_ins,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "held-runs":
            from dbabrain.lib import scheduler_lease

            files = _state_shipped_texts(root, "store_config.json", {}, scheduler_lease.state_held_runs_again,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "stored-result":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "sql_targets.json", scaffold.EMPTY_SQL_TARGETS, _state_stored_result,
                                         dry_run=dry_run, before_write=before_write)
        elif step == "console-levels":
            files = _state_shipped_texts(root, CONSOLE_FILE, {}, lambda document, _shipped: earlier_defaults.state_console_levels(document),
                                         dry_run=dry_run, before_write=before_write)
        elif step == "backup-evidence":
            from dbabrain.common import scaffold

            files = _state_shipped_texts(root, "backup_policy.json",
                                         scaffold.packaged_default("data/backup_policy.json") or {},
                                         backup_evidence_upgrade.state_policy, dry_run=dry_run,
                                         before_write=before_write)
            files += _state_shipped_texts(root, "restore_drill_policy.json",
                                          scaffold.packaged_default("data/restore_drill_policy.json") or {},
                                          backup_evidence_upgrade.state_drill_policy, dry_run=dry_run,
                                          before_write=before_write)
            files += _state_shipped_texts(root, "reports_config.json", None, backup_evidence_upgrade.drop_exempt_list,
                                          dry_run=dry_run, before_write=before_write)
            files += _state_shipped_texts(root, "metric_definitions.json", scaffold.packaged_catalogue(),
                                          functools.partial(backup_evidence_upgrade.state_metrics, take=take), dry_run=dry_run,
                                          before_write=before_write)
        elif step == "scheduler-lease":
            files = _scheduler_lease(root, dry_run=dry_run, before_write=before_write)
        elif step == "notify-warning":
            files = _notify_warning(root, dry_run=dry_run, before_write=before_write)
        elif step == "stated-sql-target-login":
            files = _stated_sql_target_login(root, dry_run=dry_run, before_write=before_write)
        else:
            files = _inventory_into_reports(root, dry_run=dry_run, before_write=before_write)["files"]
        results.append({
            "step": step, "files": [item for item in files if item["changes"] or item["conflicts"] or item.get("offers")],
            "records_changed": sum(item["records_changed"] for item in files),
            "conflicts": sum(len(item["conflicts"]) for item in files)})

    records = sum(item["records_changed"] for item in results)
    conflicts = sum(item["conflicts"] for item in results)
    # The checks read the node's own reference. While that is still an older version's copy - a
    # plan, or a run without the reference-files step - their answer would be about the version
    # being left, so they wait for it.
    stale_reference = any(
        (root / name).is_file() and (PACKAGED_CATALOGUE / name).is_file()
        and not _same_reference(root / name, PACKAGED_CATALOGUE / name)
        for name in REFERENCE_FILES)
    checks: dict[str, Any] = {"check_objects": None, "check_references": None}
    if not stale_reference:
        objects = shared_objects.check_data_dir(root)
        references = config_references.check(root)
        checks = {
            "check_objects": {"violations": len(objects["violations"]),
                              "deprecated": len(objects["deprecated"])},
            "check_references": {"dangling": len(references["dangling"]),
                                 "dangling_values": [f"{item['where']} -> {item['value']}"
                                                     for item in references["dangling"]]},
        }
    verb = "would change" if dry_run else "changed"
    message = (f"{verb} {records} record(s)"
               + _conflicts_said(results, dry_run=dry_run) + _offers_said(results)
               + (f"; backup in {backup_dir}" if backed_up else "")
               + ("; dry run, nothing written - pass dry_run false to write" if dry_run else ""))
    if stale_reference:
        message += (". check-objects / check-references not run: this node's reference files are "
                    "an older version's - the reference-files step replaces them")
    else:
        message += (f". check-objects: {checks['check_objects']['violations']} violation(s), "
                    f"{checks['check_objects']['deprecated']} deprecated; check-references: "
                    f"{checks['check_references']['dangling']} dangling")
    return message, {"dry_run": dry_run, "data_dir": str(root), "steps": results,
                     "records_changed": records, "conflicts": conflicts,
                     "backup_dir": str(backup_dir) if backed_up else None,
                     "backed_up": backed_up, **checks}
