from __future__ import annotations

from dbabrain.lib import errors as error_kinds
import json
import warnings
from pathlib import Path
from typing import Any, NamedTuple

from dbabrain.lib import data_sources
from dbabrain.lib import integrity, metric_status
from dbabrain.lib.earlier_defaults import REFUSED_LOGIN_FIELD
from dbabrain.lib.json_io import load_json_file
from dbabrain.lib.target_flags import OS_COLLECTOR_TYPE
from dbabrain.lib.time_window import parse_time_window_config
from dbabrain.metrics.models import MetricDefinition, MetricGrader, MetricVariant
from dbabrain.lib.paths import TOOL_ROOT  # noqa: F401 - one definition, see that module
from dbabrain.lib.paths import asset_dir, builtin_asset_root


DEFAULT_DEFINITIONS_PATH = TOOL_ROOT / "data" / "metric_definitions.json"
DEFAULT_SQL_DIR = asset_dir("metrics")
SUPPORTED_DB_TYPES = {"sqlserver", "oracle", "mysql", "postgresql", "postgres"}
MULTI_DB_TYPES = {"", "all", "multi", "*"}
REQUIRED_FIELDS = ("metric_code", "category", "default_importance", "active")
# The four collector transports:
#   sql    — database engines (sqlserver / oracle / mysql / postgresql / ...), per-engine SQL files
#   cmd    — OS metrics (Windows + Linux), per-platform script files run local/ssh/winrm
#   docker — per-container stats via the docker CLI (built-in collector; no script file)
#   k8s    — reserved for Kubernetes (scaffolded; collector not implemented yet)
#   store  — a Python file run on the node against earlier results of dbabrain's own store only
#            (``store_reads``): no host, no database (2.1.0)
SUPPORTED_COLLECTOR_TYPES = {"sql", OS_COLLECTOR_TYPE, "docker", "k8s", "store"}
# Collector types whose metrics are built into Python and carry no per-engine/platform script
# file or variant (the collector reads the target's own config, e.g. container_name).
BUILTIN_COLLECTOR_TYPES = {"docker", "k8s"}
SUPPORTED_PLATFORMS = {"windows", "linux"}
#: What a metric's ``target_env`` may name: the database facts a cmd collector can be handed. A
#: fixed list, so a catalogue cannot pass a script a field nobody reviewed - the credential sits on
#: the same target object.
TARGET_ENV_NAMES = ("DBABRAIN_DB_TYPE", "DBABRAIN_DB_PORT", "DBABRAIN_DB_CONTAINER")
# Statuses a metric may declare for a failed collection (connection_error_severity /
# execution_error_severity). The full result-status set on purpose: "OK"/"LOGGING" is how an
# operator says a failure of this particular check is expected and must not alert (a mounted
# standby refusing every connect), which is the same thing severity_map does per target.
# The stored statuses (dbabrain.lib.metric_status): a failed collection is stored as one of them.
SUPPORTED_ERROR_SEVERITIES = set(metric_status.RESULT_STATUSES)
# Missing => WARNING, the flat severity every collection failure used to get. A metric that
# omits the field keeps the old behavior instead of failing to load: a catalog that will not
# parse stops the whole estate's monitoring, which is worse than one metric alerting a level low.
DEFAULT_ERROR_SEVERITY = "WARNING"
#: A cmd variant's ``method`` (models.MetricVariant.method): the ways into a host that need their own
#: script. Only WMI does - its hosts have no PowerShell.
CMD_VARIANT_METHODS = frozenset({"wmi"})

SUPPORTED_EXTENSIONS = {
    "sql": {".sql"},
    "cmd": {".sh", ".ps1", ".bat", ".cmd", ".py", ".vbs"},
    "docker": {".sh", ".py"},
    "store": {".py"},
}

#: Every key a ``store_reads`` declaration states - all of them, no code default, as for every field that
#: decides what runs.
STORE_READS_KEYS = ("source", "metric_code", "target", "items", "fields", "reads", "max_age_seconds", "statuses")
#: The one key that is stated only where it is meant: a ``metric_results_by_day`` read's second metric.
STORE_READS_OR = "or_metric_code"
#: What a declaration reads. ``metric_results``: earlier results of a metric (2.1.0). ``backup_catalog``: the
#: backups dbabrain itself took and still holds - its run ended DONE and its file is on the server or its copy
#: verified on the repository (2.2.0: a collector reading the server's disk lost a FULL the offload had
#: moved to the repository and deleted at its source, and the page read "no FULL backup on record").
#: ``metric_results_by_day``: of a metric's results the newest read of each day, UTC, of the last ``reads`` days (2.11) - what a
#: trend of weeks is made of, where the reads of a day are 288 - and with it the node's ``capacity_policy.json``. Where
#: the target has no read of ``metric_code``, ``or_metric_code`` is read (a disk is read by its host, or where nobody may ask that, by
#: the engine). Such a metric runs on its own interval: it follows no single read.
STORE_READS_SOURCES = ("metric_results", "metric_results_by_day", "backup_catalog")
#: The most days a ``metric_results_by_day`` read hands over: they are the values of one variable of a process.
STORE_READS_MAX_DAYS = 31
#: ``same``: this target_id. ``same_server``: any target of this server_id - one machine, several entries
#: (an OS metric read under HOST, an instance metric under the instance). The catalog is kept by server_id:
#: a ``backup_catalog`` read is ``same_server``.
STORE_READS_TARGETS = ("same", "same_server")
#: A stored row's own columns a declaration may ask for; any other name is a ``key=value`` field of message.
STORE_READS_COLUMNS = ("metric_value", "metric_unit", "status")
#: What of a catalog backup a ``backup_catalog`` read may hand over (``db.backup_catalog.held_backup_reads``).
#: ``backup_run_id`` always travels: it is the id a row names in its ``source_ids``. A level groups what the
#: policy judges, not what was written: an Oracle ``full`` is an RMAN level 0 or an ``exp`` dump, and only the
#: first is a FULL a chain restores from - ``file_types`` is what the collector tells them apart by.
#: Where the backup's copy stands, four more, all of this run's files of this database: ``offload_state``
#: - ``verified`` only when every file is, else the worst of them (``failed``, ``quarantined``, ``expired``, ``pending``
#: - its offload still to end, neither failed nor verified), and null when its entry has no offload at all;
#: ``unverified_files`` - how many of them have no verified copy; ``offload_server_id`` - the repository; and, of the
#: database and level, ``newest_verified_at`` - the end of the newest backup whose every file is verified. The
#: oldest backup an entry offloads that still has no verified copy is handed beside the newest ``reads``.
STORE_READS_CATALOG_FIELDS = ("database_name", "level", "file_types", "backup_id", "started_at", "ended_at",
                              "offload_state", "unverified_files", "offload_server_id", "newest_verified_at")
#: A ``backup_catalog`` read's ``items`` are backup levels, and its ``statuses`` a run's.
STORE_READS_CATALOG_LEVELS = integrity.BACKUP_LEVELS
STORE_READS_CATALOG_STATUSES = integrity.BACKUP_RUN_STATUSES
_FIELD_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")
#: Every key a ``grader`` declaration states (2.1.0, R58) - all of them, no code default.
GRADER_KEYS = ("file", "node_reads", "reference_timeout_seconds")
#: What a grader may be handed of this node's own reading of the item: ``window`` - when ``metric-batch``
#: sent the item and had its answer, and around what (the statement alone, or a whole remote call);
#: ``reference`` - this node's offset from config.json ``clock.reference``, asked right after; ``display_zone``
#: - the zone dbabrain shows. A fixed list, like TARGET_ENV_NAMES: a catalog names what it reads, the engine
#: supplies only these.
GRADER_NODE_READS = ("window", "reference", "display_zone")
#: The collectors whose answer a grader may follow: a SQL statement, a script, and a docker metric's script -
#: which reads the container and cannot see what this node knows (2.2.0: POSTGRES_BACKUP_LAST_RESULT's base
#: backups that the offload moved to the repository, handed to its grader from the backup catalog). A store
#: metric is already a file on this node.
GRADED_COLLECTOR_TYPES = ("sql", "cmd", "docker")


def _parse_grader(raw: Any, metric_code: str, collector_type: str, sql_root: Path,
                  errors: list[str]) -> MetricGrader | None:
    """A metric's ``grader``: the Python file that grades its rows on this node, and what it is handed.

    Every key is stated: ``file`` (under ``collectors/``, a ``.py``), ``node_reads`` (from
    :data:`GRADER_NODE_READS`) and ``reference_timeout_seconds`` - a number when ``reference`` is read, ``null``
    when it is not. ``reference`` needs ``window``: an offset is applied to a moment.
    """
    if raw is None:
        return None
    where = f"{metric_code}.grader"
    if not isinstance(raw, dict):
        errors.append(f"{where} must be an object stating {', '.join(GRADER_KEYS)}.")
        return None
    unknown = sorted(str(key) for key in raw if str(key) not in GRADER_KEYS and not str(key).startswith("_"))
    missing = [key for key in GRADER_KEYS if key not in raw]
    if unknown:
        errors.append(f"{where}: unknown key(s) {', '.join(unknown)}; the keys are {', '.join(GRADER_KEYS)}.")
    if missing:
        errors.append(f"{where}: every key is stated - missing {', '.join(missing)}.")
    if unknown or missing:
        return None
    before = len(errors)
    if collector_type not in GRADED_COLLECTOR_TYPES:
        errors.append(f"{where} follows a {', '.join(GRADED_COLLECTOR_TYPES[:-1])} or {GRADED_COLLECTOR_TYPES[-1]} "
                      "collector; this one is "
                      f"{collector_type or '<missing>'}.")
    file = str(raw["file"] or "").strip().replace("\\", "/")
    path = _resolve_metric_file(sql_root, file) if file else None
    if not file or not file.endswith(".py"):
        errors.append(f"{where}.file must name a .py file under the collectors, got {raw['file']!r}.")
    elif path is None or not path.exists():
        errors.append(f"{where}.file not found under {sql_root}: {file}.")
    reads = raw["node_reads"]
    if not isinstance(reads, list) or any(name not in GRADER_NODE_READS for name in reads) \
            or len(set(reads)) != len(reads):
        errors.append(f"{where}.node_reads lists {', '.join(GRADER_NODE_READS)} (each once, an empty list for "
                      f"none); got {reads!r}.")
        reads = []
    if "reference" in reads and "window" not in reads:
        errors.append(f"{where}.node_reads: reference needs window - the offset is applied to the moment read.")
    timeout = raw["reference_timeout_seconds"]
    if "reference" in reads:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
            errors.append(f"{where}.reference_timeout_seconds: how long a reference server is given to answer, "
                          f"seconds above 0; got {timeout!r}.")
    elif timeout is not None:
        errors.append(f"{where}.reference_timeout_seconds is null when node_reads names no reference; "
                      f"got {timeout!r}.")
    if len(errors) > before or path is None:
        return None
    return MetricGrader(file=file, path=path, node_reads=tuple(reads),
                        reference_timeout_seconds=float(timeout) if "reference" in reads else None)


def _store_reads_max_reads(collection: dict[str, Any]) -> int | None:
    """``collection.store_reads_max_reads``: how many reads one declaration may ask for; ``None`` unstated."""
    value = collection.get("store_reads_max_reads")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _parse_store_reads(raw: Any, metric_code: str, errors: list[str]) -> dict[str, Any] | None:
    """A metric's ``store_reads``: which earlier results of dbabrain's store its collector is handed.

    Every key is required and checked here; what needs the whole catalog (the source metric exists, the
    cap) is checked by the caller once every metric is read.
    """
    if raw is None:
        return None
    where = f"{metric_code}.store_reads"
    if not isinstance(raw, dict):
        errors.append(f"{where} must be an object stating {', '.join(STORE_READS_KEYS)}.")
        return None
    unknown = sorted(str(key) for key in raw if str(key) not in (*STORE_READS_KEYS, STORE_READS_OR) and not str(key).startswith("_"))
    missing = [key for key in STORE_READS_KEYS if key not in raw]
    if unknown:
        errors.append(f"{where}: unknown key(s) {', '.join(unknown)}; the keys are {', '.join(STORE_READS_KEYS)}.")
    if missing:
        errors.append(f"{where}: every key is stated - missing {', '.join(missing)}.")
    if unknown or missing:
        return None
    before = len(errors)
    kind = raw["source"]
    if kind not in STORE_READS_SOURCES:
        errors.append(f"{where}.source must be one of {', '.join(STORE_READS_SOURCES)}, got {kind!r}.")
        return None
    catalog = kind == "backup_catalog"
    source, other = str(raw["metric_code"] or "").strip(), str(raw.get(STORE_READS_OR) or "").strip()
    if other and kind != "metric_results_by_day":
        errors.append(f"{where}.{STORE_READS_OR} is for a metric_results_by_day read alone.")
    if catalog and raw["metric_code"] is not None:
        errors.append(f"{where}.metric_code is null for a backup_catalog read: the catalog is no metric's results.")
    elif not catalog and not source:
        errors.append(f"{where}.metric_code must name a metric of this catalog.")
    if raw["target"] not in STORE_READS_TARGETS:
        errors.append(f"{where}.target must be one of {', '.join(STORE_READS_TARGETS)}, got {raw['target']!r}.")
    elif catalog and raw["target"] != "same_server":
        errors.append(f"{where}.target is same_server for a backup_catalog read: the catalog is kept by server_id.")
    items = raw["items"]
    if items is not None and (not isinstance(items, list) or not items
                              or any(not isinstance(item, str) or not item.strip() for item in items)):
        errors.append(f"{where}.items must be null (every item) or a list of "
                      f"{'backup levels' if catalog else 'metric_item names'}.")
    elif catalog and items is not None and any(item.strip() not in STORE_READS_CATALOG_LEVELS for item in items):
        errors.append(f"{where}.items: backup levels ({', '.join(STORE_READS_CATALOG_LEVELS)}) or null; got {items!r}.")
    fields = raw["fields"]
    if not isinstance(fields, list) or not fields:
        errors.append(f"{where}.fields must not be empty: name what of each row is handed over.")
    elif catalog and any(name not in STORE_READS_CATALOG_FIELDS for name in fields):
        errors.append(f"{where}.fields: of a catalog backup, {', '.join(STORE_READS_CATALOG_FIELDS)}; got {fields!r}.")
    elif any(not isinstance(name, str) or not name or set(name) - _FIELD_NAME_CHARS for name in fields):
        errors.append(f"{where}.fields: {', '.join(STORE_READS_COLUMNS)} or a message field's name "
                      "(lower case, digits, underscore).")
    for key in ("reads", "max_age_seconds"):
        value = raw[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            errors.append(f"{where}.{key} must be a whole number, 1 or more; got {value!r}.")
    statuses = raw["statuses"]
    allowed = STORE_READS_CATALOG_STATUSES if catalog else tuple(sorted(metric_status.RESULT_STATUSES))
    if (not isinstance(statuses, list) or not statuses
            or any(str(status).strip().upper() not in allowed for status in statuses)):
        errors.append(f"{where}.statuses must list {'a backup run' if catalog else 'stored'} statuses "
                      f"({', '.join(allowed)}).")
    if len(errors) > before:
        return None
    return {
        "source": kind,
        "metric_code": source or None,
        "target": raw["target"],
        "items": None if items is None else [item.strip() for item in items],
        "fields": list(fields),
        "reads": int(raw["reads"]),
        "max_age_seconds": int(raw["max_age_seconds"]),
        "statuses": [str(status).strip().upper() for status in statuses],
        **({STORE_READS_OR: other} if other else {}),
    }


def store_reads_codes(reads: dict[str, Any]) -> list[str]:
    """The metrics a declaration reads, the one that is asked first in front."""
    return [reads["metric_code"], *([reads[STORE_READS_OR]] if reads.get(STORE_READS_OR) else [])]


def load_max_parallel_servers(path: str | Path = DEFAULT_DEFINITIONS_PATH) -> int:
    """How many ``(server_id, category)`` batches a collect pass may run at once (``collection`` block).

    Lives in the catalog rather than in code because it is a property of the estate being
    watched, not of the collector: the number that is safe here is the number of concurrent
    batches the worker may execute at once. No ``collection`` block means 1 — a fully serial
    pass. A malformed one ("many", 0, a list) is refused with the file since 2.2 (the
    reader holds it to ``metric_collection``), never read as another number.
    """
    data = load_json_file(Path(path))
    settings = data.get("collection")
    if not isinstance(settings, dict):
        return 1
    try:
        value = int(settings.get("max_parallel_servers", 1))
    except (TypeError, ValueError):
        return 1
    return max(1, value)


class BatchWorkers(NamedTuple):
    """The ``metric-batch`` processes a collect pass keeps: the most it has at once, how many
    batches one of them serves before it is ended, and how many seconds one that was asked to leave, or
    was ended, is waited for - and for how many seconds the collect process that keeps them goes on from
    pass to pass."""

    processes: int
    max_batches: int
    leave_seconds: int
    process_seconds: int


#: The ``collection`` fields :class:`BatchWorkers` is read from, in its order.
BATCH_WORKER_FIELDS = ("batch_workers", "batch_worker_max_batches", "batch_worker_leave_seconds",
                       "collect_process_seconds")


def load_batch_workers(path: str | Path = DEFAULT_DEFINITIONS_PATH) -> BatchWorkers:
    """``collection.batch_workers``, ``collection.batch_worker_max_batches``,
    ``collection.batch_worker_leave_seconds`` and ``collection.collect_process_seconds`` - all four
    stated, or the pass does not run.

    Until 2.7 every batch was a process of its own; a pass now keeps a few and hands them its
    batches one after another (``transport.standing``), and the process the pass runs in hands them on
    to its next pass (``metrics.cli``). How many, how long one may live, how long one is waited for on
    its way out and how long the whole goes on are properties of the node - its CPUs, its memory, how
    slow a process is to end there - so they are in its catalog and **have no default in code**: a node
    that does not state them is not run on a number somebody else chose, and it is not run the old way
    either. ``upgrade-config`` step ``batch-workers`` writes them: the first at what the node ran on,
    the others as the shipped catalog states them. The file's reader does not require them
    (reports, SLA and the console read this file too); only a pass with a batch to run comes here.
    """
    data = load_json_file(Path(path))
    settings = data.get("collection")
    settings = settings if isinstance(settings, dict) else {}
    missing = [name for name in BATCH_WORKER_FIELDS if settings.get(name) is None]
    if missing:
        raise error_kinds.NotConfigured(
            f"{Path(path).name} does not state collection.{' or collection.'.join(missing)}: how many "
            "metric-batch processes a collect pass keeps for its batches, how many batches one serves "
            "before it is ended, how many seconds one is waited for when it is asked to leave, and how "
            "many seconds one collect process goes on from pass to pass. There is no default, and no "
            "batch is run without them - nothing was collected and nothing was written. "
            "`python -m dbabrain.common.cli upgrade-config '{\"steps\": [\"batch-workers\"]}'` "
            "writes them.")
    values = []
    for name in BATCH_WORKER_FIELDS:
        value = settings[name]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise error_kinds.InvalidConfig(
                f"{Path(path).name}: collection.{name} must be a whole number, 1 or more; it is {value!r}.")
        values.append(value)
    return BatchWorkers(*values)


def load_refused_login_sign_ins(path: str | Path = DEFAULT_DEFINITIONS_PATH) -> int | None:
    """``collection.refused_login_sign_ins``: how many sign-ins a server may refuse before its login is left alone until what is
    stored for it changes. ``None`` where the node does not state it: every pass offers it again, as until 2.10. A value that is
    no such number is refused by the file's reader, by the field's name."""
    settings = load_json_file(Path(path)).get("collection")
    return settings.get(REFUSED_LOGIN_FIELD) if isinstance(settings, dict) else None


def _resolve_metric_file(sql_root: Path, file: str) -> Path:
    """Where one variant's file is — resolved **per file**, not per directory.

    The chosen root wins for the files it actually contains; anything it does not carry still
    comes from the package. Resolving per *directory* is what made adding a single metric hide
    all 189 shipped ones: creating ``assets/metrics/`` to hold one query meant every other
    variant was looked for there too, and the collector refused to start.
    """
    candidate = sql_root / file
    if not candidate.exists():
        builtin_root = builtin_asset_root("metrics")
        if builtin_root is not None and (builtin_root / file).exists():
            candidate = builtin_root / file
    # Resolved once, when it is known which: a pass asks this for every variant of the catalog.
    return candidate.resolve()


#: A metric-wide collector_env name: an environment variable a cmd script reads.
_ENV_NAME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


def _parse_collector_env(raw: Any, metric_code: str, collector_type: str, errors: list[str], *,
                        graded: bool = False) -> dict[str, str]:
    """A cmd metric's thresholds as configuration: the defaults its scripts read, stated here.

    A cmd collector's thresholds were the fallbacks in its script (``${OS_PATCH_WARN_DAYS:-45}``),
    stated in JSON only per target, so the number an estate ran with was in no configuration file
    (*config in JSON, not hard code*). A metric may now state them::

        "collector_env": {"OS_PATCH_WARN_DAYS": 45, "OS_PATCH_CRITICAL_DAYS": 90}

    A target's own ``collector_env`` (target-wide, then per metric) is written over them. The
    script keeps its fallback, so it still runs by hand. Values are numbers or plain words - never
    a secret, which is what ``env_secrets`` is for - and names are an environment variable's.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        errors.append(f"{metric_code}.collector_env must be an object of NAME: value.")
        return {}
    # A docker metric runs a script too, and is handed the same environment (collector._prepare_docker_metric):
    # ORACLE_BACKUP_HEALTH's FRA thresholds are its script's fallbacks, stated here since 2.1.0.
    # A store metric is a script on the node, its thresholds stated the same way (2.1.0). So is a grader: a
    # SQL metric with one (INSTANCE_CLOCK) states the grader's numbers here.
    if collector_type not in ("cmd", "docker", "store") and not graded:
        errors.append(f"{metric_code}.collector_env is for a cmd, docker or store metric, or one with a grader; "
                      f"this one is {collector_type or '<missing>'} - a SQL metric states its numbers as "
                      "sql_settings.")
        return {}
    resolved: dict[str, str] = {}
    for key, value in raw.items():
        name = str(key)
        if not name or name[0].isdigit() or set(name) - _ENV_NAME_CHARS or name.startswith("DBABRAIN_"):
            errors.append(f"{metric_code}.collector_env name {name!r}: capitals, digits and underscore, "
                          "and not DBABRAIN_* (those come from the inventory).")
            continue
        if any(word in name.lower() for word in ("password", "secret", "token", "key", "credential")):
            errors.append(f"{metric_code}.collector_env must not carry secrets: {name}.")
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float, str)) or str(value).strip() == "":
            errors.append(f"{metric_code}.collector_env.{name} must be a number or a word; got {value!r}.")
            continue
        resolved[name] = str(int(value)) if isinstance(value, float) and value.is_integer() else str(value).strip()
    return resolved


def load_metric_definitions(
    path: str | Path = DEFAULT_DEFINITIONS_PATH,
    *,
    sql_dir: str | Path = DEFAULT_SQL_DIR,
    active_only: bool = False,
) -> list[MetricDefinition]:
    definitions_path = Path(path)
    # metric_definitions.json has one reader (common.data_sources) since 2026-08-15. This app
    # still owns what a definition *means* — validation, variants, sql_dir resolution — it just
    # no longer owns opening the file.
    raw_items, collection = data_sources.load_metric_catalog(definitions_path)

    sql_root = Path(sql_dir)
    seen: set[str] = set()
    definitions: list[MetricDefinition] = []
    errors: list[str] = []
    for index, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            errors.append(f"metrics[{index}] must be an object.")
            continue
        missing = [field for field in REQUIRED_FIELDS if field not in item]
        if missing:
            errors.append(f"metrics[{index}] missing required field(s): {', '.join(missing)}.")
            continue

        metric_code = str(item["metric_code"]).strip()
        db_type = str(item.get("db_type") or "multi").strip().lower()
        legacy_top_file = str(item.get("sql_file") or "").strip().replace("\\", "/")
        collector_type = str(item.get("collector_type") or ("sql" if "sql_file" in item or "sql_variants" in item else "")).strip().lower()
        file = str(item.get("file") or legacy_top_file).strip().replace("\\", "/")
        default_importance = _parse_int(item["default_importance"], f"{metric_code}.default_importance", errors)
        try:
            parsed_time_window = parse_time_window_config(
                item,
                context=f"metrics.{metric_code}",
                defaults={
                    "repeat_interval": item.get("interval_seconds", 300),
                    "retry_interval": item.get("retry_interval_seconds", 600),
                    "timeout": item.get("default_timeout", 5),
                },
            )
        except RuntimeError as exc:
            errors.append(str(exc))
            continue
        for warning in parsed_time_window.warnings:
            warnings.warn(warning, DeprecationWarning, stacklevel=2)
        interval_seconds = parsed_time_window.time_window.repeat_interval
        retry_interval_seconds = parsed_time_window.time_window.retry_interval
        default_timeout = parsed_time_window.time_window.timeout
        connection_error_severity = _parse_error_severity(
            item.get("connection_error_severity"), f"{metric_code}.connection_error_severity", errors
        )
        execution_error_severity = _parse_error_severity(
            item.get("execution_error_severity"), f"{metric_code}.execution_error_severity", errors
        )
        path = _resolve_metric_file(sql_root, file) if file else None
        grader = _parse_grader(item.get("grader"), metric_code, collector_type, sql_root, errors)
        collector_env = _parse_collector_env(item.get("collector_env"), metric_code, collector_type, errors,
                                             graded="grader" in item)
        raw_variants = _catalog_variants(item, metric_code)
        variants = _parse_variants(raw_variants, metric_code, db_type, collector_type, sql_root, errors)

        if not metric_code:
            errors.append(f"metrics[{index}] metric_code is required.")
        elif metric_code in seen:
            errors.append(f"Duplicate metric_code: {metric_code}.")
        seen.add(metric_code)
        if db_type not in SUPPORTED_DB_TYPES and db_type not in MULTI_DB_TYPES:
            errors.append(f"{metric_code}: db_type must be one of {sorted(SUPPORTED_DB_TYPES)} or multi, got '{db_type}'.")
        if collector_type not in SUPPORTED_COLLECTOR_TYPES:
            errors.append(f"{metric_code}: collector_type must be one of {sorted(SUPPORTED_COLLECTOR_TYPES)}, got '{collector_type or '<missing>'}'.")
        if default_importance is None or not 1 <= default_importance <= 5:
            errors.append(f"{metric_code}: default_importance must be from 1 to 5.")
        if interval_seconds is None or interval_seconds < 0:
            # 0 => run-once (collect a single time); negative is invalid.
            errors.append(f"{metric_code}: time_window.repeat_interval must be >= 0.")
        if default_timeout is None or default_timeout < 1:
            errors.append(f"{metric_code}: time_window.timeout must be >= 1.")
        if not file and not variants and collector_type not in BUILTIN_COLLECTOR_TYPES:
            errors.append(f"{metric_code}: variants must not be empty.")
        if file:
            _validate_extension(file, collector_type, f"{metric_code}.file", errors)
        if path is not None and not path.exists():
            errors.append(f"{metric_code}: file not found under {sql_root}: {file}.")
        if item.get("host_fallback") and collector_type != "docker":
            errors.append(f"{metric_code}: host_fallback is for a docker metric, which otherwise "
                          f"skips a target with no container; this one is {collector_type or '<missing>'}.")
        unknown_env = sorted({str(name).strip() for name in (item.get("target_env") or [])}
                             - set(TARGET_ENV_NAMES))
        if unknown_env:
            errors.append(f"{metric_code}: target_env may name only {', '.join(TARGET_ENV_NAMES)}, "
                          f"got {', '.join(unknown_env)}.")

        if "change_alert" in item:
            # 2.1.0: a change between two reads is a store metric of its own (SECURITY_HOST_ADMINS_CHANGE ...);
            # nothing reads this field any more, and upgrade-config removes it (step store-reads).
            warnings.warn(f"{metric_code}.change_alert is read by nothing since 2.1.0 - run upgrade-config.",
                          DeprecationWarning, stacklevel=2)
        if isinstance(item.get("report_policy"), dict) and "clock" in item["report_policy"]:
            # 2.1.0: a clock is graded by its grader file, its numbers in collector_env and grader
            # (upgrade-config, step metric-inputs) - a clock policy left here grades nothing.
            warnings.warn(f"{metric_code}.report_policy.clock is read by nothing since 2.1.0 - run upgrade-config.",
                          DeprecationWarning, stacklevel=2)
        store_reads = _parse_store_reads(item.get("store_reads"), metric_code, errors)
        if collector_type == "store" and "store_reads" not in item:
            errors.append(f"{metric_code}: a store metric states store_reads - what it is to be handed.")
        if store_reads is not None and collector_type not in ("cmd", "docker", "store") and "grader" not in item:
            # The hand-over is an environment variable; a SQL statement has none to read - its grader has.
            errors.append(f"{metric_code}.store_reads is for a cmd, docker or store metric, or one with a grader; "
                          f"this one is {collector_type or '<missing>'}.")
        gates = item.get("gates_the_batch", False)
        if not isinstance(gates, bool):
            errors.append(f"{metric_code}.gates_the_batch must be true or false.")
            gates = False

        if default_importance is None or interval_seconds is None or default_timeout is None:
            continue
        definitions.append(
            MetricDefinition(
                metric_code=metric_code,
                db_type=db_type,
                collector_type=collector_type,
                file=file,
                category=str(item["category"]).strip(),
                default_importance=default_importance,
                active=bool(item["active"]),
                interval_seconds=interval_seconds,
                retry_interval_seconds=retry_interval_seconds if retry_interval_seconds is not None else 600,
                default_timeout=default_timeout,
                empty_result_is_ok=bool(item.get("empty_result_is_ok", False)),
                connection_error_severity=connection_error_severity,
                execution_error_severity=execution_error_severity,
                max_rows=int(item.get("max_rows") or 0),
                sql_settings=dict(item.get("sql_settings") or {}),
                collector_env=collector_env,
                target_env=tuple(str(name).strip() for name in (item.get("target_env") or [])
                                 if str(name).strip()),
                host_fallback=bool(item.get("host_fallback", False)),
                store_reads=store_reads,
                gates_the_batch=gates,
                grader=grader,
                report_policy=item.get("report_policy") if isinstance(item.get("report_policy"), dict) else {},
                path=path,
                variants=variants,
                schedule_window=parsed_time_window.time_window,
            )
        )

    _check_store_reads_across(definitions, collection=collection, errors=errors)
    if errors:
        raise error_kinds.InvalidConfig("Invalid metric definitions:\n- " + "\n- ".join(errors))
    if active_only:
        return [item for item in definitions if item.active]
    return definitions


def _check_store_reads_across(definitions: list[MetricDefinition], *, collection: dict[str, Any],
                              errors: list[str]) -> None:
    """What a ``store_reads`` declaration needs of the whole catalog.

    The source metric is in it; ``reads`` is within ``collection.store_reads_max_reads`` (stated - no
    code default); and a ``store`` metric that reads its own target's results comes after its source in
    the same category, because catalog order is batch order and it runs right after the source's read of
    the same pass (collector._follows_source).
    """
    declared = [metric for metric in definitions if metric.store_reads]
    if not declared:
        return
    position = {metric.metric_code: index for index, metric in enumerate(definitions)}
    by_code = {metric.metric_code: metric for metric in definitions}
    max_reads = _store_reads_max_reads(collection)
    if max_reads is None:
        errors.append("collection.store_reads_max_reads is not stated: how many reads one store_reads "
                      "declaration may ask for (a whole number, 1 or more).")
    for metric in declared:
        reads = metric.store_reads or {}
        where = f"{metric.metric_code}.store_reads"
        if reads["source"] == "metric_results_by_day":
            if reads["reads"] > STORE_READS_MAX_DAYS:
                errors.append(f"{where}.reads {reads['reads']}: a metric_results_by_day read is of {STORE_READS_MAX_DAYS} days at most.")
        elif max_reads is not None and reads["reads"] > max_reads:
            errors.append(f"{where}.reads {reads['reads']} is above collection.store_reads_max_reads ({max_reads}).")
        if reads["source"] == "backup_catalog":
            continue
        unknown = [code for code in store_reads_codes(reads) if code not in by_code]
        if unknown:
            errors.append(f"{where}.metric_code {unknown[0]!r} is not a metric of this catalog.")
            continue
        if reads["source"] == "metric_results_by_day":
            continue
        source = by_code[reads["metric_code"]]
        if metric.collector_type == "store" and reads["target"] == "same" and source is not metric:
            if source.category != metric.category or position[source.metric_code] > position[metric.metric_code]:
                errors.append(f"{metric.metric_code}: a store metric reading its own target comes after its source "
                              f"{source.metric_code} in the same category ({source.category}) - it runs right "
                              "after that read.")


def _parse_error_severity(value: Any, name: str, errors: list[str]) -> str:
    """Read one of the two failure-severity fields, normalizing ``WARN`` to ``WARNING``.

    A typo is an error rather than a silent fall back to the default: "critcal" would otherwise
    read as WARNING forever on the one metric the operator most wanted paged.
    """
    if value in (None, ""):
        return DEFAULT_ERROR_SEVERITY
    severity = str(value).strip().upper()
    if severity == "WARN":
        severity = "WARNING"
    if severity not in SUPPORTED_ERROR_SEVERITIES:
        errors.append(f"{name} must be one of {sorted(SUPPORTED_ERROR_SEVERITIES)}, got '{value}'.")
        return DEFAULT_ERROR_SEVERITY
    return severity


def _parse_int(value: Any, name: str, errors: list[str]) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        errors.append(f"{name} must be an integer.")
        return None


def _catalog_variants(item: dict[str, Any], metric_code: str) -> Any:
    if "variants" in item:
        return item.get("variants")
    if "sql_variants" in item:
        warnings.warn(
            f"{metric_code}: sql_variants is deprecated; use variants instead.",
            DeprecationWarning,
            stacklevel=3,
        )
        return item.get("sql_variants")
    return None


def _parse_variants(
    value: Any,
    metric_code: str,
    parent_db_type: str,
    collector_type: str,
    sql_root: Path,
    errors: list[str],
) -> list[MetricVariant]:
    if value is None:
        return []
    if not isinstance(value, list):
        errors.append(f"{metric_code}.variants must be a list.")
        return []
    if not value:
        # Built-in collectors (docker/k8s) legitimately carry no per-engine variant.
        if collector_type in BUILTIN_COLLECTOR_TYPES:
            return []
        errors.append(f"{metric_code}.variants must not be empty.")
        return []
    variants: list[MetricVariant] = []
    for index, item in enumerate(value, start=1):
        if not isinstance(item, dict):
            errors.append(f"{metric_code}.variants[{index}] must be an object.")
            continue
        name = str(item.get("name") or "").strip()
        db_type = str(item.get("db_type") or parent_db_type).strip().lower()
        platform = str(item.get("platform") or "").strip().lower()
        method = str(item.get("method") or "").strip().lower()
        supported = bool(item.get("supported", True))
        file = str(item.get("file") or item.get("sql_file") or "").strip().replace("\\", "/")
        min_version = _optional_int(item.get("min_major_version"), f"{metric_code}.{name}.min_major_version", errors)
        max_version = _optional_int(item.get("max_major_version"), f"{metric_code}.{name}.max_major_version", errors)
        unsupported_reason = str(item.get("unsupported_reason") or "").strip()
        per_database = bool(item.get("per_database", False))
        repeat_interval = _optional_int(item.get("repeat_interval"), f"{metric_code}.{name}.repeat_interval", errors)
        if repeat_interval is not None and repeat_interval < 1:
            errors.append(f"{metric_code}.variants[{index}].repeat_interval must be a number of seconds, 1 or more.")
            repeat_interval = None
        variant_settings = item.get("sql_settings")
        if variant_settings is not None and not isinstance(variant_settings, dict):
            errors.append(f"{metric_code}.variants[{index}].sql_settings must be an object of name: number.")
            variant_settings = None
        path = _resolve_metric_file(sql_root, file) if file else None
        if not name:
            errors.append(f"{metric_code}.variants[{index}].name is required.")
        if db_type not in SUPPORTED_DB_TYPES and db_type not in MULTI_DB_TYPES:
            errors.append(f"{metric_code}.variants[{index}].db_type must be one of {sorted(SUPPORTED_DB_TYPES)} or multi, got '{db_type}'.")
        if per_database and db_type not in {"postgresql", "postgres"}:
            errors.append(
                f"{metric_code}.variants[{index}].per_database is PostgreSQL-only "
                f"(got db_type '{db_type}'): every other engine reaches its databases from one "
                f"connection, so iterating would collect the same rows N times.")
        if platform and platform not in SUPPORTED_PLATFORMS:
            errors.append(f"{metric_code}.variants[{index}].platform must be one of {sorted(SUPPORTED_PLATFORMS)}, got '{platform}'.")
        if collector_type == "cmd" and supported and not platform:
            errors.append(f"{metric_code}.variants[{index}].platform is required for cmd metrics.")
        if method and method not in CMD_VARIANT_METHODS:
            errors.append(f"{metric_code}.variants[{index}].method must be one of {sorted(CMD_VARIANT_METHODS)} "
                          f"or absent, got '{method}'.")
        if method and (collector_type != "cmd" or platform != "windows"):
            errors.append(f"{metric_code}.variants[{index}].method wmi is for a cmd metric on windows.")
        if file.lower().endswith(".vbs") and method != "wmi":
            # VBScript is what a host without PowerShell runs; elsewhere the .ps1 answers the metric.
            errors.append(f"{metric_code}.variants[{index}].file is VBScript, which only a method wmi variant runs.")
        if supported and not file:
            errors.append(f"{metric_code}.variants[{index}].file is required.")
        if file:
            _validate_extension(file, collector_type, f"{metric_code}.variants[{index}].file", errors)
        if supported and path is not None and not path.exists():
            errors.append(f"{metric_code}: variant file not found under {sql_root}: {file}.")
        variants.append(
            MetricVariant(
                name=name,
                db_type=db_type,
                platform=platform,
                supported=supported,
                file=file,
                method=method,
                min_major_version=min_version,
                max_major_version=max_version,
                unsupported_reason=unsupported_reason,
                path=path,
                per_database=per_database,
                sql_settings=dict(variant_settings or {}),
                repeat_interval=repeat_interval,
            )
        )
    return variants


def _validate_extension(file: str, collector_type: str, context: str, errors: list[str]) -> None:
    suffix = Path(file).suffix.lower()
    supported = SUPPORTED_EXTENSIONS.get(collector_type, set())
    if supported and suffix not in supported:
        errors.append(f"{context} extension must be one of {sorted(supported)}, got '{suffix or '<none>'}'.")


def _optional_int(value: Any, name: str, errors: list[str]) -> int | None:
    if value in (None, ""):
        return None
    return _parse_int(value, name, errors)
