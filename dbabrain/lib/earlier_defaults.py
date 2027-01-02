"""The defaults 0.29.0 renamed, and the records that had been running on them.

A default the code supplies is configuration nobody wrote down. A SQL Server backup job that names
no certificate has been encrypting with the certificate of the earlier default name since its first
run, and a restore of that backup imports that one: the name is that node's, as much as if its
file said so. 0.29.0 gives the default the tool's own name (*what belongs to configuration is not
changed; what belongs to the code is*) - so before it does, the value each such record has been
running on is **written into the record**. From then on the code's default decides only for a
record made after the upgrade, and no record that existed changes what it does.

Measured on the estate's own file the day this was written: 9 of 12 SQL Server backup entries and
all 3 script-driven SQL Server restores named no certificate. Renaming the default alone would
have had the next backup look for a certificate the server does not hold, create it, and encrypt
with a key no restore target has.

The file that marks a restore's staging folder is the second such default. The folder on the
target host carries the marker the first copy into it wrote, and retention prunes every staged
file and never the marker - so between two runs the folder holds the marker alone. Under a default
of another name the next copy met one unknown file and nothing that is at the source, and refused
the folder as somebody else's. Each entry that stages is told the name its folder carries.

``upgrade-config``'s step ``earlier-defaults`` runs these rules; they are here, pure, so the step
and its tests read one list. The earlier value is written in this file because stating it is the
whole job - the guard that holds the tree to one name allows the file for that, as it allows the
rename rules.
"""
from __future__ import annotations

import copy
from typing import Any

from dbabrain.lib import scheduler_lease


#: The certificate a SQL Server backup was encrypted with, and a restore imported, when a record
#: named none - until 0.29.0.
EARLIER_BACKUP_CERT_NAME = "db_ops_backup_cert"
#: Where a backup job and a script-driven restore state the certificate: their ``env``.
CERT_ENV = "BACKUP_CERT_NAME"
#: The file a copy left in a restore's staging folder to say the folder is this tool's - until
#: 0.29.0. The folders on the hosts carry it, and a folder retention has emptied down to its
#: marker holds nothing else the copy could know it by.
EARLIER_STAGING_MARKER = ".dbops-staging"
#: Where a lab database's instance folder and its backup mount were put on a host: the two folders
#: the code held as constants until 0.29.0, and holds no longer - a node states its own
#: (sre_config.json, sre.docker_db). Nothing reads the compose_path a lab's record carries: a move
#: and a forced re-create find the lab under the folder and its name.
EARLIER_CONTAINERS_DIR = "/opt/db_ops/containers"
EARLIER_BACKUP_MOUNT = "/opt/db_ops/backup"


def _sqlserver(record: dict[str, Any]) -> bool:
    return str(record.get("db_type") or "").strip().lower() == "sqlserver"


def _state_env(holder: dict[str, Any], where: str, changes: list[dict[str, str]]) -> None:
    """Write the earlier name into ``holder['env']`` when it names no certificate."""
    env = holder.get("env")
    if env is None:
        env = {}
    if not isinstance(env, dict):
        return                      # not an object: the loader's finding, by name - not this step's
    if str(env.get(CERT_ENV) or "").strip():
        return
    env[CERT_ENV] = EARLIER_BACKUP_CERT_NAME
    holder["env"] = env
    changes.append({"where": where, "field": f"env.{CERT_ENV}", "value": EARLIER_BACKUP_CERT_NAME})


def _state_source(holder: dict[str, Any], where: str, changes: list[dict[str, str]]) -> None:
    """Write the earlier name into ``holder['source']['backup_certificate']`` when it has none."""
    source = holder.get("source")
    certificate = source.get("backup_certificate") if isinstance(source, dict) else None
    if not isinstance(certificate, dict) or not certificate:
        return                      # no such block: the certificate comes another way
    if str(certificate.get("name") or "").strip():
        return
    source["backup_certificate"] = {"name": EARLIER_BACKUP_CERT_NAME,
                                    **{key: value for key, value in certificate.items() if key != "name"}}
    changes.append({"where": where, "field": "source.backup_certificate.name",
                    "value": EARLIER_BACKUP_CERT_NAME})


def state_backup_certificate(document: Any) -> list[dict[str, str]]:
    """State the earlier certificate name in every record of a ``restore_config.json`` document
    that has been leaving it to the default. The document is changed in place; the changes made
    are returned, one per record and field. A record that states a name keeps it, whatever it is.

    Three kinds of record took the default: every job of a SQL Server **backup** entry (its ``env``
    reaches the script, whose own default it was), a **script-driven** SQL Server restore (its
    ``env``), and a **share-driven** restore whose ``source.backup_certificate`` gave a passphrase
    and no name. An entry that is switched off is stated too: it ran on the default when it ran,
    and it may be switched on again.
    """
    block = document.get("backup_restore", document) if isinstance(document, dict) else None
    if not isinstance(block, dict):
        return []
    changes: list[dict[str, str]] = []
    for entry in block.get("backups") or []:
        if not isinstance(entry, dict) or not _sqlserver(entry):
            continue
        label = str(entry.get("backup_id") or "?")
        for job in entry.get("jobs") or []:
            if isinstance(job, dict):
                _state_env(job, f"backups[{label}].jobs[{job.get('job') or '?'}]", changes)
    _state_source(block, "backup_restore", changes)
    for entry in block.get("restores") or []:
        if not isinstance(entry, dict):
            continue
        label = f"restores[{entry.get('restore_id') or '?'}]"
        if entry.get("script"):
            if _sqlserver(entry):
                _state_env(entry, label, changes)
        else:
            _state_source(entry, label, changes)
    return changes


def state_staging_marker(document: Any) -> list[dict[str, str]]:
    """State the earlier marker name in every restore entry of a ``restore_config.json`` document
    that stages on its target (``target_backup_dir``) and names no marker. Changed in place; the
    changes made are returned.

    The staging folder on the target host was marked by the copy that first used it, and it is
    that file - not anything in this node's configuration - that the next copy and the next prune
    look for. An entry added after the upgrade states nothing and marks its own new folder with the
    new name. An entry that names a marker keeps it.
    """
    block = document.get("backup_restore", document) if isinstance(document, dict) else None
    if not isinstance(block, dict):
        return []
    changes: list[dict[str, str]] = []
    for entry in block.get("restores") or []:
        if not isinstance(entry, dict) or not entry.get("script"):
            continue
        if not str(entry.get("target_backup_dir") or "").strip():
            continue                # it stages nowhere: the engine reads the source's own folder
        if str(entry.get("staging_marker") or "").strip():
            continue
        entry["staging_marker"] = EARLIER_STAGING_MARKER
        changes.append({"where": f"restores[{entry.get('restore_id') or '?'}]",
                        "field": "staging_marker", "value": EARLIER_STAGING_MARKER})
    return changes


def state_run_as(document: Any) -> list[dict[str, str]]:
    """``cmd_access.run_as`` at ``login`` in every ``db_instances.json`` record that reaches a host and does not say as whom it is
    read (2.10.0): the account that signs in, as before the field. A shipped word would have had root read a host nobody asked."""
    changes = []
    for item in (document.get("db_instances") or []) if isinstance(document, dict) else []:
        access = item.get("cmd_access") if isinstance(item, dict) else None
        if not isinstance(access, dict) or not access.get("method") or access["method"] == "local" or access.get("run_as"):
            continue
        access["run_as"] = "login"
        changes.append({"where": f"db_instances[{item.get('server_id')}].cmd_access", "field": "run_as",
                        "value": "login - the account that signs in, as until now"})
    return changes


def state_lab_folders(sre_config: Any) -> list[dict[str, str]]:
    """State the two lab folders in a ``sre_config.json`` document - ``sre.docker_db`` - where it
    states none. Changed in place; the changes made are returned.

    Until 0.29.0 the folders were constants in the code, so every node ran on them whether or not
    it had built a lab yet. The code holds no folder any more (*a field, so the code hard-codes
    nothing and falls back to nothing*), and a lab command that finds none stated is refused - so
    the node is told the two it has been using. A folder it already states is kept, whatever it
    is.
    """
    if not isinstance(sre_config, dict):
        return []
    settings = sre_config.get("sre")
    if settings is None:
        settings = sre_config["sre"] = {}
    if not isinstance(settings, dict):
        return []
    block = settings.get("docker_db")
    if block is None:
        block = settings["docker_db"] = {}
    if not isinstance(block, dict):
        return []
    changes: list[dict[str, str]] = []
    for field, value in (("containers_dir", EARLIER_CONTAINERS_DIR), ("backup_mount", EARLIER_BACKUP_MOUNT)):
        if not str(block.get(field) or "").strip():
            block[field] = value
            changes.append({"where": "sre.docker_db", "field": field, "value": value})
    return changes


#: The fields of an ``app_commands.json`` record, in the order the shipped files write them. Every
#: one is required since 0.30.0 (*in app_commands every field is required*).
APP_COMMAND_FIELDS = (
    "node_role",
    "sort_order",
    "app_command_id",
    "app_code",
    "app_name",
    "display_name",
    "log_scope",
    "working_dir",
    "command_text",
    "active",
    "run_mode",
    "max_parallel",
    # Where the command runs on an estate of two nodes. Not stated here: no daemon before the
    # lease gave them a value - `upgrade-config`'s scheduler-lease step writes them (lib.scheduler_lease).
    "on_standby",
    "beside_another_node",
    "time_window",
    "note",
)


def state_app_commands(document: Any) -> list[dict[str, str]]:
    """Write into each app command the value the daemon has been giving each field it left out.

    The same rule as the rest of this file: a field the loader (``jobs.daemon.load_app_commands``,
    ``lib.run_mode.parse``) filled in is written down with that value, so making the field required
    changes nothing the node does. ``sort_order`` the loader never read: the record's place in the
    file is the order it was listed in. A missing ``note`` is an empty one - the reason for a schedule
    is not something an upgrade can know.

    Three fields the loader never filled are left missing, and the configuration check names them:
    ``app_command_id`` and ``log_scope`` (it refuses a record without them) and ``time_window``,
    whose ``repeat_interval`` it has no value for.
    """
    records = document.get("app_commands") if isinstance(document, dict) else None
    if not isinstance(records, list):
        return []
    changes: list[dict[str, str]] = []
    for position, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            continue
        command_id = record.get("app_command_id")
        mode = str(record.get("run_mode") or "sync").strip().lower()
        loader_values = {
            "node_role": "all",
            "sort_order": position,
            "app_code": command_id,
            "app_name": record.get("app_code") or command_id,
            "display_name": record.get("command_name") or record.get("app_name") or command_id,
            "working_dir": "",
            "command_text": "",
            "active": True,
            "run_mode": "sync",
            "max_parallel": 4 if mode == "async" else 1,
            "note": "",
        }
        stated = False
        for field, value in loader_values.items():
            if field in record or value is None:
                continue
            record[field] = value
            stated = True
            changes.append({"where": f"app_commands[{command_id or position}]", "field": field,
                            "value": str(value)})
        if stated:
            # The order the shipped files use, so a node's file reads like the one it came from.
            ordered = {field: record[field] for field in APP_COMMAND_FIELDS if field in record}
            ordered.update({field: value for field, value in record.items() if field not in ordered})
            record.clear()
            record.update(ordered)
    return changes


#: 2.2: the reports app as it ships now, and the shape every node was given before.
REPORTS_APP = "APP-REPORTS-CREATE"
REPORTS_RUN_MODE = ("async", 3)
REPORTS_RUN_MODE_BEFORE = ("sync", 1)


def state_reports_async(document: Any, _shipped: Any = None, *, take: bool) -> list[dict[str, Any]]:
    """Bring a node's ``APP-REPORTS-CREATE`` from ``sync`` / 1 to ``async`` / 3 (2.2).

    A sync pass evaluated the reports in turn, and while it built the inventory pages (~20 minutes) no alert due
    every 3 minutes was looked at. Since 2.2 a pass claims each report, so the daemon may start passes side by
    side. Only the shape every node was shipped is moved, and only with ``take``: ``sync`` / 1 may be what a person chose, so
    a run nobody asked for it offers the other one and writes nothing. A node with another mode keeps it."""
    records = document.get("app_commands") if isinstance(document, dict) else document
    if not isinstance(records, list):
        return []
    changes: list[dict[str, str]] = []
    for record in records:
        if not isinstance(record, dict) or record.get("app_command_id") != REPORTS_APP:
            continue
        mode = str(record.get("run_mode") or "sync").strip().lower()
        if (mode, record.get("max_parallel", 1)) != REPORTS_RUN_MODE_BEFORE:
            continue
        said = {"where": f"app_commands[{REPORTS_APP}]", "field": "run_mode",
                "value": f"{REPORTS_RUN_MODE[0]}, max_parallel {REPORTS_RUN_MODE[1]}"}
        if not take:
            changes.append({**said, "stated": f"{mode}, max_parallel {REPORTS_RUN_MODE_BEFORE[1]}", "offered": True})
            continue
        record["run_mode"], record["max_parallel"] = REPORTS_RUN_MODE
        changes.append(said)
    return changes


#: The metric passes: since 2.10 a pass of one node sees what a pass of the other is collecting (db.batch_claims).
METRICS_APP = "APP-METRICS"


def state_metrics_beside(document: Any, _shipped: Any = None, *, take: bool) -> list[dict[str, Any]]:
    """``APP-METRICS`` may start beside a run of the other node (2.10): ``beside_another_node`` from ``false`` to ``true``.

    Until 2.10 a batch was claimed by a file on its own node, so ``false`` was the one safe value, and at a hand-over no metric
    pass started before the old node's last one had ended. Only with ``take``: it is right once **both** nodes run 2.10 or later -
    a node before it makes no claim the other one sees - and nothing here can read the other node's version."""
    records = document.get("app_commands") if isinstance(document, dict) else document
    changes: list[dict[str, Any]] = []
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, dict) or record.get("app_command_id") != METRICS_APP or record.get("beside_another_node") is not False:
            continue
        said: dict[str, Any] = {"where": f"app_commands[{METRICS_APP}]", "field": "beside_another_node",
                                "value": "true - on two nodes, once both run 2.10 or later"}
        if not take:
            changes.append({**said, "stated": "false", "offered": True})
            continue
        record["beside_another_node"] = True
        changes.append(said)
    return changes


#: Before 2.3: how old a job_runs row was before the daemon moved it to job_runs_history - the
#: constant ``JOB_RUNS_RETENTION_DAYS = 15`` in jobs/daemon.py until it became the store's field.
JOB_RUNS_ARCHIVE_BEFORE_SECONDS = 15 * 86400

#: The ``store_config.json`` field that states it - read by ``lib.config``, which imports the name from here: this
#: module imports nothing that reads the config, and is imported by modules the ``common`` layer may use.
JOB_RUNS_ARCHIVE_FIELD = "job_runs_archive_after_seconds"


def state_job_runs_archive(document: Any, _shipped: Any = None) -> list[dict[str, str]]:
    """Write into a ``store_config.json`` the move age its daemon ran on before 2.3: 1296000 s (15 days).

    Since 2.3 nothing moves a ``job_runs`` row without the field; a node upgraded with this step goes on exactly as
    before, and says so in the answer. A node that states its own value keeps it."""
    if not isinstance(document, dict) or JOB_RUNS_ARCHIVE_FIELD in document:
        return []
    document[JOB_RUNS_ARCHIVE_FIELD] = JOB_RUNS_ARCHIVE_BEFORE_SECONDS
    return [{"where": "store_config.json", "field": JOB_RUNS_ARCHIVE_FIELD,
             "value": f"{JOB_RUNS_ARCHIVE_BEFORE_SECONDS} (15 days - the move age this node ran on before 2.3)"}]


#: Before 2.9: how old a metric sample was before a collect pass moved it to metric_results_archive - the default of
#: ``metrics collect --archive-days``, 30, until it became the store's field.
METRIC_RESULTS_ARCHIVE_BEFORE_SECONDS = 30 * 86400
METRIC_RESULTS_ARCHIVE_FIELD = "metric_results_archive_after_seconds"


def state_metric_results_archive(document: Any, _shipped: Any = None) -> list[dict[str, str]]:
    """Write into a ``store_config.json`` the move age its collections ran on before 2.9: 2592000 s (30 days).

    Since 2.9 a pass moves nothing without the field. A node that states its own value keeps it."""
    if not isinstance(document, dict) or METRIC_RESULTS_ARCHIVE_FIELD in document:
        return []
    document[METRIC_RESULTS_ARCHIVE_FIELD] = METRIC_RESULTS_ARCHIVE_BEFORE_SECONDS
    return [{"where": "store_config.json", "field": METRIC_RESULTS_ARCHIVE_FIELD,
             "value": f"{METRIC_RESULTS_ARCHIVE_BEFORE_SECONDS} (30 days - the move age this node ran on before 2.9)"}]


#: The ``metric-batch`` processes a collect pass keeps since 2.7, and how long the process that keeps them goes on
#: from pass to pass since 2.8: the four ``collection`` fields ``metrics.definitions.load_batch_workers`` reads, none
#: of which has a default in code.
BATCH_WORKERS_FIELD = "batch_workers"
#: The three the shipped catalog's value is written for: nothing a node ran on says them.
BATCH_WORKER_SHIPPED_FIELDS = {
    "batch_worker_max_batches": "batches one kept process serves before it is ended",
    "batch_worker_leave_seconds": "seconds a kept process that was asked to leave, or was ended, is waited for",
    "collect_process_seconds": "seconds one collect process goes on from pass to pass",
}
#: How many batches a pass ran at once where its node states no ``collection.max_parallel_servers``: one - a
#: serial pass (``metrics.definitions.load_max_parallel_servers``). Not a setting: the earlier behaviour, written
#: into the node's file once so that it is stated there, and the node's to change, from then on.
SERIAL_PASS = 1


def state_batch_workers(document: Any, shipped: Any) -> list[dict[str, str]]:
    """Write into a ``metric_definitions.json`` the processes its collect pass keeps.

    Until then a pass started a process for every batch and ran ``collection.max_parallel_servers`` of them at
    once. ``batch_workers`` is written as that same number - the serial pass's one where the file states none -
    so a pass is exactly as wide after the upgrade as before it. How many batches a kept process serves and how
    long it is waited for on its way out are numbers no node ran on: they are written **as the shipped catalog
    states them** (``shipped``), so no number of them is in code - a shipped catalog that states none is a
    broken build and is said, never filled in. A node that states its own value of any keeps it. A
    ``collection`` that is not an object is left alone: the file's reader refuses it, and a number is not
    written into something unread."""
    if not isinstance(document, dict):
        return []
    collection = document.get("collection")
    if collection is None:
        collection = document["collection"] = {}
    if not isinstance(collection, dict):
        return []
    changes: list[dict[str, str]] = []
    if BATCH_WORKERS_FIELD not in collection:
        ran = collection.get("max_parallel_servers")
        stated = isinstance(ran, int) and not isinstance(ran, bool) and ran >= 1
        collection[BATCH_WORKERS_FIELD] = ran if stated else SERIAL_PASS
        changes.append({
            "where": "collection", "field": BATCH_WORKERS_FIELD,
            "value": (f"{ran} (its max_parallel_servers - as many processes as this node's pass ran batches at once)"
                      if stated else
                      f"{SERIAL_PASS} (no max_parallel_servers stated - the serial pass this node ran)")})
    wanted = [name for name in BATCH_WORKER_SHIPPED_FIELDS if name not in collection]
    if wanted:
        stated_by_shipped = shipped.get("collection") if isinstance(shipped, dict) else None
        stated_by_shipped = stated_by_shipped if isinstance(stated_by_shipped, dict) else {}
        absent = [name for name in wanted if stated_by_shipped.get(name) is None]
        if absent:
            raise ValueError(
                f"the shipped metric_definitions.json states no collection.{' or collection.'.join(absent)}, "
                "so there is no value to write into this node's file and none is made up - this build is "
                "broken. Nothing was written.")
        for name in wanted:
            collection[name] = stated_by_shipped[name]
            changes.append({"where": "collection", "field": name,
                            "value": f"{stated_by_shipped[name]} ({BATCH_WORKER_SHIPPED_FIELDS[name]} - as the "
                                     "shipped catalog states it)"})
    return changes


#: How many sign-ins a server may refuse before its login is left alone (2.10, ``metrics.refused_logins``).
REFUSED_LOGIN_FIELD = "refused_login_sign_ins"


def state_refused_login_sign_ins(document: Any, shipped: Any) -> list[dict[str, str]]:
    """Write ``collection.refused_login_sign_ins`` into a ``metric_definitions.json`` that leaves it out, as the shipped catalog
    states it (``upgrade-config`` step ``refused-logins``). Until 2.10 a refused password was offered again every half minute."""
    collection = document.get("collection") if isinstance(document, dict) else None
    ours = shipped.get("collection") if isinstance(shipped, dict) else None
    if not isinstance(collection, dict) or REFUSED_LOGIN_FIELD in collection or not (ours or {}).get(REFUSED_LOGIN_FIELD):
        return []
    collection[REFUSED_LOGIN_FIELD] = ours[REFUSED_LOGIN_FIELD]
    return [{"where": "collection", "field": REFUSED_LOGIN_FIELD,
             "value": f"{ours[REFUSED_LOGIN_FIELD]} - after so many sign-ins a server refused, the metrics leave that login alone until another password or "
                      "name is stored for it, so that the account is not locked; leave the field out and it is offered at every pass"}]


#: What a file sent to the bot to be made a table may come to when it is read, and the commands that read one.
TABLE_FILE_LIMIT_FIELD, TABLE_FILE_ACTION = "max_unpacked_mb", "create_table_from_xlsx"


def state_table_file_limit(document: Any, shipped: Any) -> list[dict[str, str]]:
    """Write ``max_unpacked_mb`` into the ``action_config`` of each command of a ``telegram_support_commands.json`` that
    loads a file into a table and states none (``upgrade-config`` step ``table-file-limit``).

    Until then nothing asked what a file unpacks to, so there is no number the node ran on: the value is the shipped
    command's, and a shipped file that states none is a broken build and is said, never filled in. A node's own value stays.
    """
    def readers(of: Any) -> list[tuple[int, dict[str, Any]]]:
        records = of.get("telegram_support_commands") if isinstance(of, dict) else None
        return [(index, record) for index, record in enumerate(records if isinstance(records, list) else [])
                if isinstance(record, dict) and record.get("action_type") == TABLE_FILE_ACTION
                and isinstance(record.get("action_config") or {}, dict)]

    unstated = [(index, record) for index, record in readers(document)
                if TABLE_FILE_LIMIT_FIELD not in (record.get("action_config") or {})]
    if not unstated:
        return []
    limits = [record["action_config"][TABLE_FILE_LIMIT_FIELD] for _index, record in readers(shipped)
              if (record.get("action_config") or {}).get(TABLE_FILE_LIMIT_FIELD) is not None]
    if not limits:
        raise ValueError(
            f"the shipped telegram_support_commands.json states no {TABLE_FILE_LIMIT_FIELD} on its {TABLE_FILE_ACTION} "
            "command, so there is no value to write into this node's file and none is made up - this build is broken. "
            "Nothing was written.")
    changes: list[dict[str, str]] = []
    for index, record in unstated:
        record["action_config"] = {**(record.get("action_config") or {}), TABLE_FILE_LIMIT_FIELD: limits[0]}
        changes.append({"where": f"telegram_support_commands[{index}].action_config", "field": TABLE_FILE_LIMIT_FIELD,
                        "value": f"{limits[0]} (/{str(record.get('command_text') or '').lstrip('/')}: the megabytes a file may "
                                 "come to when it is read - as the shipped command states it)"})
    return changes


#: What the bot command that reports a metric's history states since 2.11, beside the ``maximum`` of its ``hours``: how it runs in
#: the background. A command that says how it runs, either way, is the node's own.
_HISTORY_COMMAND = "metric-history-report"
_HISTORY_RUN_FIELDS = ("background", "detached", "startup_grace_seconds", "timeout_seconds", "success_output_contains", "timeout_text")


def state_metric_history_limit(document: Any, shipped: Any) -> list[dict[str, str]]:
    """Give the bot's metric history command the largest number of hours a chat may ask for, and its run in the background
    (``upgrade-config`` step ``metric-history-limit``). The values are the shipped command's; what the node states stays."""
    def commands(of: Any) -> list[tuple[int, dict[str, Any]]]:
        records = of.get("telegram_support_commands") if isinstance(of, dict) else None
        return [(index, record["action_config"]) for index, record in enumerate(records if isinstance(records, list) else [])
                if isinstance(record, dict) and isinstance(record.get("action_config"), dict)
                and _HISTORY_COMMAND in (record["action_config"].get("command_argv") or [])]

    def hours(config: dict[str, Any]) -> dict[str, Any]:
        return next((item for item in config.get("parameters") or [] if isinstance(item, dict) and item.get("name") == "hours"), {})

    ours = next((config for _index, config in commands(shipped)), None)
    changes: list[dict[str, str]] = []
    for index, config in commands(document):
        asked, runs = hours(config), not ({"background", "detached"} & set(config))
        if (not asked or "maximum" in asked) and not runs:
            continue
        if ours is None or hours(ours).get("maximum") is None:
            raise ValueError(f"the shipped telegram_support_commands.json has no {_HISTORY_COMMAND} command with a maximum on its hours, so there is "
                             "no value to write into this node's file and none is made up - this build is broken. Nothing was written.")
        where = f"telegram_support_commands[{index}].action_config"
        if asked and "maximum" not in asked:
            asked["maximum"] = hours(ours)["maximum"]
            changes.append({"where": f"{where}.parameters[hours]", "field": "maximum",
                            "value": f"{asked['maximum']} (the most hours a chat may ask for, as the shipped command states it)"})
        if runs:
            added = {field: ours[field] for field in _HISTORY_RUN_FIELDS if field in ours and field not in config}
            config.update(added)
            changes.append({"where": where, "field": "background", "value": "true (as the shipped command runs: beside the bot, not in its pass)"})
    return changes


#: How long a level given to a Telegram username waits for its owner to write.
PENDING_LEVEL_FIELD = "pending_level_seconds"


def state_pending_level_limit(document: Any, shipped: Any) -> list[dict[str, str]]:
    """Write ``pending_level_seconds`` into a ``telegram_config.json`` that states none (``upgrade-config`` step
    ``pending-level-limit``).

    Until then such a level waited without an end, so there is no number the node ran on: the value is the shipped file's,
    and a shipped file that states none is a broken build and is said, never filled in. A node's own value stays."""
    if not isinstance(document, dict) or PENDING_LEVEL_FIELD in document:
        return []
    seconds = shipped.get(PENDING_LEVEL_FIELD) if isinstance(shipped, dict) else None
    if seconds is None:
        raise ValueError(f"the shipped telegram_config.json states no {PENDING_LEVEL_FIELD}, so there is no value to write into "
                         "this node's file and none is made up - this build is broken. Nothing was written.")
    document[PENDING_LEVEL_FIELD] = seconds
    return [{"where": "telegram_config.json", "field": PENDING_LEVEL_FIELD,
             "value": f"{seconds} (how long a level given to a username waits for its owner - as the shipped file states it)"}]


#: The notify rule a warning goes by since 2026-12-18, and the one it went by before - ``lib.notify``'s
#: ``WARNING_RULE`` / ``WARNING_RAN_ON``, spelled here so the upgrade imports nothing that reads the node.
NOTIFY_WARNING_RULE, NOTIFY_WARNING_RAN_ON = "alert_on_warning", "alert_on_error"


def state_warning_rules(document: Any, *, where: str = "") -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Write ``alert_on_warning`` into every ``notify`` object of ``document`` that states none - a copy of that
    object's own ``alert_on_error``, the rule its warnings went by until 2026-12-18 (``upgrade-config`` step
    ``notify-warning``). ``(changes, conflicts)``, each item ``{where, field, value}`` / ``{where, reason}``.

    In place. One whose ``alert_on_error`` is absent has nothing it ran on to copy: a conflict, named and left
    unwritten - never a rule chosen for it. Every ``notify`` key whose value is an object is one, at any depth:
    the files that hold them (``restore_config.json``, ``sql_targets.json``) put them on backup jobs, backup
    entries, restore entries and SQL targets alike.
    Here and not in ``lib.notify``: that module reads the node's chat levels, and ``upgrade-config`` works from its
    request alone (rules R09) - the suite holds the two names to its."""
    changes: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    if isinstance(document, list):
        for index, item in enumerate(document):
            found = state_warning_rules(item, where=f"{where}[{index}]")
            changes += found[0]
            conflicts += found[1]
        return changes, conflicts
    if not isinstance(document, dict):
        return changes, conflicts
    for key, value in document.items():
        here = f"{where}.{key}" if where else str(key)
        if key == "notify" and isinstance(value, dict):
            if NOTIFY_WARNING_RULE in value:
                continue
            if NOTIFY_WARNING_RAN_ON not in value:
                conflicts.append({"where": here, "reason": f"states no {NOTIFY_WARNING_RULE} and no {NOTIFY_WARNING_RAN_ON} to copy "
                                                           f"- write {NOTIFY_WARNING_RULE} by hand"})
                continue
            # Placed before alert_on_error, the order the reference lists the three in.
            rules = {name: rule for name, rule in value.items() if name != NOTIFY_WARNING_RAN_ON}
            rules[NOTIFY_WARNING_RULE] = copy.deepcopy(value[NOTIFY_WARNING_RAN_ON])
            rules.update({name: rule for name, rule in value.items() if name not in rules})
            value.clear()
            value.update(rules)
            changes.append({"where": here, "field": NOTIFY_WARNING_RULE, "value": value[NOTIFY_WARNING_RULE]})
            continue
        found = state_warning_rules(value, where=here)
        changes += found[0]
        conflicts += found[1]
    return changes, conflicts


#: What the console asked where ``webhost_config.json`` stated no level, until 2.9: the code's own defaults then.
EARLIER_CONSOLE_LEVELS = {"min_level_view": 1, "min_level_edit": 50, "min_level_run": 50, "min_level_admin": 90}
#: Reading the configuration has its own level since 2.9; it took the one that edits it.
READ_CONFIG_LEVEL = "min_level_read_config"


def state_console_levels(document: Any) -> list[dict[str, str]]:
    """Write each level a ``webhost_config.json`` leaves out into its ``web`` block, at what the console ran on
    (``upgrade-config`` step ``console-levels``). Nobody gains or loses a right by it, and a level the file states stays."""
    if not isinstance(document, dict) or not isinstance(document.get("web", {}), dict):
        return []
    web = document.setdefault("web", {})
    ran_on = {**EARLIER_CONSOLE_LEVELS, READ_CONFIG_LEVEL: web.get("min_level_edit", EARLIER_CONSOLE_LEVELS["min_level_edit"])}
    missing = {name: level for name, level in ran_on.items() if name not in web}
    web.update(missing)
    return [{"where": "web", "field": name, "value": f"{level} (what the console ran on)"} for name, level in missing.items()]


#: What a daemon gave a process it stopped, between asking it and ending it, while the lease stated no number for a service.
SERVICE_LEAVE_SECONDS_UNTIL_2_8 = 5


def state_service_leave(document: Any) -> list[dict[str, str]]:
    """Write ``service_leave_seconds`` into the ``scheduler_lease`` block of a ``store_config.json`` that leaves it out
    (``upgrade-config`` step ``service-leave``), at what the daemon went by. A node with no block is the ``scheduler-lease``
    step's to write, whole; what a node states stays."""
    block = document.get(scheduler_lease.CONFIG_BLOCK) if isinstance(document, dict) else None
    if not isinstance(block, dict) or scheduler_lease.SERVICE_LEAVE_FIELD in block:
        return []
    block[scheduler_lease.SERVICE_LEAVE_FIELD] = SERVICE_LEAVE_SECONDS_UNTIL_2_8
    return [{"where": scheduler_lease.CONFIG_BLOCK, "field": scheduler_lease.SERVICE_LEAVE_FIELD,
             "value": f"{SERVICE_LEAVE_SECONDS_UNTIL_2_8} (what a daemon gave a process it stopped; the shipped file states "
                      f"{scheduler_lease.SHIPPED_SETTINGS[scheduler_lease.SERVICE_LEAVE_FIELD]}, as long as dbabrain.dev waits for an answer)"}]


#: The bot's actions that hand a server SQL, or a table, of the sender's own, and the field of their ``action_config`` that
#: says whether they are an admin's alone on the servers this node lives on.
FREE_SQL_ACTIONS = frozenset({"sql_to_xlsx", "create_table_from_xlsx"})
STORE_ADMIN_ONLY = "store_admin_only"


def state_store_admin_only(document: Any) -> list[dict[str, str]]:
    """Write ``store_admin_only`` true into the ``action_config`` of each command of a ``telegram_support_commands.json``
    that runs SQL of the sender's own and states neither (``upgrade-config`` step ``store-admin-only``): it is what the code
    held those commands to in 2.8, with nothing in the file saying so. What a node states stays."""
    records = document.get("telegram_support_commands") if isinstance(document, dict) else None
    changes: list[dict[str, str]] = []
    for index, record in enumerate(records if isinstance(records, list) else []):
        if not isinstance(record, dict) or record.get("action_type") not in FREE_SQL_ACTIONS \
                or not isinstance(record.get("action_config") or {}, dict) or STORE_ADMIN_ONLY in (record.get("action_config") or {}):
            continue
        record["action_config"] = {STORE_ADMIN_ONLY: True, **(record.get("action_config") or {})}
        changes.append({"where": f"telegram_support_commands[{index}].action_config", "field": STORE_ADMIN_ONLY,
                        "value": f"true (/{str(record.get('command_text') or '').lstrip('/')}: as 2.8 held it)"})
    return changes
