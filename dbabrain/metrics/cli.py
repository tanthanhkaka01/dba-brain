from __future__ import annotations
from dbabrain.lib.metric_score import target_score as _target_score  # noqa: F401 - one definition

import argparse
import re
import sys
import time
from datetime import datetime, timezone

from dbabrain.db import another_pass
from dbabrain.lib import app_timeout, severity_map
from dbabrain.lib.policy_engine import status_rank
from dbabrain.lib.timezone import format_display_text
from dbabrain.lib.secret_text import add_key_argument, set_key_env
from dbabrain.db.metric_definitions import definition_supports_db_type
from dbabrain.db.metric_results import rows_by_target
from dbabrain.lib.config import DEFAULT_CONFIG_PATH, DbaBrainConfig, load_config, resolve_config_path
from dbabrain.lib.stdout_lines import line_by_line
from dbabrain.logging_ops import log_command_failure, log_event, log_function_call, setup_app_logger
from dbabrain.logging_ops.runtime_stdout import patch_stdout
from dbabrain.metrics.batch import Processes
from dbabrain.metrics.collector import collect_metrics
from dbabrain.metrics.definitions import DEFAULT_DEFINITIONS_PATH, load_batch_workers, load_metric_definitions
from dbabrain.metrics.models import CollectSummary
from dbabrain.metrics.storage import MetricStore
from dbabrain.metrics.targets import DEFAULT_DATA_DIR, load_metric_targets, resolve_metric_target


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="dbabrain metrics collection and reporting.")
    parser.add_argument("--config", default=None, help="Path to config JSON. Defaults to config.metrics.json or config.json.")
    add_key_argument(parser)
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="Collect database metrics.")
    collect.add_argument("--db-type", choices=["sqlserver", "oracle", "mysql", "postgresql", "postgres"])
    collect.add_argument("--target-id")
    collect.add_argument("--target-ip")
    collect.add_argument("--metric-code")
    collect.add_argument("--dry-run", action="store_true")
    collect.add_argument("--force", action="store_true", help="Collect even when the metric interval has not elapsed.")
    collect.add_argument("--include-windowed", action="store_true", help="Also collect the metrics whose time_window confines them to certain hours (DBCC CHECKDB, index fragmentation, restore validation ...). Off by default: --force means 'never mind the interval', not 'never mind the window', and those metrics are windowed precisely to keep them off a production instance in the daytime.")
    collect.add_argument(
        "--test-run", action="store_true",
        help="Try the metrics on ONE target named by --target-id or --target-ip - even one switched "
             "off in the inventory, such as a lab - and print every row they return. Nothing is "
             "written to the store and nothing is sent; the interval does not apply. How a metric "
             "is tested on an engine version the estate does not run yet.")
    collect.add_argument("--archive-days", type=int,
                         help="For this run alone: move metric rows older than N days into metric_results_archive before "
                              "collecting. Left out, the age is metric_results_archive_after_seconds of store_config.json.")

    latest = subparsers.add_parser("latest", help="Show latest metric results.")
    latest.add_argument("--limit", type=int, default=50)
    latest.add_argument("--status")
    latest.add_argument("--importance-min", type=int)
    latest.add_argument("--target-id")
    latest.add_argument("--metric-code")

    report = subparsers.add_parser("report", help="Show latest metrics as a Markdown pivot table.")
    report.add_argument("--db-type", choices=["sqlserver", "oracle", "mysql", "postgresql", "postgres"])
    report.add_argument("--target-id")
    report.add_argument("--metric-code")

    summary = subparsers.add_parser("summary", aliases=["daily-summary"], help="Show a human daily metrics summary.")
    summary.add_argument("--run-id", type=int)
    summary.add_argument("--db-type", choices=["sqlserver", "oracle", "mysql", "postgresql", "postgres"])
    summary.add_argument("--target-id")
    summary.add_argument("--limit", type=int, default=20)

    health = subparsers.add_parser("health-summary", help="Show one health line per target.")
    health.add_argument("--run-id", type=int)
    health.add_argument("--db-type", choices=["sqlserver", "oracle", "mysql", "postgresql", "postgres"])
    health.add_argument("--target-id")

    summary_latest = subparsers.add_parser(
        "summary-latest",
        aliases=["latest-summary"],
        help="Show a human summary from latest result per target and metric.",
    )
    summary_latest.add_argument("--db-type", choices=["sqlserver", "oracle", "mysql", "postgresql", "postgres"])
    summary_latest.add_argument("--target-id")
    summary_latest.add_argument("--limit", type=int, default=20)

    health_latest = subparsers.add_parser(
        "health-summary-latest",
        aliases=["latest-health-summary"],
        help="Show one health line per target from latest result per target and metric.",
    )
    health_latest.add_argument("--db-type", choices=["sqlserver", "oracle", "mysql", "postgresql", "postgres"])
    health_latest.add_argument("--target-id")

    # 2.1: one call switches a definition's `active` in every copy that is in step.
    switch = subparsers.add_parser(
        "definition-active",
        help="Switch metric definitions on or off: this node's file, and the example and shipped catalogue "
             "where they are in step (see --help).")
    switch.add_argument("request", nargs="?",
                        help="A JSON object, @path/to/file.json, or - to read stdin. Omit for the full help.")

    own = subparsers.add_parser(
        "own-files", help="The metric files of this node's assets/metrics, what each is to the package's of the same path, and the way to take one out.")
    own.add_argument("--remove", action="append", default=[], metavar="PATH", help="Take this one out, so that the package's is read. Several times for several.")
    own.add_argument("--apply", action="store_true", help="Do it. Without it --remove only says what it would do.")
    own.add_argument("--also-different", action="store_true", help="With --remove: also one that says something else than the package's.")
    own.add_argument("--hiding", action="store_true", help="One line, only when one stands in front of a file of the package that says something else.")

    alert = subparsers.add_parser("alert-summary", help="Generate Telegram-ready alert summary.")
    alert.add_argument("--run-id", type=int)
    alert.add_argument("--importance-min", type=int, default=4)
    alert.add_argument("--include-warning", action="store_true")
    alert.add_argument("--include-ok", default="false")

    return parser.parse_args(argv)


def _definition_active(args) -> int:
    """``definition-active`` - a config write, so no store, no logger: the answer is the envelope."""
    import json

    from dbabrain.lib import response
    from dbabrain.lib.json_io import read_json_request
    from dbabrain.metrics import definition_active

    if not args.request:
        sys.stdout.write(definition_active.USAGE)
        return 2
    try:
        outcome = definition_active.set_definitions_active(read_json_request(args.request))
    except ValueError as exc:      # DefinitionActiveError, or a request that is not JSON
        result = response.fail(args.command, str(exc))
    else:
        state = "on" if outcome["active"] else "off"
        result = response.ok(
            args.command, data=outcome,
            message=(f"switched {state}: {', '.join(outcome['changed'])} in {', '.join(outcome['in_step'])}"
                     if outcome["changed"] else f"already {state}: nothing changed")
            + (f"; left: {', '.join(item['copy'] for item in outcome['left'])}" if outcome["left"] else ""))
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return response.exit_code(result)


def _own_files(args: argparse.Namespace) -> int:
    """``own-files`` - files alone: no store, no configuration."""
    from dbabrain.lib import errors
    from dbabrain.metrics import own_files

    if args.hiding:
        line = own_files.hiding(own_files.survey())
        if line:
            print(line)
        return 0
    if not args.remove:
        found = own_files.survey()
        for item in found:
            print(f"{item['path']}: {own_files.said(item['state'])}")
        print(f"{len(found)} file(s) under assets/metrics" + ("; --remove PATH --apply takes one out" if found else ""))
        return 0
    try:
        done = own_files.remove(args.remove, apply=args.apply, also_different=args.also_different)
    except errors.Refused as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    for item in done:
        print(f"{item['path']}: {'taken out' if item['removed'] else 'would be taken out (--apply does it)'}; the package's is read from the next collection on")
    return 0


def _collect(args: argparse.Namespace, *, config: DbaBrainConfig, logger: object) -> int:
    """``collect``: one pass - or, where the scheduler started this process, pass after pass while there is work.

    A pass on a busy estate ends with the next metrics already due. The process went all the same, and the
    scheduler started another - this tool again, and a ``metric-batch`` process for each its batches wanted -
    six a pass and a hundred a minute on the worker, with as much CPU in the starts as in the statements. Now
    it begins the next pass itself, with the processes it keeps: for no longer than the node states
    (``collection.collect_process_seconds``), only after a pass that ran something, and only where the scheduler
    would have started one (``db.another_pass``). Each pass reads the node's files afresh and has a run row of its
    own, as a process a pass had.
    """
    target_id = _resolve_target_id_arg(target_ip=args.target_ip, target_id=args.target_id, db_type=args.db_type,
                                       include_switched_off=bool(args.test_run))
    asked = bool(args.dry_run or args.test_run or target_id or args.metric_code)
    processes = Processes()
    try:
        while True:
            pass_started = datetime.now(timezone.utc)
            summary = collect_metrics(
                config=config,
                db_type=args.db_type,
                target_id=target_id,
                metric_code=args.metric_code,
                dry_run=bool(args.dry_run),
                force=bool(args.force),
                include_windowed=bool(args.include_windowed),
                archive_after_seconds=None if args.archive_days is None else int(args.archive_days) * 86400,
                test_run=bool(args.test_run),
                processes=processes,
            )
            if summary.run_id is None and summary.target_count and not asked:
                # The daemon starts this every second (APP-METRICS is async since 0.30.0) and many
                # passes find nothing due. Sixteen summary lines a second of nothing would bury the
                # passes that ran - an idle run of APP-SQL_TASKS prints nothing either.
                return 0
            log_event(
                logger,
                level="logging",
                message=(
                    "Metric collect finished. "
                    f"run_id={summary.run_id} targets={summary.target_count} "
                    f"metrics={summary.metric_count} executed={summary.executed_count} "
                    f"skipped_interval={summary.skipped_interval_count} "
                    f"skipped_claimed={summary.skipped_claimed_count} "
                    f"disabled={summary.disabled_count} "
                    f"results={summary.result_count} ok={summary.ok_count} errors={summary.error_count} "
                    f"warnings={summary.warning_count} critical={summary.critical_count} "
                    f"no_data={summary.no_data_count} duration_seconds={summary.duration_seconds}"
                ),
            )
            _print_collect_summary(summary)
            if args.test_run and summary.unreachable:
                return 1
            if asked or args.force or summary.run_id is None or not _goes_on(config, summary, pass_started):
                return 0
            config = load_config(resolve_config_path("metrics", args.config))
    finally:
        processes.close()


def _goes_on(config: DbaBrainConfig, summary: CollectSummary, pass_started: datetime) -> bool:
    """Whether this process begins another pass (:func:`_collect`)."""
    gone = time.monotonic() - app_timeout.PROCESS_STARTED
    if gone >= load_batch_workers().process_seconds:
        return False
    limit = app_timeout.timeout_seconds()
    if limit is not None and limit - gone < summary.longest_timeout:
        # The scheduler stops this process at its command's timeout, counted from its start: a pass begun now
        # could not give the slowest metric the time a process of its own would.
        return False
    try:
        return not another_pass.refusal(config, pass_started=pass_started)
    except Exception:  # noqa: BLE001 - see below
        # The question could not be asked: the store is away, a file does not read. This pass is done and says so;
        # the process the scheduler starts next meets the same thing and says it, as it always did.
        return False


def main(argv: list[str]) -> int:
    line_by_line()
    args = parse_args(argv)
    set_key_env(args.key, args.key_base64)
    if args.command == "definition-active":
        return _definition_active(args)
    if args.command == "own-files":
        return _own_files(args)
    logger = None
    try:
        config = load_config(resolve_config_path("metrics", args.config))
        patch_stdout(config.log_dir / "metrics_runtime.log", app_name="metrics")
        logger = setup_app_logger(config, app_name="metrics", enable_telegram_alerts=False, enable_console=False)
        log_function_call(logger, function_name=f"metrics.{args.command}")
        if args.command == "collect":
            return _collect(args, config=config, logger=logger)
        store = MetricStore.from_config(config)
        if args.command == "latest":
            rows = store.fetch_latest_results(
                limit=args.limit,
                status=args.status,
                importance_min=args.importance_min,
                target_id=args.target_id,
                metric_code=args.metric_code,
            )
            print(_format_latest_table(rows))
            return 0
        if args.command == "report":
            definitions = load_metric_definitions(DEFAULT_DEFINITIONS_PATH, active_only=True)
            if args.db_type:
                definitions = [definition for definition in definitions if definition_supports_db_type(definition, args.db_type)]
            targets = load_metric_targets(data_dir=DEFAULT_DATA_DIR, db_type=args.db_type, target_id=args.target_id)
            rows = store.fetch_latest_report_results(
                db_type=args.db_type,
                target_id=args.target_id,
                metric_code=args.metric_code,
                metric_codes={definition.metric_code for definition in definitions},
            )
            print(_format_report_table(rows, definitions=definitions, targets=targets, metric_code=args.metric_code))
            return 0
        if args.command in ("summary", "daily-summary"):
            run_id = args.run_id or store.latest_run_id()
            if run_id is None:
                print("No metric_runs data found.")
                return 0
            target_labels = _target_config_labels(db_type=args.db_type, target_id=args.target_id)
            rows = store.fetch_run_results(run_id=run_id, db_type=args.db_type, target_id=args.target_id)
            print(_format_daily_summary(rows, run_id=run_id, limit=args.limit, target_labels=target_labels))
            return 0
        if args.command == "health-summary":
            run_id = args.run_id or store.latest_run_id()
            if run_id is None:
                print("No metric_runs data found.")
                return 0
            target_labels = _target_config_labels(db_type=args.db_type, target_id=args.target_id)
            rows = store.fetch_run_results(run_id=run_id, db_type=args.db_type, target_id=args.target_id)
            print(_format_health_summary(rows, run_id=run_id, target_labels=target_labels))
            return 0
        if args.command in ("summary-latest", "latest-summary"):
            targets = load_metric_targets(data_dir=DEFAULT_DATA_DIR, db_type=args.db_type, target_id=args.target_id)
            definitions = load_metric_definitions(DEFAULT_DEFINITIONS_PATH, active_only=True)
            if args.db_type:
                definitions = [definition for definition in definitions if definition_supports_db_type(definition, args.db_type)]
            active_target_ids = {target.target_id for target in targets}
            target_labels = _target_config_labels(targets=targets)
            rows = store.fetch_latest_report_results(
                db_type=args.db_type,
                target_id=args.target_id,
                metric_codes={definition.metric_code for definition in definitions},
            )
            rows = [row for row in rows if str(row["target_id"] or "") in active_target_ids]
            print(_format_daily_summary(rows, run_id=None, limit=args.limit, latest=True, target_labels=target_labels))
            return 0
        if args.command in ("health-summary-latest", "latest-health-summary"):
            targets = load_metric_targets(data_dir=DEFAULT_DATA_DIR, db_type=args.db_type, target_id=args.target_id)
            definitions = load_metric_definitions(DEFAULT_DEFINITIONS_PATH, active_only=True)
            if args.db_type:
                definitions = [definition for definition in definitions if definition_supports_db_type(definition, args.db_type)]
            active_target_ids = {target.target_id for target in targets}
            target_labels = _target_config_labels(targets=targets)
            rows = store.fetch_latest_report_results(
                db_type=args.db_type,
                target_id=args.target_id,
                metric_codes={definition.metric_code for definition in definitions},
            )
            rows = [row for row in rows if str(row["target_id"] or "") in active_target_ids]
            print(_format_health_summary(rows, run_id=None, latest=True, target_labels=target_labels))
            return 0
        if args.command == "alert-summary":
            rows = store.fetch_alert_results(
                run_id=args.run_id,
                importance_min=args.importance_min,
                include_warning=bool(args.include_warning),
                include_ok=str(args.include_ok).lower() == "true",
            )
            print(_format_alert_summary(_told_at_alert_level(rows, args)))
            return 0
    except Exception as exc:  # noqa: BLE001 - CLI system failure path.
        if logger:
            log_command_failure(logger, function_name=f"metrics.{getattr(args, 'command', 'cli')}", exc=exc)
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 1


def _told_at_alert_level(rows: list, args: argparse.Namespace) -> list:
    """The alert summary's rows at each target's alert level: the store holds the grade, and a row a
    ``severity_map`` lowers below the levels asked for is left out - as it was while the collector lowered it. A row
    kept for its importance alone stays, as the store's query keeps it."""
    wanted = {"ERROR", "CRITICAL", *(("WARNING",) if args.include_warning else ()),
              *(("OK",) if str(args.include_ok).lower() == "true" else ())}
    maps = {str(target.target_id): target.metrics_config for target in load_metric_targets(data_dir=DEFAULT_DATA_DIR)}
    return [row for row in severity_map.told_rows(rows, maps)
            if str(row["status"] or "").upper() in wanted or int(row["importance"] or 0) >= int(args.importance_min)]


def _resolve_target_id_arg(*, target_ip: str | None, target_id: str | None, db_type: str | None = None,
                           include_switched_off: bool = False) -> str | None:
    if not target_ip:
        return target_id
    return resolve_metric_target(target_ip=target_ip, target_id=target_id, db_type=db_type,
                                 include_switched_off=include_switched_off).target_id


def _print_collect_summary(summary: object) -> None:
    for key in (
        "run_id",
        "target_count",
        "metric_count",
        "executed_count",
        "skipped_interval_count",
        "skipped_claimed_count",
        "disabled_count",
        "result_count",
        "ok_count",
        "error_count",
        "warning_count",
        "critical_count",
        "no_data_count",
        "started_at",
        "finished_at",
        "duration_seconds",
    ):
        print(f"{key}: {getattr(summary, key)}")
        if key == "error_count":
            # Beside it: a metric that failed is graded as its definition says, a WARNING as often as not, and no error is counted.
            print(f"not_collected_count: {len(summary.not_collected)}")
    for name in summary.not_collected[:20]:
        print(f"  not collected: {name}")
    if len(summary.not_collected) > 20:
        print(f"  ... and {len(summary.not_collected) - 20} more")
    # The run's own words, last, where the eye ends up. The summary has carried a `message` since
    # it was written and nothing printed it, so what the run had to say - what it archived, and
    # since 2026-09-16 why it collected from nothing - reached the store and never the operator
    # who had just asked.
    message = str(getattr(summary, "message", "") or "").strip()
    if message:
        print(message)


def _format_latest_table(rows: list[object]) -> str:
    if not rows:
        return "No metric_results data found."
    lines: list[str] = []
    for row in rows:
        value = _value_message(row)
        lines.extend(
            [
                f"collected_at: {row['collected_at']}",
                f"target: {row['target_id']}",
                f"metric: {row['metric_code']}",
                f"status: {row['status']} importance={row['importance']}",
                f"daily_report_created: {row['daily_report_created']}",
                f"value: {value or '<empty>'}",
                f"message: {row['message'] or ''}",
                "",
            ]
        )
    return "\n".join(lines).strip()


def _format_alert_summary(rows: list[object]) -> str:
    if not rows:
        return "[DB METRICS ALERT]\nNo matching metric alerts."
    lines = ["[DB METRICS ALERT]"]
    for row in rows:
        lines.extend(
            [
                f"Target: {row['db_name']} / {row['ip']}",
                f"Metric: {row['metric_code']}",
                f"Status: {row['status']}",
                f"Importance: {row['importance']}",
                f"Message: {row['message'] or _value_message(row)}",
                "",
            ]
        )
    return "\n".join(lines).strip()


def _target_config_labels(
    *,
    targets: list[object] | None = None,
    db_type: str | None = None,
    target_id: str | None = None,
) -> dict[str, str]:
    if targets is None:
        targets = load_metric_targets(data_dir=DEFAULT_DATA_DIR, db_type=db_type, target_id=target_id)
    labels: dict[str, str] = {}
    for target in targets:
        server_name = str(target.connection_info.get("server_name") or "").strip()
        if server_name:
            labels[str(target.target_id)] = server_name
    return labels


def _format_daily_summary(
    rows: list[object],
    *,
    run_id: int | None,
    limit: int,
    latest: bool = False,
    target_labels: dict[str, str] | None = None,
) -> str:
    title = "[SUMMARY latest per target+metric]" if latest else f"[SUMMARY run_id={run_id}]"
    if not rows:
        return f"{title}\nNo metric results."
    critical_rows = [row for row in rows if str(row["status"] or "").upper() in ("ERROR", "CRITICAL")]
    warning_rows = [row for row in rows if str(row["status"] or "").upper() == "WARNING"]
    ok_rows = [row for row in rows if str(row["status"] or "").upper() in {"OK", "LOGGING"}]
    ok_metrics = len({str(row["metric_code"] or "") for row in ok_rows})
    labels = _target_labels(rows_by_target(rows), fallback_labels=target_labels)

    lines = [title, "", "[CRITICAL]"]
    lines.extend(_summary_bullets(critical_rows, labels=labels, limit=limit) or ["- none"])
    lines.extend(["", "[WARNING]"])
    lines.extend(_summary_bullets(warning_rows, labels=labels, limit=limit) or ["- none"])
    # 2.2: "794 metrics OK" counted rows - one metric writes a row per database or item.
    lines.extend(["", "[OK]", f"- {len(ok_rows)} results OK ({ok_metrics} metrics)"])
    return "\n".join(lines)


def _summary_bullets(rows: list[object], *, labels: dict[str, str], limit: int) -> list[str]:
    bullets: list[str] = []
    seen: set[str] = set()
    ordered = sorted(
        rows,
        key=lambda row: (
            status_rank(str(row["status"] or "")),
            int(row["importance"] or 0),
            str(row["target_id"] or ""),
        ),
        reverse=True,
    )
    for row in ordered:
        text = _summary_line(row, labels=labels)
        if text in seen:
            continue
        seen.add(text)
        bullets.append(f"- {text}")
        if len(bullets) >= limit:
            remaining = len(rows) - len(bullets)
            if remaining > 0:
                # Said with how to see them: the cut is --limit's, 20 unless stated.
                bullets.append(f"- ... {remaining} more (--limit {limit + remaining} shows them)")
            break
    return bullets


def _summary_line(row: object, *, labels: dict[str, str]) -> str:
    target = labels.get(str(row["target_id"] or ""), _short_target_name(row))
    metric = _friendly_metric_name(str(row["metric_code"] or ""))
    item = str(row["metric_item"] or "").strip()
    value = str(row["metric_value"] or "").strip()
    if value.lower() in ("none", "null"):
        value = ""
    unit = str(row["metric_unit"] or "").strip()
    message = str(row["message"] or "").strip()
    status = str(row["status"] or "").upper()

    if status == "ERROR":
        return f"{target} / {_short_error_message(message)}"
    if value:
        compact_value = _value_with_unit(value, unit)
        if item and item.lower() not in target.lower() and item.lower() not in ("server", "sql_agent", "availability_group", "availability"):
            return f"{target} / {item} / {metric} {compact_value}"
        return f"{target} / {metric} {compact_value}"
    if message:
        return f"{target} / {metric} / {message}"
    return f"{target} / {metric}"


def _format_health_summary(
    rows: list[object],
    *,
    run_id: int | None,
    latest: bool = False,
    target_labels: dict[str, str] | None = None,
) -> str:
    title = "[HEALTH SUMMARY latest per target+metric]" if latest else f"[HEALTH SUMMARY run_id={run_id}]"
    if not rows:
        return f"{title}\nNo metric results."
    # Named `by_target`, not `rows_by_target`: the latter is the imported function, and assigning
    # to it made the whole function's `rows_by_target` a local, so the call on this very line
    # raised `UnboundLocalError` before it could run. Every `health-summary-latest` invocation and
    # its three aliases crashed; the sibling on line 307 calls the function inline and was fine,
    # which is why nothing else showed it.
    by_target = rows_by_target(rows)
    labels = _target_labels(by_target, fallback_labels=target_labels)

    lines = [title]
    for target_id in sorted(by_target, key=lambda value: labels[value].lower()):
        target_rows = by_target[target_id]
        name = labels[target_id]
        status = _target_health_status(target_rows)
        if status == "OK":
            detail = ""
        elif status == "ERROR":
            detail = _target_error_detail(target_rows)
        else:
            detail = f"score={_target_score(target_rows, status)}"
        lines.append(f"{name:<22} {status:<8} {detail}".rstrip())
    return "\n".join(lines)


def _target_labels(rows_by_target: dict[str, list[object]], fallback_labels: dict[str, str] | None = None) -> dict[str, str]:
    fallback_labels = fallback_labels or {}
    base_names = {target_id: _base_target_name(rows, fallback_labels.get(target_id, "")) for target_id, rows in rows_by_target.items()}
    labels: dict[str, str] = {}
    for target_id, rows in rows_by_target.items():
        name = base_names[target_id]
        ip = str(rows[0]["ip"] or "").strip()
        labels[target_id] = f"{name} {ip}" if ip and ip not in name else name
    return labels


def _base_target_name(rows: list[object], fallback_label: str = "") -> str:
    if not rows:
        return "unknown"
    db_type = str(rows[0]["db_type"] or "").strip().lower()
    if db_type == "sqlserver":
        server_name = _sqlserver_name_from_instance_status(rows)
        if server_name:
            return server_name
        if fallback_label:
            return fallback_label
    return _short_target_name(rows[0])


def _sqlserver_name_from_instance_status(rows: list[object]) -> str:
    for row in rows:
        if str(row["metric_code"] or "") != "INSTANCE_STATUS":
            continue
        if str(row["status"] or "").upper() == "ERROR":
            continue
        metric_item = str(row["metric_item"] or "").strip()
        if metric_item:
            return metric_item
        message = str(row["message"] or "").strip()
        marker = "server="
        if marker in message:
            return message.split(marker, 1)[1].split(",", 1)[0].strip()
    return ""


def _target_health_status(rows: list[object]) -> str:
    statuses = {str(row["status"] or "").upper() for row in rows}
    if "ERROR" in statuses:
        return "ERROR"
    if "CRITICAL" in statuses:
        return "CRITICAL"
    if "WARNING" in statuses:
        return "WARNING"
    if "NO_DATA" in statuses:
        return "NO_DATA"
    return "OK"




def _target_error_detail(rows: list[object]) -> str:
    error_rows = [row for row in rows if str(row["status"] or "").upper() == "ERROR"]
    if not error_rows:
        return "error"
    messages = [str(row["message"] or "") for row in error_rows]
    joined = " ".join(messages).lower()
    if "password ref not found" in joined:
        return "missing password ref"
    if "timed out" in joined or "timeout" in joined:
        return "timeout"
    if "connection failed" in joined or "cannot connect" in joined or "closed the connection" in joined:
        return "connection failed"
    return _short_error_message(messages[0])


def _short_target_name(row: object) -> str:
    db_name = str(row["db_name"] or "").strip()
    db_type = str(row["db_type"] or "").strip().lower()
    target_id = str(row["target_id"] or "").strip()
    if db_type == "oracle" and db_name:
        return f"{db_name}-ORACLE"
    if db_name and db_name != "<not-provided>":
        return db_name
    ip = str(row["ip"] or "").strip()
    if ip:
        return ip
    return target_id.rsplit("/", 1)[-1] if target_id else "unknown"


def _target_sort_name(row: object) -> str:
    return _short_target_name(row).lower()


def _friendly_metric_name(metric_code: str) -> str:
    names = {
        "BACKUP_AGE": "Backup age",
        "QUERY_LONG_RUNNING": "Long running query",
        "STORAGE_TEMP_SPACE": "Temp",
        "BACKUP_JOB_STATUS": "Backup job",
        "STORAGE_DISK_FREE_SPACE": "Disk free",
        "PERFORMANCE_WAIT_STATS": "Wait stats",
        "LOCK_DEADLOCK_RECENT": "Deadlocks",
        "INSTANCE_STATUS": "Connection",
        "STORAGE_TABLESPACE_USAGE": "Tablespace",
    }
    return names.get(metric_code, metric_code.replace("_", " ").title())


#: Units written against the number (8574h, 92.17%, 120.65s); any other is a word, written after a space.
_SYMBOL_UNITS = {"h", "s", "ms", "%", "d", "m", "b", "kb", "mb", "gb", "tb"}


def _value_with_unit(value: str, unit: str) -> str:
    """``8574h``, ``92.17%`` - but ``15 errors_24h``, ``UNREACHABLE objects`` (a word unit, or a value
    that is a word, was glued to it - ``UNREACHABLEobjects``)."""
    short = _compact_unit(unit)
    if not short:
        return value
    if short.lower() in _SYMBOL_UNITS and re.fullmatch(r"-?\d+(?:\.\d+)?", value):
        return f"{value}{short}"
    return f"{value} {short}"


def _compact_unit(unit: str) -> str:
    normalized = unit.lower()
    if normalized in ("hours", "hour"):
        return "h"
    if normalized in ("seconds", "second"):
        return "s"
    if normalized == "pct":
        return "%"
    if not unit:
        return ""
    return unit


def _short_error_message(message: str) -> str:
    text = " ".join(message.replace("\r", " ").replace("\n", " ").split())
    lowered = text.lower()
    if "password ref not found" in lowered:
        return text
    if "timed out" in lowered or "timeout" in lowered:
        return "connection timeout"
    if "connection failed" in lowered or "cannot connect" in lowered or "closed the connection" in lowered:
        return "connection failed"
    return text[:120] if text else "error"


def _format_report_table(
    rows: list[object],
    *,
    definitions: list[object],
    targets: list[object],
    metric_code: str | None,
) -> str:
    if not rows:
        return "No metric_results data found."

    rows_by_metric_target: dict[tuple[str, str], list[object]] = {}
    target_ids_with_data: set[str] = set()
    row_db_types_by_metric: dict[str, str] = {}
    metric_codes_by_db_type: dict[str, set[str]] = {}
    for row in rows:
        metric = str(row["metric_code"])
        row_db_type = str(row["db_type"])
        key = (metric, str(row["target_id"]))
        rows_by_metric_target.setdefault(key, []).append(row)
        target_ids_with_data.add(str(row["target_id"]))
        row_db_types_by_metric.setdefault(metric, row_db_type)
        metric_codes_by_db_type.setdefault(row_db_type, set()).add(metric)

    definitions_by_code = {definition.metric_code: definition for definition in definitions}
    target_db_types = {target.target_id: target.db_type for target in targets}
    metric_codes = {str(row["metric_code"]) for row in rows}
    metric_order = [definition.metric_code for definition in definitions if definition.metric_code in metric_codes]
    for code in sorted(metric_codes):
        if code not in metric_order:
            metric_order.append(code)
    if metric_code:
        metric_order = [code for code in metric_order if code == metric_code]

    db_type_order: list[str] = []
    for row in rows:
        db_type = str(row["db_type"] or "")
        if db_type and db_type not in db_type_order:
            db_type_order.append(db_type)

    sections: list[str] = []
    for db_type in db_type_order:
        group_metric_order = [
            code
            for code in metric_order
            if code in metric_codes_by_db_type.get(db_type, set())
        ]
        target_order = [
            target.target_id
            for target in targets
            if target.db_type == db_type and target.target_id in target_ids_with_data
        ]
        for target_id in sorted(target_ids_with_data):
            if target_id not in target_order and target_db_types.get(target_id, db_type) == db_type:
                target_order.append(target_id)

        headers = ["ORD", "metric_name", "file", *[_target_column_name(target_id) for target_id in target_order]]
        lines = [f"### {db_type}", _markdown_row(headers), _markdown_row(["---"] * len(headers))]
        for index, code in enumerate(group_metric_order, start=1):
            definition = definitions_by_code.get(code)
            values = [
                str(index),
                code,
                _definition_file_for_db_type(definition, db_type) if definition else "",
            ]
            values.extend(
                _format_report_cell(code, rows_by_metric_target.get((code, target_id), []))
                for target_id in target_order
            )
            lines.append(_markdown_row(values))
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def _definition_file_for_db_type(definition: object, db_type: str) -> str:
    variants = [
        variant
        for variant in (getattr(definition, "variants", None) or getattr(definition, "sql_variants", []) or [])
        if getattr(variant, "db_type", "") == db_type and bool(getattr(variant, "supported", True))
    ]
    if variants:
        return str(getattr(variants[-1], "file", "") or getattr(variants[-1], "sql_file", "") or "")
    return str(getattr(definition, "file", "") or getattr(definition, "sql_file", "") or "")


def _format_report_cell(metric_code: str, rows: list[object]) -> str:
    if not rows:
        return ""
    parts = []
    for row in rows:
        value = _report_value(metric_code, row)
        collected_at = _format_report_time(str(row["collected_at"]))
        status = str(row["status"] or "")
        text = status
        if value:
            text = value if status == "OK" or value.upper() == status.upper() else f"{status}: {value}"
        text = f"{text} @{collected_at}"
        parts.append(text)
    return "<br>".join(parts)


def _report_value(metric_code: str, row: object) -> str:
    value = str(row["metric_value"] or "").strip()
    unit = str(row["metric_unit"] or "").strip()
    item = str(row["metric_item"] or "").strip()
    status = str(row["status"] or "").strip()
    message = str(row["message"] or "").strip()

    if metric_code == "INSTANCE_STATUS":
        return value or status
    if metric_code.endswith("_CONNECTIONS"):
        return f"{value} {unit}".strip() if value else status
    if metric_code == "BACKUP_AGE":
        age = f"{value} {unit}".strip() if value else "no backup"
        return f"{item}: {age}" if item else age
    if not value:
        return item or message[:80] or status
    return f"{item}: {value} {unit}".strip() if item else f"{value} {unit}".strip()


def _format_report_time(value: str) -> str:
    """A row's collected_at, on the operator's clock and saying so.

    It used to strip the ``Z`` and leave the rest, which is the worst of the three
    options: the reader got a wall-clock time that was neither theirs nor labelled.
    """
    return format_display_text(value)


def _target_column_name(target_id: str) -> str:
    parts = target_id.split("/")
    if len(parts) >= 3:
        return parts[0].replace("ACME-", "") + "/" + parts[-1]
    return target_id


def _markdown_row(values: list[str]) -> str:
    return "| " + " | ".join(_escape_markdown_cell(value) for value in values) + " |"


def _escape_markdown_cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", "<br>")


def _value_message(row: object) -> str:
    value = row["metric_value"] or ""
    unit = row["metric_unit"] or ""
    return f"{row['metric_item'] or ''} {value}{unit}".strip()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
