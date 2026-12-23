"""Add-a-SQL-task admin engine — the shared config-write helper (dbabrain.common).

This is the single, side-effect-contained engine behind ``python -m dbabrain.common.cli add-sql``
and ``metric-toggle``. Both the operator at a shell and the Telegram ``add_sql_task`` action reach
it the same way — through that CLI, with one JSON object — to register a new SQL task and enable
it:

1. Write the ``.sql`` text to ``assets/tasks/<db_type>/<server_id>/<name>.sql``
   (folder keyed by the unique ``server_id``) — the conventional location resolved by
   ``runner.resolve_sql_file``.
2. Append a ``sql_commands.json`` entry (``script_type='single'``, ``active``).
3. Append a ``sql_targets.json`` entry (server/instance/credential + time window,
   ``active``) so the scheduler picks it up.

All three writes go through an atomic temp-file + ``os.replace`` so a crash never
leaves a half-written config, and the JSON files keep their existing shape. The
module is **pure config + file I/O** — it never connects to a database and it
does not import the runner's execution path, so it is safe to unit-test and safe
to call from the Telegram worker without side effects beyond the three files.
"""

from __future__ import annotations

from dbabrain.lib import errors, metric_status, severity_map
from dbabrain.lib.target_flags import is_target_enabled
import argparse
import json
import os
import re
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dbabrain.lib import response
from dbabrain.lib.json_io import (  # noqa: F401 - one definition, see that module
    atomic_write_text as _atomic_write,
    dump_json_text as _dump_json,
    indent_of,
    looks_like_json_request,
)

from dbabrain.lib.notify import NOTIFY_CHAT_LEVELS, NotifyConfigError, notify_rule_dict
from dbabrain.lib import task_output
from dbabrain.lib.sql_access import (  # noqa: F401 - one definition, see that module
    KNOWN_DB_TYPES,
    SQL_TASK_DB_TYPES,
)
from dbabrain.lib.task_output import (  # noqa: F401 - one definition, see that module
    FILE_OUTPUT_FORMATS,
    OUTPUT_FORMATS,
    TaskOutputError,
)
from dbabrain.lib.time_window import (
    MANUAL_ONLY, NEW_FIELDS as _TIME_WINDOW_FIELDS, WEEKDAYS_FIELD, parse_time_window_config, window_of)
from dbabrain.lib.paths import DEFAULT_DATA_DIR, TOOL_ROOT  # noqa: F401 - one definition, see that module

# The notify shape (levels, rule form, validation) is owned by dbabrain.lib.notify — this
# module only writes it into a sql_targets entry.
def _notify_rule_dict(*, enabled: bool, telegram_chat: str, chat_id: str | None) -> dict[str, Any]:
    try:
        return notify_rule_dict(enabled=enabled, telegram_chat=telegram_chat, chat_id=chat_id)
    except NotifyConfigError as exc:
        raise ConfigAdminError(str(exc)) from exc

# The time_window keys a new target may set. **Taken from the runtime's own list, not spelled
# again**: this was a copy of it, and the copy had drifted - it was missing `retry_interval`, a
# field `lib/time_window.py` reads, `data/shared_config_objects.json` documents and this estate's
# own `sql_targets.json` carries. The cost was found on 2026-09-19 moving a task between nodes:
# `sql-target-add` refused to register a target read straight out of the file it writes, with
# "Unknown time_window field: retry_interval". A registrar that cannot read back what it wrote is
# worse than one that rejects too much, because the refusal only appears when someone moves work.
_TIME_WINDOW_KEYS = _TIME_WINDOW_FIELDS
_DEFAULT_TIME_WINDOW = {
    "from_year": None, "to_year": None, "from_month": None, "to_month": None,
    "from_day": 1, "to_day": 31, "from_hour": 0, "to_hour": 23,
    "from_minute": None, "to_minute": None,
    # `None` and not a number: unset means "the app's own default", which differs per app, and
    # writing one app's default into every target would freeze it for all of them.
    "repeat_interval": 300, "retry_interval": None, "timeout": 1800,
    # `None` means "any day", which is what a target that says nothing about weekdays wants. An
    # empty list is NOT the same thing and is never the default: it means no day is permitted.
    WEEKDAYS_FIELD: None,
}


# What a finished task run does with its result set is `dbabrain.lib.task_output`'s vocabulary —
# `none` still runs the SQL and still reports success/failure, it just has no result to deliver,
# which is what a maintenance UPDATE wants. The file formats are rendered by
# `dbabrain.lib.result_format`, so a task export and an ad-hoc `run-sql --format` are the same
# artifact rather than two renderings that drift.

# The level a SQL task's messages usually go to - offered first among the choices, never written
# for a request that names none. Not in NOTIFY_CHAT_LEVELS: that tuple is the generic set, while
# `telegram_groups.json` also defines app-specific levels (sql, sla, backup, restore).
SQL_TASK_NOTIFY_CHAT = "sql"
_SQL_TASK_CHAT_CHOICES = tuple(dict.fromkeys((SQL_TASK_NOTIFY_CHAT, *NOTIFY_CHAT_LEVELS)))


def unrouted_sql_task_streams(notify: dict[str, Any], output: dict[str, Any]) -> list[str]:
    """One warning per stream a SQL target switches on but sends nowhere.

    A registrar writes the chats its request names and no other (the operator, 2026-12-14: no
    fallback, no example value). Until then a request naming none got `sql` where a group had that
    level and `logging` / `error` everywhere else - levels a new install has no group for, so the
    node that followed the guide failed `check-references`. A stream left without a chat is not
    sent, which is a state to say aloud, not a reason to refuse the task.
    """
    warnings: list[str] = []
    for stream, field in (("logging_on_run", "logging_chat"), ("alert_on_error", "error_chat")):
        rule = notify.get(stream) or {}
        if rule.get("enabled") and not rule.get("telegram_chat") and not rule.get("chat_id"):
            warnings.append(
                f"{stream} is on but names no chat, so it is not sent: give {field} (or "
                f"notify.{stream}.telegram_chat) a level a Telegram group has - "
                f"`dbabrain telegram group-add ... --level {SQL_TASK_NOTIFY_CHAT}` makes one.")
    if (output.get("format") not in (None, "", "none")
            and not output.get("telegram_chat") and not output.get("chat_id")):
        warnings.append(
            f"output {output.get('format')} names no chat: it goes where logging_on_run's chat is, "
            "and nowhere when that names none - set output.telegram_chat.")
    return warnings

# The schedule answer that means "never run this on a timer". It is expressed in the target's
# own `time_window` as `repeat_interval = -1` (dbabrain.lib.time_window.MANUAL_ONLY) rather
# than as a separate key, so a target states when it runs in exactly one place. Kept distinct
# from `active: false` on purpose: an inactive entry is hidden from /spbot_list_sql_tasks as
# "not in use", while a manual task is very much in use — it just only ever runs when someone
# asks for it by sql_id.
MANUAL_SCHEDULE = "manual"


class ConfigAdminError(errors.RequestError):
    """Raised for any invalid add-sql request (bad db_type, empty name, ...)."""


# `resolve_target_from_server_id` — "what does db_instances.json already say about this server?" —
# moved to `dbabrain.lib.data_sources.target_resolve` on 2026-08-15. It is a *read of the data
# folder*, which has exactly one reader, and the Telegram app needs that answer before it calls
# this command; leaving it here meant an app importing `common` for a config lookup.
#
# `normalize_output` and the two format tuples left for `dbabrain.lib.task_output` in the same pass,
# for the mirror-image reason: they are a vocabulary three components share, and a value belongs
# where every component may import it.


def slugify(text: str, *, max_len: int = 60) -> str:
    """File-safe slug: keep ASCII word chars, collapse the rest to single ``_``."""
    cleaned = re.sub(r"[^0-9A-Za-z]+", "_", str(text).strip()).strip("_")
    if not cleaned:
        cleaned = "sql"
    return cleaned[:max_len].strip("_") or "sql"


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except FileNotFoundError as exc:
        raise ConfigAdminError(f"Config file not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigAdminError(f"{path.name} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigAdminError(f"{path.name} is not a JSON object.")
    return data


def _read_json_or_empty(path: Path) -> dict[str, Any]:
    """The file a registrar is about to write, or an empty object when it does not exist yet.

    A command whose job is to record something runs on an empty configuration and creates the file
    it writes (rules R09). "Config file not found" for that very file refused the first task on
    every new install. Only for the file being written: a file a command merely consults is still
    read strictly, and a malformed one is still refused.
    """
    return _read_json(path) if path.exists() else {}


def next_sql_id(commands: dict[str, Any]) -> int:
    ids = [int(item.get("sql_id", 0) or 0) for item in commands.get("sql_commands", [])]
    return (max(ids) + 1) if ids else 1


def next_target_no(targets: dict[str, Any], sql_id: int) -> int:
    nos = [
        int(item.get("target_no", 0) or 0)
        for item in targets.get("sql_targets", [])
        if int(item.get("sql_id", 0) or 0) == sql_id
    ]
    return (max(nos) + 1) if nos else 1


def normalize_time_window(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Validate + fill a time-window dict: this registrar's defaults, then the runtime's parser.

    What a registrar adds is its own policy - an unknown key is refused (the parser ignores one),
    and a field left out takes :data:`_DEFAULT_TIME_WINDOW`. What a value *means* is
    :mod:`dbabrain.lib.time_window`'s (rules R20): until 0.25.0 this file validated integers, negatives
    and the manual ``-1`` a second time, and a registrar that reads the rule twice is one edit away
    from writing a window the scheduler refuses. So the window a registrar writes is the one the
    scheduler parsed - always every field, ``weekdays`` a list because this goes to JSON.
    """
    raw = dict(raw or {})
    unknown = sorted(key for key in raw if key not in _TIME_WINDOW_KEYS)
    if unknown:
        raise ConfigAdminError(f"Unknown time_window field: {unknown[0]}")
    try:
        parsed = parse_time_window_config(
            {"time_window": {**_DEFAULT_TIME_WINDOW, **raw}}, context="time_window").time_window
    except RuntimeError as exc:
        # The parser names the field under its record (`<context>.time_window.<field>`); here the
        # request *is* the window, so the message names it the way the request spells it.
        raise ConfigAdminError(str(exc).replace("time_window.time_window.", "time_window.")) from exc
    return parsed.to_dict()


def add_sql_task(
    *,
    db_type: str,
    server_id: str,
    sql_name: str,
    sql_text: str | None = None,
    sql_bytes: bytes | None = None,
    instance_name: str | None = None,
    service_name: str | None = None,
    database_name: str | None = None,
    credential_name: str | None = None,
    time_window: dict[str, Any] | None = None,
    manual_only: bool = False,
    output: str = "none",
    output_chat: str = "",
    output_chat_id: str | None = None,
    active: bool = True,
    logging_on_run: bool = True,
    alert_on_error: bool = True,
    logging_chat: str | None = None,
    error_chat: str | None = None,
    logging_chat_id: str | None = None,
    error_chat_id: str | None = None,
    version_from: str | None = None,
    version_to: str | None = None,
    data_dir: str | Path | None = None,
    tool_root: str | Path | None = None,
) -> dict[str, Any]:
    """Register a new single-script SQL task and (by default) enable it.

    Exactly one of ``sql_text`` / ``sql_bytes`` must be provided. Returns a summary
    dict with the assigned ``sql_id``, ``sql_code``, and written ``script_path``.
    Raises :class:`ConfigAdminError` for any invalid input; on success the three
    writes (``.sql`` file, ``sql_commands.json``, ``sql_targets.json``) are applied
    in order, each atomically. A chat left out is written blank and said in ``warnings``
    (:func:`unrouted_sql_task_streams`) - never chosen here.
    """
    logging_chat = logging_chat or ""
    error_chat = error_chat or ""
    db_type = str(db_type or "").strip().lower()
    if db_type not in SQL_TASK_DB_TYPES:
        raise ConfigAdminError(
            f"db_type must be one of {SQL_TASK_DB_TYPES} for a SQL task, got {db_type!r}. "
            f"{KNOWN_DB_TYPES} are valid engines for this estate, but only those two can have a "
            "task script run on them.")
    server_id = str(server_id or "").strip()
    if not server_id:
        raise ConfigAdminError("server_id is required.")
    sql_name = str(sql_name or "").strip()
    if not sql_name:
        raise ConfigAdminError("display_name is required.")
    credential_name = str(credential_name or "").strip()
    if not credential_name:
        # The rule sql-target-add has since 2.7.0.28; this command went on writing a null login, and every run of
        # that target then failed naming no credential_name.
        raise ConfigAdminError(
            f"credential_name is required: the login in users.json the task runs with on {server_id}. "
            "No instance's default_credential_name stands in for it.")

    if (sql_text is None) == (sql_bytes is None):
        raise ConfigAdminError("Provide exactly one of sql_text or sql_bytes.")
    if sql_bytes is not None:
        sql_text = sql_bytes.decode("utf-8-sig")
    assert sql_text is not None
    if not sql_text.strip():
        raise ConfigAdminError("SQL content is empty.")

    data_root = Path(data_dir).resolve() if data_dir else DEFAULT_DATA_DIR
    root = Path(tool_root).resolve() if tool_root else TOOL_ROOT
    commands_path = data_root / "sql_commands.json"
    targets_path = data_root / "sql_targets.json"
    commands = _read_json_or_empty(commands_path)
    targets = _read_json_or_empty(targets_path)
    commands.setdefault("sql_commands", [])
    targets.setdefault("sql_targets", [])

    sql_id = next_sql_id(commands)
    target_no = next_target_no(targets, sql_id)
    # Folder is keyed by server_id (already unique): assets/tasks/<db_type>/<server>/...
    server_slug = slugify(server_id, max_len=80)
    name_slug = slugify(sql_name)
    file_stem = f"{sql_id:03d}_{name_slug}"
    script_relpath = f"assets/tasks/{db_type}/{server_slug}/{file_stem}.sql"
    sql_code = f"{db_type.upper()}-{sql_id:03d}-{name_slug.upper()}"

    if any(str(item.get("script_path", "")).strip() == script_relpath for item in commands["sql_commands"]):
        raise ConfigAdminError(f"script_path already registered: {script_relpath}")

    window = normalize_time_window(time_window)
    if manual_only:
        window["repeat_interval"] = MANUAL_ONLY
    try:
        output_format = task_output.normalize_output(output)
    except TaskOutputError as exc:
        # `lib` may not know this module's exception type, so the boundary translates rather than
        # leaking a second error class out of `add_sql_task`.
        raise ConfigAdminError(str(exc)) from exc

    command_entry = {
        "sql_id": sql_id,
        "sql_code": sql_code,
        "display_name": sql_name,
        "db_type": db_type,
        "script_type": "single",
        "script_path": script_relpath,
        "version_from": version_from,
        "version_to": version_to,
        "active": bool(active),
    }
    target_entry = {
        "sql_id": sql_id,
        "target_no": target_no,
        "server_id": server_id,
        "db_type": db_type,
        "service_name": service_name,
        "instance_name": instance_name,
        "database_name": database_name,
        "credential_name": credential_name,
        # `time_window.repeat_interval = -1` is what keeps the scheduler off a manual task; it
        # stays `active` so it keeps showing up in /spbot_list_sql_tasks, and only a forced run
        # (/spbot_run_sql_task) executes it.
        "time_window": window,
        "output": {
            "format": output_format,
            "telegram_chat": str(output_chat or ""),
            "chat_id": output_chat_id or "",
        },
        "active": bool(active),
        # Canonical form: the two rules nested in the shared `notify` object, like
        # `time_window` beside it. The parser still reads the older top-level spelling, but
        # nothing new is written in it — a half-migrated file is how a convention rots.
        "notify": {
            "logging_on_run": _notify_rule_dict(
                enabled=logging_on_run, telegram_chat=logging_chat, chat_id=logging_chat_id
            ),
            # Warnings go where the failures go, as they did until 2026-12-18 - stated, so the target says so.
            "alert_on_warning": _notify_rule_dict(
                enabled=alert_on_error, telegram_chat=error_chat, chat_id=error_chat_id
            ),
            "alert_on_error": _notify_rule_dict(
                enabled=alert_on_error, telegram_chat=error_chat, chat_id=error_chat_id
            ),
        },
    }

    # Write in dependency order: the .sql file first (so an enabled command never
    # points at a missing script), then commands, then targets.
    script_abs = (root / script_relpath).resolve()
    if script_abs.exists():
        raise ConfigAdminError(f"SQL file already exists: {script_relpath}")
    _atomic_write(script_abs, sql_text if sql_text.endswith("\n") else sql_text + "\n")

    commands["sql_commands"].append(command_entry)
    _atomic_write(commands_path, _dump_json(commands))

    targets["sql_targets"].append(target_entry)
    _atomic_write(targets_path, _dump_json(targets))
    written = window_of(target_entry)  # what the scheduler will read back

    return {
        "ok": True,
        "sql_id": sql_id,
        "sql_code": sql_code,
        "target_no": target_no,
        "script_path": script_relpath,
        "script_abs": str(script_abs),
        "db_type": db_type,
        "server_id": server_id,
        "active": bool(active),
        "manual_only": written.repeat_interval == MANUAL_ONLY,
        "repeat_interval": written.repeat_interval,
        # The block written, the declared `output` object - it was its format word alone (2.2, 1.626).
        "output": dict(target_entry["output"]),
        "warnings": unrouted_sql_task_streams(target_entry["notify"], target_entry["output"]),
    }


# Collector classes a target can switch off wholesale (mirrors
# metrics.collector.SUPPORTED_COLLECTOR_TYPES_FOR_TARGET — kept literal here so this
# module stays free of app imports).
SUPPORTED_COLLECTOR_TYPES = ("sql", "cmd", "docker", "k8s")


def known_metric_codes(data_dir: str | Path | None = None) -> set[str]:
    """All metric_code values from data/metric_definitions.json (uppercase)."""
    data_root = Path(data_dir).resolve() if data_dir else DEFAULT_DATA_DIR
    definitions = _read_json(data_root / "metric_definitions.json")
    return {
        str(item.get("metric_code") or "").strip().upper()
        for item in definitions.get("metrics", [])
        if isinstance(item, dict) and str(item.get("metric_code") or "").strip()
    }


def _note_switch(metrics_cfg: dict[str, Any], scope: str, *, enabled: bool, was_on: bool, reason: str, at: str,
                 changes: list[str]) -> None:
    """``metrics.off_notes[scope]``: why and since when a target's metrics, or one collector class, are off."""
    notes = metrics_cfg.get("off_notes")
    notes = dict(notes) if isinstance(notes, dict) else {}
    if enabled:
        if notes.pop(scope, None) is not None:
            changes.append(f"cleared metrics.off_notes.{scope}")
    else:
        note = dict(notes.get(scope) or {}) if not was_on else {}
        note.setdefault("at", at)
        if reason:
            note["reason"] = reason
        if notes.get(scope) != note:
            notes[scope] = note
            changes.append(f"metrics.off_notes.{scope} set")
    if notes:
        metrics_cfg["off_notes"] = notes
    else:
        metrics_cfg.pop("off_notes", None)


def set_metric_toggle(
    *,
    server_id: str,
    scope: str,
    enabled: bool,
    reason: str | None = None,
    data_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Enable/disable metric collection for one ``server_id`` in ``db_instances.json``.

    ``scope`` selects what to switch:

    * ``all``                — the whole ``metrics.enabled`` flag of the target;
    * ``collector:<type>``   — one collector class (``sql``/``cmd``/``docker``/``k8s``)
                               via ``metrics.disabled_collector_types``;
    * ``<METRIC_CODE>``      — one metric via ``metrics.metric_overrides.<CODE>.enabled``
                               (validated against ``metric_definitions.json``). Enabling
                               also removes the code from
                               ``report_policy.disabled_metric_codes``, the list that keeps
                               the metric's alerts out of the reports (and, before 0.34.0,
                               stopped its collection too) - so "on" means collected and
                               reported.

    The write is a single atomic replace of ``db_instances.json``. Returns a summary
    with the applied changes and any warnings (e.g. the metric is enabled but its
    whole collector class is still off). Raises :class:`ConfigAdminError` on unknown
    server_id / collector type / metric code.
    """
    server_id = str(server_id or "").strip()
    if not server_id:
        raise ConfigAdminError("server_id is required.")
    scope_text = str(scope or "").strip()
    if not scope_text:
        raise ConfigAdminError("scope is required: all, collector:<type>, or a metric_code.")
    # Why and since when a switch is off (G-15, 2.1): one metric's in its override (`disabled_reason`,
    # `disabled_at`), a whole collector class's or all of a target's in `metrics.off_notes`. 100.197 sat with
    # `metrics.enabled: false` and no reason or date, and `--reason` was taken only with a metric code.
    # Switching it on clears the note: left behind, it states a fact that no longer holds.
    reason_text = str(reason or "").strip()
    if reason_text and enabled:
        raise ConfigAdminError("reason says why a switch is off: it goes with state off.")
    switched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    data_root = Path(data_dir).resolve() if data_dir else DEFAULT_DATA_DIR
    instances_path = data_root / "db_instances.json"
    data = _read_json(instances_path)
    instances = data.get("db_instances")
    if not isinstance(instances, list):
        raise ConfigAdminError("db_instances.json has no db_instances list.")

    instance = next(
        (item for item in instances
         if isinstance(item, dict) and str(item.get("server_id") or "").strip().lower() == server_id.lower()),
        None,
    )
    if instance is None:
        raise ConfigAdminError(f"Unknown server_id: {server_id}")

    metrics_cfg = instance.get("metrics")
    if not isinstance(metrics_cfg, dict):
        metrics_cfg = {}
        instance["metrics"] = metrics_cfg

    changes: list[str] = []
    warnings: list[str] = []
    state = "on" if enabled else "off"

    if scope_text.lower() == "all":
        previous = bool(metrics_cfg.get("enabled", True))
        metrics_cfg["enabled"] = bool(enabled)
        changes.append(f"metrics.enabled: {previous} -> {bool(enabled)}")
        _note_switch(metrics_cfg, "all", enabled=enabled, was_on=previous, reason=reason_text,
                     at=switched_at, changes=changes)
        scope_label = "all"
    elif scope_text.lower().startswith("collector:"):
        collector = scope_text.split(":", 1)[1].strip().lower()
        if collector not in SUPPORTED_COLLECTOR_TYPES:
            raise ConfigAdminError(
                f"Unknown collector type {collector!r}; supported: {list(SUPPORTED_COLLECTOR_TYPES)}."
            )
        disabled = metrics_cfg.get("disabled_collector_types")
        if not isinstance(disabled, list):
            disabled = []
        normalized = [str(item or "").strip().lower() for item in disabled]
        if enabled:
            if collector in normalized:
                metrics_cfg["disabled_collector_types"] = [item for item in normalized if item != collector]
                changes.append(f"removed {collector!r} from metrics.disabled_collector_types")
            else:
                warnings.append(f"collector {collector!r} was not disabled — nothing to change.")
        else:
            if collector in normalized:
                warnings.append(f"collector {collector!r} is already disabled — nothing to change.")
            else:
                metrics_cfg["disabled_collector_types"] = normalized + [collector]
                changes.append(f"added {collector!r} to metrics.disabled_collector_types")
        _note_switch(metrics_cfg, f"collector:{collector}", enabled=enabled, was_on=collector not in normalized,
                     reason=reason_text, at=switched_at, changes=changes)
        scope_label = f"collector:{collector}"
    else:
        metric_code = scope_text.upper()
        codes = known_metric_codes(data_root)
        if metric_code not in codes:
            raise ConfigAdminError(f"Unknown metric_code: {metric_code}")
        overrides = metrics_cfg.get("metric_overrides")
        if not isinstance(overrides, dict):
            overrides = {}
            metrics_cfg["metric_overrides"] = overrides
        override = overrides.get(metric_code)
        if not isinstance(override, dict):
            override = {}
            overrides[metric_code] = override
        previous = bool(override.get("enabled", True))
        already_in_state = previous == bool(enabled)
        if not already_in_state:
            override["enabled"] = bool(enabled)
            changes.append(f"metric_overrides.{metric_code}.enabled: {previous} -> {bool(enabled)}")
            if not enabled:
                override["disabled_at"] = switched_at
                changes.append(f"metric_overrides.{metric_code}.disabled_at set")
        if reason_text and override.get("disabled_reason") != reason_text:
            override["disabled_reason"] = reason_text
            changes.append(f"metric_overrides.{metric_code}.disabled_reason set")
        if enabled:
            # `disabled_reason` states why the metric is off. Left behind after it is switched
            # back on, it is a false statement that outlives the fact — and on the worker it
            # outlives it forever, because `metric_overrides` is worker-owned in the deploy
            # merge, so a master-side cleanup can never reach it. It was written together with
            # `enabled: false`; it goes with it.
            if override.pop("disabled_reason", None) is not None:
                changes.append(f"cleared metric_overrides.{metric_code}.disabled_reason")
            if override.pop("disabled_at", None) is not None:
                changes.append(f"cleared metric_overrides.{metric_code}.disabled_at")
            # An override that says only "enabled: true" is the default written out longhand.
            # Dropping it keeps the file readable and keeps the deploy merge from carrying a
            # record that means nothing. Anything else in there (severity_map,
            # metric_item_overrides, collector_env) is real config and stays.
            if list(override) == ["enabled"] and override["enabled"] is True:
                overrides.pop(metric_code, None)
                changes.append(f"removed the now-empty metric_overrides.{metric_code} entry")
        if not override:
            overrides.pop(metric_code, None)
        # Nothing left behind that means "default", as metric-severity does: switching on a
        # metric of a record with no overrides wrote `"metric_overrides": {}` (2026-10-23).
        if not overrides:
            metrics_cfg.pop("metric_overrides", None)
        if enabled:
            report_policy = instance.get("report_policy")
            if isinstance(report_policy, dict):
                disabled_codes = report_policy.get("disabled_metric_codes")
                if isinstance(disabled_codes, list):
                    kept = [item for item in disabled_codes if str(item or "").strip().upper() != metric_code]
                    if len(kept) != len(disabled_codes):
                        report_policy["disabled_metric_codes"] = kept
                        changes.append(f"removed {metric_code} from report_policy.disabled_metric_codes")
                    # ["*"] keeps every metric of the server out of the alerts (ORD 552). Switching one metric on
                    # does not take the server off it - that is the operator's choice for the whole server - so
                    # it is said rather than done.
                    if [str(item or "").strip() for item in disabled_codes] == ["*"]:
                        warnings.append(f"note: report_policy.disabled_metric_codes is [\"*\"] on this target - "
                                        f"{metric_code} is collected but kept out of the alerts with every other "
                                        f"metric of it.")
        # Reported only when the call really did nothing: a metric already on whose stale
        # `disabled_reason` was just cleared has changed, and so has one taken off the report
        # list - saying otherwise sends the operator looking for a write that did happen.
        if already_in_state and not changes:
            warnings.append(f"{metric_code} is already {state} in metric_overrides — nothing to change.")
        if enabled:
            disabled_collectors = {
                str(item or "").strip().lower()
                for item in (metrics_cfg.get("disabled_collector_types") or [])
            }
            if disabled_collectors:
                warnings.append(
                    f"note: collector class(es) {sorted(disabled_collectors)} are still disabled on this "
                    f"target; if {metric_code} belongs to one of them it stays off until that class is re-enabled."
                )
        if not bool(metrics_cfg.get("enabled", True)):
            warnings.append("note: metrics.enabled is false for this target — nothing collects until 'all' is on.")
        scope_label = metric_code

    if changes:
        # In the file's own indent. A hard 1 rewrote every line of a 2-space file, and 49
        # remaps read as an 8,290-line diff (2026-10-19).
        _atomic_write(instances_path, _dump_json(data, indent=indent_of(instances_path, default=2)))

    return {
        "ok": True,
        "server_id": str(instance.get("server_id") or server_id),
        "scope": scope_label,
        "enabled": bool(enabled),
        "changed": bool(changes),
        "changes": changes,
        "warnings": warnings,
    }


#: Statuses a severity remap may name - ``lib.severity_map.STATUSES``, in the result vocabulary's order. A value the
#: map's reader would silently drop must be refused here instead, because a severity map that looks applied and is
#: not reads as "the downgrade did not work" and sends someone to the wrong file.
SEVERITY_STATUSES = tuple(status for status in metric_status.RESULT_STATUSES if status in severity_map.STATUSES)


def set_metric_severity_map(
    *,
    server_id: str,
    metric_code: str,
    severity_map: dict[str, str] | None,
    metric_item: str = "",
    note: str = "",
    data_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Remap one metric's statuses for one ``server_id`` in ``db_instances.json``.

    The write behind "this alert is real but nobody is going to act on it": a standing condition
    keeps being collected and keeps its history, and stops being an alert. It is the same
    ``severity_map`` the collector reads at
    ``metrics.metric_overrides.<CODE>.severity_map`` (or ``.metric_item_overrides.<item>`` when
    ``metric_item`` is given), applied *after* the metric has graded itself.

    Existed as a hand-edit of the JSON until 2026-08-11, when downgrading six standing conditions
    at once needed it seven times and this project's rule applied: a task that needs a throwaway
    script is a missing command. A hand-edit also skips the two checks below, both of which a
    typo silently defeats — an unknown ``metric_code`` and an unknown status are each accepted by
    the file and ignored by the collector.

    Passing ``severity_map=None`` (or an empty mapping) removes the remap and restores the
    metric's own grading.
    """
    answer = set_metric_severity_maps(
        [{"server_id": server_id, "metric_code": metric_code, "severity_map": severity_map,
          "metric_item": metric_item, "note": note}],
        data_dir=data_dir,
    )
    return answer["items"][0]


#: The fields one remap of a list may carry. `data_dir` is the list's, stated once beside it.
SEVERITY_ITEM_FIELDS = frozenset({"server_id", "metric_code", "metric_item", "severity_map", "note"})


def set_metric_severity_maps(items: Any, *, data_dir: str | Path | None = None) -> dict[str, Any]:
    """Several remaps of ``db_instances.json`` in one write: every one of them, or none.

    49 standing alerts were lowered on 2026-10-19 by 49 calls of the one-remap form, fed by a
    script - the missing command this is. Each remap is checked before anything is written, and
    the first that is refused names its place in the list and leaves the file as it was; a file
    half-changed by a list that stopped in the middle is a second job for whoever reads it.
    """
    if not isinstance(items, list) or not items:
        raise ConfigAdminError("items must be a non-empty list of remaps.")
    data_root = Path(data_dir).resolve() if data_dir else DEFAULT_DATA_DIR
    known_codes = known_metric_codes(data_root)
    instances_path = data_root / "db_instances.json"
    data = _read_json(instances_path)
    results: list[dict[str, Any]] = []
    for index, entry in enumerate(items):
        where = f"items[{index}]" if len(items) > 1 else ""
        try:
            if not isinstance(entry, dict):
                raise ConfigAdminError("a remap is an object.")
            unknown = sorted(set(entry) - SEVERITY_ITEM_FIELDS)
            if unknown:
                raise ConfigAdminError(f"unknown field(s) {unknown}; a remap takes {sorted(SEVERITY_ITEM_FIELDS)}.")
            results.append(_apply_severity_map(
                data,
                known_codes=known_codes,
                server_id=entry.get("server_id"),
                metric_code=entry.get("metric_code"),
                severity_map=entry.get("severity_map"),
                metric_item=str(entry.get("metric_item") or ""),
                note=str(entry.get("note") or ""),
            ))
        except ConfigAdminError as exc:
            raise ConfigAdminError(f"{where}: {exc}" if where else str(exc)) from None
    changed = any(result["changed"] for result in results)
    if changed:
        # In the file's own indent. A hard 1 rewrote every line of a 2-space file, and 49
        # remaps read as an 8,290-line diff (2026-10-19).
        _atomic_write(instances_path, _dump_json(data, indent=indent_of(instances_path, default=2)))
    return {"ok": True, "changed": changed, "items": results}


def _apply_severity_map(
    data: dict[str, Any],
    *,
    known_codes: set[str],
    server_id: Any,
    metric_code: Any,
    severity_map: Any,
    metric_item: str,
    note: str,
) -> dict[str, Any]:
    """One remap, applied to the loaded ``db_instances.json`` in memory; the caller writes."""
    server_id = str(server_id or "").strip()
    if not server_id:
        raise ConfigAdminError("server_id is required.")
    metric_code = str(metric_code or "").strip().upper()
    if not metric_code:
        raise ConfigAdminError("metric_code is required.")
    every_metric = metric_code == EVERY_METRIC
    if not every_metric and metric_code not in known_codes:
        raise ConfigAdminError(f"Unknown metric_code: {metric_code}")
    if every_metric and str(metric_item or "").strip():
        raise ConfigAdminError(
            f"metric_item scopes a remap to one item of one metric; with metric_code {EVERY_METRIC!r} "
            "there is no metric for it to be an item of.")
    if severity_map is not None and not isinstance(severity_map, dict):
        raise ConfigAdminError("severity_map is an object {from: to}, or null to remove the remap.")

    normalized: dict[str, str] = {}
    for source, destination in (severity_map or {}).items():
        src = str(source or "").strip().upper()
        dst = str(destination or "").strip().upper()
        src = "WARNING" if src == "WARN" else src
        dst = "WARNING" if dst == "WARN" else dst
        if src not in SEVERITY_STATUSES:
            raise ConfigAdminError(f"Unknown source status {source!r}; expected one of {list(SEVERITY_STATUSES)}.")
        if dst not in SEVERITY_STATUSES:
            raise ConfigAdminError(f"Unknown target status {destination!r}; expected one of {list(SEVERITY_STATUSES)}.")
        normalized[src] = dst

    instances = data.get("db_instances")
    if not isinstance(instances, list):
        raise ConfigAdminError("db_instances.json has no db_instances list.")
    instance = next(
        (item for item in instances
         if isinstance(item, dict) and str(item.get("server_id") or "").strip().lower() == server_id.lower()),
        None,
    )
    if instance is None:
        raise ConfigAdminError(f"Unknown server_id: {server_id}")

    metrics_cfg = instance.setdefault("metrics", {})
    if not isinstance(metrics_cfg, dict):
        raise ConfigAdminError(f"{server_id}: metrics is not an object.")
    if every_metric:
        return _apply_target_severity_map(instance, metrics_cfg, server_id=server_id,
                                          normalized=normalized, note=note)
    overrides = metrics_cfg.setdefault("metric_overrides", {})
    if not isinstance(overrides, dict):
        raise ConfigAdminError(f"{server_id}: metrics.metric_overrides is not an object.")
    override = overrides.setdefault(metric_code, {})
    if not isinstance(override, dict):
        raise ConfigAdminError(f"{server_id}: metric_overrides.{metric_code} is not an object.")

    item = str(metric_item or "").strip()
    if item:
        item_overrides = override.setdefault("metric_item_overrides", {})
        if not isinstance(item_overrides, dict):
            raise ConfigAdminError(f"{server_id}: {metric_code}.metric_item_overrides is not an object.")
        holder = item_overrides.setdefault(item, {})
        if not isinstance(holder, dict):
            raise ConfigAdminError(f"{server_id}: {metric_code}.metric_item_overrides.{item} is not an object.")
        scope_label = f"{metric_code}[{item}]"
    else:
        holder = override
        scope_label = metric_code

    previous = holder.get("severity_map") if isinstance(holder.get("severity_map"), dict) else {}
    changes: list[str] = []
    if normalized:
        if previous != normalized:
            holder["severity_map"] = normalized
            changes.append(f"{scope_label}.severity_map: {previous or 'none'} -> {normalized}")
        if note:
            # Why, next to what — the note is read back through Telegram and by whoever finds this
            # entry months later wondering whether the condition was fixed or just silenced.
            if holder.get("_note") != note:
                holder["_note"] = note
                changes.append(f"{scope_label}._note set")
    else:
        if previous:
            holder.pop("severity_map", None)
            holder.pop("_note", None)
            changes.append(f"{scope_label}.severity_map removed (was {previous})")
        # Leave nothing behind that means "default": an empty override is a record the deploy
        # merge would carry and a reader would have to interpret.
        if item and not holder:
            override["metric_item_overrides"].pop(item, None)
            if not override["metric_item_overrides"]:
                override.pop("metric_item_overrides", None)
        if not override:
            overrides.pop(metric_code, None)
        if not overrides:
            metrics_cfg.pop("metric_overrides", None)

    return {
        "ok": True,
        "server_id": str(instance.get("server_id") or server_id),
        "metric_code": metric_code,
        "metric_item": item,
        "severity_map": normalized,
        "changed": bool(changes),
        "changes": changes,
    }


#: The metric_code that remaps every metric of one server at once: `metrics.severity_map`.
EVERY_METRIC = "*"


def _apply_target_severity_map(
    instance: dict[str, Any],
    metrics_cfg: dict[str, Any],
    *,
    server_id: str,
    normalized: dict[str, str],
    note: str,
) -> dict[str, Any]:
    """The target-level ``metrics.severity_map``: under every metric's own map, which still wins.

    For a server whose every alert is expected - a lab VM the operator has switched off answers
    each metric with a connect failure (2026-10-22, two lab VMs). The collector has
    read this map since 2026-07 (``lib.severity_map.resolve`` since 2.4.0.3, for alerts only) and no command
    wrote it, so the choice was a hand-edit or one remap per metric code - and a remap per code
    leaves every metric added later alerting again. The note gets its own key rather than
    ``_note``: beside ``enabled`` and ``collector_env`` a bare ``_note`` would say nothing about
    what it explains, and removing the map must not remove a note about something else.
    """
    previous = metrics_cfg.get("severity_map") if isinstance(metrics_cfg.get("severity_map"), dict) else {}
    changes: list[str] = []
    if normalized:
        if previous != normalized:
            metrics_cfg["severity_map"] = normalized
            changes.append(f"metrics.severity_map: {previous or 'none'} -> {normalized}")
        if note and metrics_cfg.get("severity_map_note") != note:
            metrics_cfg["severity_map_note"] = note
            changes.append("metrics.severity_map_note set")
    elif previous or "severity_map_note" in metrics_cfg:
        metrics_cfg.pop("severity_map", None)
        metrics_cfg.pop("severity_map_note", None)
        changes.append(f"metrics.severity_map removed (was {previous or 'none'})")
    return {
        "ok": True,
        "server_id": str(instance.get("server_id") or server_id),
        "metric_code": EVERY_METRIC,
        "metric_item": "",
        "severity_map": normalized,
        "changed": bool(changes),
        "changes": changes,
    }


def set_instance_active(*, server_id: str, active: Any, data_dir: str | Path | None = None) -> dict[str, Any]:
    """Switch one ``server_id`` in ``db_instances.json`` on or off for every app: its ``active``.

    ``metrics.enabled`` is the metrics app's own switch under it (``metric-toggle``); this is the
    record's. Turning the ``.251`` lab instances on for 0.30.0's soak (2026-10-19) found no command
    for it - ``instance-add`` with ``replace`` rewrites the whole record and its credential.
    Only ``active`` is written: the standard name wins over the older ``enabled`` wherever both
    are read (``lib.target_flags.is_target_enabled``).
    """
    server_id = str(server_id or "").strip()
    if not server_id:
        raise ConfigAdminError("server_id is required.")
    if not isinstance(active, bool):
        raise ConfigAdminError("active is required: true or false.")
    data_root = Path(data_dir).resolve() if data_dir else DEFAULT_DATA_DIR
    instances_path = data_root / "db_instances.json"
    data = _read_json(instances_path)
    instances = data.get("db_instances")
    if not isinstance(instances, list):
        raise ConfigAdminError("db_instances.json has no db_instances list.")
    instance = next(
        (item for item in instances
         if isinstance(item, dict) and str(item.get("server_id") or "").strip().lower() == server_id.lower()),
        None,
    )
    if instance is None:
        raise ConfigAdminError(f"Unknown server_id: {server_id}")
    # The value every reader sees, the older `enabled` included: a record that says it only under
    # that name and already means `active` is not changed, and not reported as changed.
    previous = is_target_enabled(instance)
    changes: list[str] = []
    warnings: list[str] = []
    if previous is not active or ("active" in instance and instance["active"] is not active):
        instance["active"] = active
        changes.append(f"active: {previous} -> {active}")
        _atomic_write(instances_path, _dump_json(data, indent=indent_of(instances_path, default=2)))
    metrics_cfg = instance.get("metrics")
    if active and isinstance(metrics_cfg, dict) and metrics_cfg.get("enabled") is False:
        warnings.append("note: metrics.enabled is false for this target - nothing collects until "
                        "metric-toggle switches scope 'all' on.")
    return {
        "ok": True,
        "server_id": str(instance.get("server_id") or server_id),
        "active": active,
        "changed": bool(changes),
        "changes": changes,
        "warnings": warnings,
    }


#: An environment variable's name, as a collector script reads it.
_ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")
#: Words a name carrying a secret has. collector_env is committed config; a passphrase belongs in
#: env_secrets, which maps the variable to a ref in the encrypted store.
_SECRET_WORDS = ("PASSWORD", "PASSWD", "SECRET", "TOKEN", "PASSPHRASE", "PRIVATE_KEY", "API_KEY")


def set_metric_collector_env(
    *, server_id: str, env: Any, metric_code: str = "", data_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Set or remove variables of one ``server_id``'s ``metrics.collector_env`` in ``db_instances.json``.

    The inputs a collector script reads from its target - a folder, a service list, a port. With
    ``metric_code`` the variables go to that metric's own block
    (``metric_overrides.<CODE>.collector_env``), which wins over the target's. A value of ``None``
    removes the variable. The `.251` PostgreSQL lab read *never backed up* for a day because its
    record named no ``PG_BACKUP_DIR`` (2026-10-19, item 1.183): the folder is the metrics app's
    own input, stated in its own configuration, and there was no command to state it.
    """
    server_id = str(server_id or "").strip()
    if not server_id:
        raise ConfigAdminError("server_id is required.")
    if not isinstance(env, dict) or not env:
        raise ConfigAdminError("env is required: an object {NAME: value}, a value of null removing NAME.")
    for name, value in env.items():
        if not isinstance(name, str) or not _ENV_NAME.match(name):
            raise ConfigAdminError(f"{name!r} is not a variable name (A-Z, 0-9 and _, not starting with a digit).")
        if any(word in name for word in _SECRET_WORDS):
            raise ConfigAdminError(f"{name} names a secret: collector_env is committed config - map it in "
                                   "metrics.env_secrets to a ref in the encrypted store instead.")
        if value is not None and not (isinstance(value, str) and value.strip()):
            raise ConfigAdminError(f"{name}: a value is non-empty text, or null to remove it.")
    data_root = Path(data_dir).resolve() if data_dir else DEFAULT_DATA_DIR
    metric_code = str(metric_code or "").strip().upper()
    if metric_code and metric_code not in known_metric_codes(data_root):
        raise ConfigAdminError(f"Unknown metric_code: {metric_code}")
    instances_path = data_root / "db_instances.json"
    data = _read_json(instances_path)
    instances = data.get("db_instances")
    if not isinstance(instances, list):
        raise ConfigAdminError("db_instances.json has no db_instances list.")
    instance = next(
        (item for item in instances
         if isinstance(item, dict) and str(item.get("server_id") or "").strip().lower() == server_id.lower()),
        None,
    )
    if instance is None:
        raise ConfigAdminError(f"Unknown server_id: {server_id}")
    metrics_cfg = instance.setdefault("metrics", {})
    if not isinstance(metrics_cfg, dict):
        raise ConfigAdminError(f"{server_id}: metrics is not an object.")
    if metric_code:
        overrides = metrics_cfg.setdefault("metric_overrides", {})
        holder = overrides.setdefault(metric_code, {}) if isinstance(overrides, dict) else None
        scope_label = f"metric_overrides.{metric_code}.collector_env"
    else:
        holder = metrics_cfg
        scope_label = "collector_env"
    if not isinstance(holder, dict):
        raise ConfigAdminError(f"{server_id}: the block holding {scope_label} is not an object.")
    current = holder.get("collector_env")
    if current is not None and not isinstance(current, dict):
        raise ConfigAdminError(f"{server_id}: {scope_label} is not an object.")
    current = dict(current or {})
    changes: list[str] = []
    for name, value in env.items():
        if value is None:
            if name in current:
                changes.append(f"{scope_label}.{name} removed (was {current.pop(name)!r})")
        elif current.get(name) != value:
            changes.append(f"{scope_label}.{name}: {current.get(name)!r} -> {value!r}")
            current[name] = value
    if changes:
        if current:
            holder["collector_env"] = current
        else:
            holder.pop("collector_env", None)
        # Leave nothing behind that means "default", as metric-severity does.
        if metric_code and not holder:
            metrics_cfg["metric_overrides"].pop(metric_code, None)
            if not metrics_cfg["metric_overrides"]:
                metrics_cfg.pop("metric_overrides", None)
        _atomic_write(instances_path, _dump_json(data, indent=indent_of(instances_path, default=2)))
    elif metric_code and not holder:
        metrics_cfg["metric_overrides"].pop(metric_code, None)
        if not metrics_cfg["metric_overrides"]:
            metrics_cfg.pop("metric_overrides", None)
    return {
        "ok": True,
        "server_id": str(instance.get("server_id") or server_id),
        "metric_code": metric_code,
        "collector_env": current,
        "changed": bool(changes),
        "changes": changes,
    }


class _Parser(argparse.ArgumentParser):
    """An argparse parser whose rejections are catchable instead of fatal.

    Stock argparse answers a bad value by printing usage to **stderr** and raising ``SystemExit``,
    which through the CLI means the caller gets exit 2 and no JSON at all — indistinguishable from
    a process that crashed. Every other refusal this module makes is a response object, and a
    caller must not need a second way to read one. ``--help`` is unaffected: help exits through
    ``print_help``, not through ``error``.

    Subparsers inherit this: ``add_subparsers`` defaults ``parser_class`` to ``type(self)``, so
    ``add-sql``'s own twenty-five options refuse the same way the top level does.
    """

    def error(self, message: str):  # noqa: D102 - argparse's contract, not ours.
        raise ConfigAdminError(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="dbabrain.common.cli",
                     description="Register a new SQL task and (by default) enable it.")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add-sql", help="Add a single-script SQL task + target.")
    add.add_argument("--db-type", required=True, choices=SQL_TASK_DB_TYPES)
    add.add_argument("--server-id", required=True)
    # `--display-name` since 0.22.0; `--sql-name` (and the JSON key `sql_name`) still work.
    add.add_argument("--display-name", "--sql-name", dest="sql_name", required=True)
    src = add.add_mutually_exclusive_group(required=True)
    src.add_argument("--sql-file", help="Path to a .sql file whose contents to register.")
    src.add_argument("--sql-text", help="Inline SQL text to register.")
    add.add_argument("--instance-name")
    add.add_argument("--service-name")
    add.add_argument("--database-name")
    add.add_argument("--credential-name", help="Required: the login in users.json the task runs with.")
    add.add_argument("--from-day", type=int)
    add.add_argument("--to-day", type=int)
    add.add_argument("--from-hour", type=int)
    add.add_argument("--to-hour", type=int)
    add.add_argument("--repeat-interval", type=int)
    add.add_argument("--timeout", type=int)
    add.add_argument("--inactive", action="store_true", help="Register but leave active=false.")
    add.add_argument("--manual-only", action="store_true",
                     help="Shortcut for --repeat-interval -1: never run on the schedule, only a "
                          "forced run (run-sql-id --force / /spbot_run_sql_task). Stays listed "
                          "and active.")
    add.add_argument("--output", choices=OUTPUT_FORMATS, default="none",
                     help="What to do with the result set: xlsx (send a workbook), plain (rows "
                          "as text in the message), none (status only). Default: none.")
    add.add_argument("--output-chat", choices=_SQL_TASK_CHAT_CHOICES, default=None,
                     help="Notify level the result is delivered to (default: none - it then goes "
                          "where --logging-chat does).")
    # Telegram routing for the run/error notifications (object-form logging_on_run/alert_on_error).
    add.add_argument("--notify-chat", choices=_SQL_TASK_CHAT_CHOICES,
                     help="Shortcut: route BOTH the run log and the error alert to this notify level.")
    add.add_argument("--logging-chat", choices=_SQL_TASK_CHAT_CHOICES, default=None,
                     help="Notify level for the run start/finish log (default: none - not sent "
                          "until one is named).")
    add.add_argument("--error-chat", choices=_SQL_TASK_CHAT_CHOICES, default=None,
                     help="Notify level for the failure alert (default: none - not sent until one "
                          "is named).")
    add.add_argument("--logging-chat-id", default=None,
                     help="Explicit chat_id override for the run log (wins over --logging-chat).")
    add.add_argument("--error-chat-id", default=None,
                     help="Explicit chat_id override for the error alert (wins over --error-chat).")
    add.add_argument("--no-logging-on-run", dest="logging_on_run", action="store_false",
                     help="Do not send a Telegram log on run start/finish.")
    add.add_argument("--no-alert-on-error", dest="alert_on_error", action="store_false",
                     help="Do not send a Telegram alert on failure.")
    add.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))

    toggle = sub.add_parser("metric-toggle", help="Enable/disable metrics for one server_id in db_instances.json.")
    toggle.add_argument("--server-id", required=True)
    toggle.add_argument("--state", required=True, choices=["on", "off"])
    toggle.add_argument("--scope", required=True,
                        help="all | collector:<sql|cmd|docker|k8s> | <METRIC_CODE>")
    toggle.add_argument("--reason", default=None,
                        help="With state off, at any scope: why it is off (kept with the date it went off).")
    toggle.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    return parser


ADD_SQL_USAGE = (
    "usage: python -m dbabrain.common.cli add-sql <json>|@<file>|-\n"
    "\n"
    'Register a SQL task + target and (by default) enable it:\n'
    '  {"db_type": "sqlserver", "server_id": "ACME-192-0-2-115",\n'
    '   "credential_name": "<the login in users.json it runs with>",\n'
    '   "display_name": "index_fragmentation", "sql_file": "assets/tasks/frag.sql"}\n'
    "\n"
    "Every --flag documented by `add-sql --help` is a key here, without the leading dashes\n"
    "and with underscores: --server-id -> \"server_id\". Store-true flags take true/false.\n"
    "\n"
    "Legacy form (still accepted): add-sql --db-type ... --server-id ...\n"
)

METRIC_TOGGLE_USAGE = (
    "usage: python -m dbabrain.common.cli metric-toggle <json>|@<file>|-\n"
    "\n"
    'Enable or disable metric collection for one server_id:\n'
    '  {"server_id": "ACME-192-0-2-115", "state": "off", "scope": "collector:cmd"}\n'
    "\n"
    "Fields:\n"
    "  server_id  (required) the instance to toggle, as written in db_instances.json\n"
    "  state      (required) on | off\n"
    "  scope      (required) all | collector:<sql|cmd|docker|k8s> | <METRIC_CODE>\n"
    "  reason     with state off and a METRIC_CODE: why it is off, written as the override's\n"
    "             disabled_reason (switching the metric on clears it)\n"
    "  data_dir   folder holding db_instances.json (default: data/)\n"
    "\n"
    "Legacy form (still accepted): metric-toggle --server-id ... --state off --scope all\n"
)


def _argv_from_request(parser: argparse.ArgumentParser, command: str, request: dict[str, Any]) -> list[str]:
    """Turn a JSON request object into the flags this command's parser already understands.

    The alternative — reading the object directly in ``main`` — means restating every default,
    choice list and required-field rule a second time, and the two copies drift the first time
    a flag is added. Translating instead means the object form and the flag form cannot
    disagree: there is still exactly one parser, and ``add-sql``'s twenty-five options keep
    their validation for free.

    Keys are the flag names without dashes (``sql_name`` for ``--sql-name``). Store-true and
    store-false flags take a JSON boolean and emit the flag only when it would change
    anything, which is why ``no_logging_on_run`` is spelled ``logging_on_run: false`` — the
    key names the setting, not the flag that happens to turn it off.
    """
    subparser = None
    for action in parser._actions:  # noqa: SLF001 - argparse exposes subparsers no other way.
        if isinstance(action, argparse._SubParsersAction):  # noqa: SLF001
            subparser = action.choices.get(command)
            break
    if subparser is None:
        raise ConfigAdminError(f"Unknown command: {command}")

    # A key is a flag's dest or any of its spellings. `add-sql`'s name is `--display-name` since
    # 0.22.0 and its dest is still `sql_name`: keyed by dest alone, `display_name` - the field the
    # reference documents and the Telegram command sends - was refused as unknown, and registering
    # SQL from the bot failed every time (0.25.0, 1.66). A `--no-` spelling is not a key: it
    # stores the opposite of the value it would be given.
    by_dest: dict[str, argparse.Action] = {}
    for action in subparser._actions:  # noqa: SLF001
        if not action.option_strings:
            continue
        by_dest[action.dest] = action
        for option in action.option_strings:
            if option.startswith("--") and not option.startswith("--no-"):
                by_dest.setdefault(option[2:].replace("-", "_"), action)
    argv: list[str] = [command]
    unknown: list[str] = []
    for raw_key, value in request.items():
        dest = str(raw_key).replace("-", "_")
        action = by_dest.get(dest)
        if action is None:
            unknown.append(str(raw_key))
            continue
        flag = action.option_strings[0]
        if isinstance(action, argparse._StoreTrueAction):  # noqa: SLF001
            if bool(value):
                argv.append(flag)
        elif isinstance(action, argparse._StoreFalseAction):  # noqa: SLF001
            # `logging_on_run: false` -> emit `--no-logging-on-run`; true is already the default.
            if not bool(value):
                argv.append(flag)
        elif value is not None:
            argv.extend([flag, str(value)])
    if unknown:
        # Refuse rather than ignore: a misspelled key in a request object is invisible
        # otherwise, and the task would be registered with a silently missing setting.
        raise ConfigAdminError(
            f"Unknown field(s) for {command}: {', '.join(sorted(unknown))}. "
            f"Valid fields: {', '.join(sorted(by_dest))}."
        )
    return argv


def main(argv: list[str] | None = None) -> int:
    """``add-sql`` / ``metric-toggle``, answering in the shared response envelope.

    **The envelope arrived on 2026-08-15**, when the Telegram app stopped importing this module
    and started calling the CLI. Until then both commands printed their bare result dict on
    success and an ``ERROR:`` line on *stderr* with exit 2 on failure — the exact split
    ``lib/response.py`` forbids, and unusable from a caller that has only stdout: a failure
    produced no JSON at all, so the app could not tell "the task was not registered" from "the
    process did not start". Nothing parsed the old shape (checked across ``data/``, the app
    commands and the tests), so the change cost no caller.
    """
    argv = list(sys.argv[1:] if argv is None else argv)
    operation = argv[0] if argv else "config-admin"
    # The JSON-object form. A leading `{`, `@` or `-` cannot begin any flag form, so the two
    # are told apart without a mode switch. See dbabrain.common.cli._optional_json_request.
    if len(argv) >= 2 and looks_like_json_request(argv[1]):
        from dbabrain.common.cli import _read_json_request

        usage = ADD_SQL_USAGE if argv[0] == "add-sql" else METRIC_TOGGLE_USAGE
        request, code = _read_json_request(argv[1], usage)
        if request is None:
            return code
        try:
            argv = _argv_from_request(_build_parser(), argv[0], request)
        except ConfigAdminError as exc:
            return response.emit(response.fail(operation, str(exc)))

    try:
        args = _build_parser().parse_args(argv)
    except ConfigAdminError as exc:
        return response.emit(response.fail(operation, str(exc)))
    if args.command == "add-sql":
        if args.sql_file:
            try:
                sql_bytes = Path(args.sql_file).read_bytes()
            except OSError as exc:
                # An unreadable --sql-file used to traceback, which through the CLI means a
                # caller gets no JSON and cannot tell it apart from a crashed process.
                return response.emit(response.fail("add-sql", f"sql_file: {exc}"))
            sql_text = None
        else:
            sql_bytes = None
            sql_text = args.sql_text
        window = {k: v for k, v in {
            "from_day": args.from_day, "to_day": args.to_day,
            "from_hour": args.from_hour, "to_hour": args.to_hour,
            "repeat_interval": args.repeat_interval, "timeout": args.timeout,
        }.items() if v is not None}
        # --notify-chat is a shortcut that routes both notifications to one level.
        logging_chat = args.notify_chat or args.logging_chat
        error_chat = args.notify_chat or args.error_chat
        try:
            result = add_sql_task(
                db_type=args.db_type, server_id=args.server_id, sql_name=args.sql_name,
                sql_text=sql_text, sql_bytes=sql_bytes,
                instance_name=args.instance_name, service_name=args.service_name,
                database_name=args.database_name, credential_name=args.credential_name,
                time_window=window or None, active=not args.inactive,
                manual_only=args.manual_only, output=args.output,
                output_chat=args.output_chat or "",
                logging_on_run=args.logging_on_run, alert_on_error=args.alert_on_error,
                logging_chat=logging_chat, error_chat=error_chat,
                logging_chat_id=args.logging_chat_id, error_chat_id=args.error_chat_id,
                data_dir=args.data_dir,
            )
        except (ConfigAdminError, OSError) as exc:
            return response.emit(response.fail("add-sql", str(exc)))
        return response.emit(response.ok(
            "add-sql",
            message=(f"Registered {result['sql_code']} (sql_id {result['sql_id']}) "
                     f"on {result['server_id']}, script {result['script_path']}."
                     + "".join(f" WARNING: {w}" for w in result["warnings"])),
            data=result,
        ))
    if args.command == "metric-toggle":
        try:
            result = set_metric_toggle(
                server_id=args.server_id,
                scope=args.scope,
                enabled=args.state == "on",
                reason=args.reason,
                data_dir=args.data_dir,
            )
        except ConfigAdminError as exc:
            return response.emit(response.fail("metric-toggle", str(exc)))
        changed = "changed" if result.get("changed") else "no change"
        return response.emit(response.ok(
            "metric-toggle",
            message=(f"{result.get('server_id')} scope {result.get('scope')} "
                     f"-> {args.state}: {changed}."),
            data=result,
        ))
    return response.emit(response.fail(operation, f"Unknown command: {args.command}"))


if __name__ == "__main__":
    raise SystemExit(main())
