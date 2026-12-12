from __future__ import annotations

import argparse
import inspect
import json
import sys
from collections.abc import Callable
from typing import Any

from dbabrain.lib.telegram_route import telegram_groups
from dbabrain.lib.config import DEFAULT_CONFIG_PATH, DbaBrainConfig, load_config, resolve_config_path
from dbabrain.logging_ops import log_function_call, log_function_error, setup_app_logger
from dbabrain.logging_ops.runtime_stdout import patch_stdout
from dbabrain.reports.metrics_reports import (
    create_backup_health_report,
    create_metrics_reports,
    push_report_alerts,
    queue_metrics_reports,
    run_scheduled_reports,
)
from dbabrain.reports.inventory_health import build_inventory_health
from dbabrain.reports.backfill import backfill_dated_reports
from dbabrain.reports.index_report import create_index_reports
from dbabrain.reports.inventory_summary import build_inventory_workflow
from dbabrain.reports.service import ReportWorkflowError, force_hourly_report, metric_history_report


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return parsed


def non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return parsed


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build dbabrain reports from collected runtime data.")
    # Without these, a manual run outside the daemon cannot open the encrypted store: the daemon
    # forwards DBABRAIN_SECRET_KEY to the children it starts, but `docker exec` does not inherit it,
    # so forcing a report by hand was impossible. Same two flags every other dbabrain CLI declares.
    parser.add_argument("--key", default=None,
                        help="Secret store passphrase (plaintext). Needed for a manual run.")
    parser.add_argument("--key-base64", dest="key_base64", default=None,
                        help="Secret store passphrase, base64-encoded.")
    parser.add_argument("--config", default=None, help="Path to config JSON. Defaults to config.reports.json or config.json.")

    subparsers = parser.add_subparsers(dest="command", required=True)

    base_url_parser = subparsers.add_parser(
        "use-base-url",
        help="Point THIS node at the address its published pages are reachable on - the mirror of "
             "`db use-store` and `telegram use-bot`, for data/reports_config.json.")
    base_url_parser.add_argument("url", nargs="?", default="",
                                 help="Absolute URL with a scheme, e.g. "
                                      "http://192.0.2.10:8080/report_dba/")
    base_url_parser.add_argument("--this-node", action="store_true",
                                 help="Work it out from this node's own ip, port and mount.")
    base_url_parser.add_argument("--clear", action="store_true",
                                 help="Remove it; fall back to the derived address.")
    base_url_parser.add_argument("--dry-run", action="store_true",
                                 help="Print what would be written, and write nothing.")
    base_url_parser.set_defaults(report_function=_use_base_url_command)

    create_parser = subparsers.add_parser(
        "create-metrics-reports",
        help="Build latest metrics reports and save them into the reports table.",
    )
    create_parser.add_argument("--summary-limit", type=int, default=40, help="Maximum alert detail lines per metrics report.")
    create_parser.add_argument("--target-id", help="Only build metrics reports for one target_id.")
    create_parser.add_argument("--target-ip", help="Resolve target IP and only build metrics reports for that target.")
    create_parser.set_defaults(report_function=create_metrics_reports)

    backup_parser = subparsers.add_parser(
        "create-backup-health-report",
        help="Build BACKUP_HEALTH from SQLite metric history and save it into the reports table.",
    )
    backup_parser.add_argument("--days", type=int, default=7, help="History window in days. Default: 7.")
    backup_parser.add_argument("--run-hour", type=int, default=None, help="Only create during this local hour, for example 8.")
    backup_parser.add_argument("--force", action="store_true", help="Create even if due-time or once-per-day checks would skip.")
    backup_parser.set_defaults(report_function=create_backup_health_report)

    push_parser = subparsers.add_parser(
        "push-report-alerts",
        help="Push created reports into telegram_send_messages.",
    )
    push_parser.add_argument("--limit", type=int, default=50, help="Maximum reports to push.")
    push_parser.add_argument("--report-type", help="Only push one report_type, for example instancely_warning.")
    push_parser.add_argument("--report-level", choices=["logging", "warning", "critical"], help="Only push one report level.")
    push_parser.add_argument("--target-id", help="Only push created reports for one target_id.")
    push_parser.add_argument("--target-ip", help="Resolve target IP and only push created reports for that target.")
    push_parser.add_argument(
        "--dedupe-seconds",
        type=int,
        default=300,
        help="Do not push the same report alert source again within this many seconds.",
    )
    push_parser.set_defaults(report_function=push_report_alerts)

    metrics_parser = subparsers.add_parser(
        "queue-metrics-reports",
        help="Compatibility workflow: create latest metrics reports, then push them into telegram_send_messages.",
    )
    metrics_parser.add_argument("--summary-limit", type=int, default=40, help="Maximum alert detail lines per metrics report.")
    metrics_parser.add_argument("--target-id", help="Only build metrics reports for one target_id.")
    metrics_parser.add_argument("--target-ip", help="Resolve target IP and only queue metrics reports for that target.")
    metrics_parser.add_argument(
        "--dedupe-seconds",
        type=int,
        default=300,
        help="Do not queue the same metrics report level again within this many seconds.",
    )
    metrics_parser.set_defaults(report_function=queue_metrics_reports)

    scheduled_parser = subparsers.add_parser(
        "run-scheduled",
        help="Evaluate reports_config.json and queue due reports independently by report_code.",
    )
    scheduled_parser.add_argument(
        "--reports-config",
        dest="reports_config_path",
        default=None,
        help="Path to reports_config.json. Defaults to data/reports_config.json.",
    )
    scheduled_parser.add_argument("--summary-limit", type=int, default=40, help="Maximum alert detail lines per metrics report.")
    scheduled_parser.add_argument("--backup-days", type=int, default=7, help="Backup health history window in days. Default: 7.")
    scheduled_parser.add_argument("--scheduler-trigger-time", help="UTC scheduler trigger timestamp for timing logs.")
    scheduled_parser.set_defaults(report_function=run_scheduled_reports)

    force_parser = subparsers.add_parser(
        "force-hourly-report",
        help="Manual workflow: report one target from its stored metric results, then queue report alerts. Collects nothing - metrics does, on its schedule.",
    )
    force_parser.add_argument("--server-id", dest="server_id", default=None,
                              help="Unique server_id to resolve the target (preferred; no db_type/port needed).")
    force_parser.add_argument("--target-ip", default=None,
                              help="Target IP to resolve to the internal target_id (use --server-id instead when possible).")
    force_parser.add_argument("--db-type", dest="db_type", default=None,
                              help="Disambiguate when several targets share the IP (e.g. sqlserver, postgresql).")
    force_parser.add_argument("--port", type=int, default=None,
                              help="Disambiguate by port when several targets share the IP (e.g. 5433).")
    force_parser.add_argument("--summary-limit", type=int, default=40, help="Maximum alert detail lines per metrics report.")
    force_parser.add_argument(
        "--dedupe-seconds",
        type=int,
        default=300,
        help="Do not queue the same metrics report level again within this many seconds.",
    )
    # Kept only so a bot catalogue from before 0.24.0 is answered with why, not argparse's
    # "unrecognized arguments": the report collects nothing, so there is no window to include.
    force_parser.add_argument("--include-windowed", action="store_true", help=argparse.SUPPRESS)
    force_parser.set_defaults(report_function=force_hourly_report)

    history_parser = subparsers.add_parser(
        "metric-history-report",
        help="Build and queue a stored history report for one server_id and metric over the last N hours.",
    )
    history_parser.add_argument("--server-id", required=True, help="Exact metric_results.server_id to report.")
    history_parser.add_argument("--metric-code", required=True, help="Exact metric code (normalized to uppercase).")
    history_parser.add_argument(
        "--hours",
        required=True,
        type=positive_int,
        help="Relative window size: report rows from current UTC time minus N hours through now.",
    )
    history_parser.add_argument(
        "--summary-limit",
        type=positive_int,
        default=150,
        help="Maximum history rows included in the report. Default: 150.",
    )
    history_parser.add_argument(
        "--dedupe-seconds",
        type=non_negative_int,
        default=0,
        help="Suppress an identical manual report queued within this many seconds. Default: 0.",
    )
    history_parser.set_defaults(report_function=metric_history_report)

    inventory_parser = subparsers.add_parser(
        "build-inventory-health",
        help="Build a dated <YYYYMMDD_HHMMSS>_database-inventory.json health overlay from collected metrics.",
    )
    inventory_parser.add_argument("--days", type=int, default=2, help="Only use metrics from the last N days. Default: 2.")
    inventory_parser.add_argument("--output-dir", help="Directory for the dated file. Defaults to the runtime dir.")
    inventory_parser.add_argument("--date", help="Override the YYYYMMDD_HHMMSS stamp in the file name (for testing).")
    inventory_parser.set_defaults(report_function=build_inventory_health)

    workflow_parser = subparsers.add_parser(
        "inventory-workflow",
        help="Local workflow (reads the store directly, no SSH): build the health overlay, merge it into the canonical "
             "database-inventory.json, then render the dated summary. No SSH, no re-collection.",
    )
    workflow_parser.add_argument("--days", type=int, default=2, help="Only use metrics from the last N days. Default: 2.")
    workflow_parser.add_argument("--output-dir", help="Directory for the dated overlay + summary. Defaults to <runtime>/reports.")
    workflow_parser.add_argument(
        "--inventory",
        help="Path to the canonical database-inventory.json. Default: "
             "<runtime>/reports/database-inventory.json when a config is loaded (it lives under "
             "the mounted reports directory so it exists inside the worker container), and "
             "data/database-inventory.json only for a run with no config. The help said data/ "
             "unconditionally until 2026-09-10, which sent anyone following it to the wrong path.")
    workflow_parser.add_argument("--date", help="Override the YYYYMMDD_HHMMSS stamp shared by both files (for testing).")
    workflow_parser.add_argument("--dry-run", action="store_true", help="Build the overlay but do not merge or render the summary.")
    workflow_parser.add_argument("--beauty", type=int, default=0,
                                 help="1 = also render the styled HTML + Markdown inventory report. Default 0 (plain summary only).")
    workflow_parser.set_defaults(report_function=build_inventory_workflow)

    index_parser = subparsers.add_parser(
        "index-usage-report",
        help="One index report per server_id: totals, disabled indexes, drop candidates and "
             "fragmentation, each row with a recommended action. Separate from the metric reports "
             "because a per-index listing is far too large to share a report with alerts.",
    )
    index_parser.add_argument("--days", type=int, default=3,
                              help="Only use metrics from the last N days. Default: 3.")
    index_parser.add_argument("--limit", type=int, default=25,
                              help="Detail rows listed per table. Counts stay exact. Default: 25.")
    index_parser.add_argument("--server-id", help="Only this server_id. Default: every server with data.")
    index_parser.add_argument("--output-dir",
                              help="Publish an HTML copy here so the report has a URL. Defaults to "
                                   "<runtime>/reports, which is what the webhost serves.")
    index_parser.set_defaults(report_function=create_index_reports)

    backfill_parser = subparsers.add_parser(
        "backfill-dated-reports",
        help="Write the YYYYMMDD_ copies of server-metrics and index-usage for past days, so "
             "?date= can reach days from before archiving was switched on. Reads the history "
             "already in metric_results; never touches the live file names.",
    )
    backfill_parser.add_argument("--date", dest="dates", action="append", required=True,
                                 metavar="YYYY-MM-DD",
                                 help="A day to rebuild. Repeat for several days.")
    backfill_parser.add_argument("--days", type=int, default=7,
                                 help="Window each rebuilt page covers, ending on its own date. "
                                      "Default: 7, matching the scheduled workflow.")
    backfill_parser.add_argument("--output-dir",
                                 help="Report directory. Defaults to <runtime>/reports.")
    backfill_parser.add_argument("--inventory",
                                 help="database-inventory.json to take the server list from. "
                                      "Defaults to the one in the report directory.")
    backfill_parser.set_defaults(report_function=backfill_dated_reports)

    return parser.parse_args(argv)


def _this_node_address() -> tuple[str, str]:
    """This node's outward ip and its runtime, for ``--this-node``.

    Through the CLI, not by importing ``dbabrain.common.self_status``: an app hands ``common`` a
    JSON object and reads one back, and ``self-status`` — the installation describing itself —
    already carries both fields in its ``data``. Only ``--this-node`` needs them, so the
    subprocess is paid for by the one form that has a use for it.
    """
    from dbabrain.transport import common_cli

    try:
        facts = common_cli.run("self-status", {})
    except common_cli.CommonCliError as exc:
        # Refused rather than guessed: writing report_base_url against an address this node
        # could not confirm is how the pages get published under a URL nobody can reach.
        raise ReportWorkflowError(
            f"--this-node needs this node's own address and self-status did not answer: {exc}"
        ) from exc
    return (str((facts.get("host") or {}).get("ip") or ""),
            str(facts.get("runtime") or "host"))


def _use_base_url_command(*, config: DbaBrainConfig, url: str = "", this_node: bool = False,
                          clear: bool = False, dry_run: bool = False) -> dict[str, Any]:
    """``use-base-url`` — see :mod:`dbabrain.reports.use_base_url` for what it prevents.

    The parameters are named one by one because :func:`call_report_function` binds by name out of
    ``vars(args)``: a handler asking for ``args`` is handed nothing and fails with
    ``missing 1 required keyword-only argument``. Found running the release run sheet, and only
    there, because the tests called the function underneath this and never came through the CLI —
    the same gap then let ``--this-node`` reach its address by importing ``common``. Both are
    covered at this level now, in ``tests/reports/test_pointing_a_node_at_its_own_report_url.py``.
    """
    from dbabrain.lib import webhost_endpoints
    from dbabrain.lib.paths import DEFAULT_DATA_DIR
    from dbabrain.reports.use_base_url import UseBaseUrlError, use_base_url

    host, runtime = _this_node_address() if this_node else ("", "host")
    try:
        return use_base_url(
            url or "",
            # `DbaBrainConfig` carries `log_dir` and `runtime_dir` and no `data_dir`; the data folder
            # is resolved from the tool root, the same way `data_sources` does it for every other
            # reader of that folder.
            data_dir=DEFAULT_DATA_DIR,
            this_node=bool(this_node),
            clear=bool(clear),
            dry_run=bool(dry_run),
            host=host,
            runtime=runtime,
            port=webhost_endpoints.DEFAULT_PORT,
            mount=webhost_endpoints.DEFAULT_REPORTS_MOUNT,
        )
    except UseBaseUrlError as exc:
        raise ReportWorkflowError(str(exc)) from exc


def call_report_function(
    *,
    report_function: Callable[..., dict[str, Any]],
    args: argparse.Namespace,
    config: DbaBrainConfig,
    config_path: str,
) -> dict[str, Any]:
    available_values = vars(args) | {
        "config": config,
        "config_path": config_path,
        "command_name": args.command,
        # The store declaration, not a path: helpers pass this straight into a store
        # class, so it must follow data/store_config.json rather than pinning SQLite.
        "sqlite_path": config.store,
        "telegram_groups": telegram_groups(),
    }
    function_params = inspect.signature(report_function).parameters
    function_args = {
        name: available_values[name]
        for name in function_params
        if name in available_values and available_values[name] is not None
    }
    return report_function(**function_args)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    logger = None
    try:
        # Before load_config: the store connection is opened while the config is resolved, and it
        # needs the passphrase already in the environment.
        from dbabrain.lib.secret_text import set_key_env
        set_key_env(getattr(args, "key", None), getattr(args, "key_base64", None))
        # 1.0.0 (K4): reports need a dbabrain key - by hand and by the bot as by the scheduler.
        from dbabrain.lib import dbabrain_key
        decision = dbabrain_key.gate_here("reports")
        args.only_report_codes = None
        if not decision.allowed and args.command == "run-scheduled":
            # 1.478: the instant alerts are two of these reports, and they run with no key.
            args.only_report_codes = dbabrain_key.ALERT_REPORTS
            print(f"reports: {decision.sentence} - only the metric alerts run "
                  f"({', '.join(sorted(dbabrain_key.ALERT_REPORTS))})", file=sys.stderr)
        else:
            refused = dbabrain_key.said_at_the_door(decision, app="reports")
            if refused is not None:
                return refused

        config_path = str(resolve_config_path("reports", args.config))
        config = load_config(config_path)
        # Every page this run writes leads with a lockdown while one is on (1.509).
        from dbabrain.db.lockdown_store import watch_for_pages

        watch_for_pages(config)
        patch_stdout(config.log_dir / "reports_runtime.log", app_name="reports")
        logger = setup_app_logger(config, app_name="reports", enable_telegram_alerts=False, enable_console=False)
        log_function_call(logger, function_name=f"reports.{args.command}")
        args.logger = logger
        result = call_report_function(report_function=args.report_function, args=args, config=config, config_path=config_path)
    except ReportWorkflowError as exc:
        if logger:
            log_function_error(logger, function_name=f"reports.{args.command}", error_text=str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        return int(exc.exit_code)
    except Exception as exc:  # noqa: BLE001 - command-line failure path.
        if logger:
            log_function_error(logger, function_name=f"reports.{args.command}", error_text=str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
