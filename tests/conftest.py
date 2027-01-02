"""Shared fixtures. Chiefly: a test's own estate, so no test reads the operator's.

Roughly fifty places in this suite load the repository's real `config.json`, and through it the
real `data/db_instances.json`. That made the suite *offline* — it touches no network — without
making it *self-contained*, and the two are not the same claim. It surfaced on 2026-08-21 while
identifiers were being replaced with documentation placeholders: rename a host in a test that
resolves against the live inventory and the two disagree, so seventeen tests failed and announced
a coupling nobody had chosen.

It also fails the thing the public repository needs, independently of any scrub: a clean checkout
has no `config.json` and no `data/`, so a suite that reads them cannot pass there.

`estate` gives a test the smallest inventory it needs, in a temporary directory, and points the
one reader of the data folder at it. Everything else follows, because
`dbabrain.lib.data_sources` is that single reader — `_resolve_data_dir` reads the module global
at call time, so redirecting it redirects every loader that funnels through it.

    def test_something(estate):
        estate.db_instances({"server_id": "ACME-192-0-2-10", "ip": "192.0.2.10", ...})
        config_path = estate.config()

Write only what the test needs. A fixture that mirrors the whole estate is the coupling again,
wearing a different hat.
"""

from __future__ import annotations

import copy
import importlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest


class Estate:
    """A temporary `data/` directory, and a `config.json` pointing at it."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.data_dir = root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._monkeypatch = monkeypatch

        # `data_sources` is the one reader of the data folder (see
        # tests/tree/test_app_common_imports.py), so this is the only redirection needed for anything
        # that goes through it. Modules that imported the constant into their own namespace get
        # redirected on request, via `also_redirect`.
        from dbabrain.lib import data_sources

        monkeypatch.setattr(data_sources, "DEFAULT_DATA_DIR", self.data_dir)

    # -- writing --------------------------------------------------------------------------- #
    def write(self, name: str, payload: Any) -> Path:
        """Write one `data/<name>` file and return its path."""
        path = self.data_dir / name
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return path

    def db_instances(self, *instances: dict[str, Any]) -> Path:
        """The inventory, in the shape `load_db_instances` expects."""
        return self.write("db_instances.json", {"db_instances": list(instances)})

    def instance(self, **overrides: Any) -> dict[str, Any]:
        """One plausible SQL Server instance, so a test states only what it cares about."""
        record = {
            "server_id": "ACME-192-0-2-10",
            "db_instance_name": "sqlserver_192.0.2.10",
            "ip": "192.0.2.10",
            "port": 1433,
            "db_type": "sqlserver",
            "instance_name": "MSSQLSERVER",
            "service_name": "SALESDB",
            "site": "ACME",
            # The declared names (P4: an older spelling - env, enabled - leaves the record out of every reader).
            "environment": "test",
            "active": True,
        }
        record.update(overrides)
        return record

    def config(self, **overrides: Any) -> str:
        """Write a `config.json` beside the data directory and return its path as a string.

        Paths are absolute so the file works whatever directory the test runs from — a relative
        `data/` in a config is resolved against the *working* directory, which is how a test can
        appear to pass while reading the repository's real folder.
        """
        payload = {
            "app_name": "dbabrain-test",
            "log_dir": str(self.root / "logs"),
            "runtime_dir": str(self.root / "runtime"),
            "console_level": "ERROR",
            "file_level": "ERROR",
            "store_config_file": str(self.data_dir / "store_config.json"),
            "telegram_config_file": str(self.data_dir / "telegram_config.json"),
        }
        payload.update(overrides)
        path = self.root / "config.json"
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return str(path)

    # -- redirection ----------------------------------------------------------------------- #
    def also_redirect(self, *targets: str) -> None:
        """Point a module that imported `DEFAULT_DATA_DIR` into its own namespace at this estate.

        `from ... import DEFAULT_DATA_DIR` binds the value once, so patching the definition does
        not reach the copy. Name the copies here rather than leaving a test to fail obscurely:

            estate.also_redirect("dbabrain.reports.metrics_reports.DEFAULT_DATA_DIR")
        """
        for target in targets:
            self._monkeypatch.setattr(target, self.data_dir)


@pytest.fixture
def estate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Estate:
    """A self-contained estate for one test. See this module's docstring."""
    return Estate(tmp_path, monkeypatch)


def write_catalogued_data(data: Path) -> Path:
    """The smallest catalogued data folder a console or drift test needs.

    It used to be `shutil.copytree(REPO_ROOT / "data", data)` — the operator's own estate, mirrored
    into every run. That one line tied 87 tests to one company's inventory and made them
    uncollectable on any checkout without it, which is every public one. What the console tests
    actually assert on is the *shape*: catalogued files, records with keys and labels, an app that
    has one config file and an app that has several.

    `config_sync` reports a catalogued file that is absent rather than failing on it, so the
    catalog may name more than exists — but everything named here is written, because a test that
    depends on a "missing" outcome should say so itself.
    """
    data.mkdir(parents=True, exist_ok=True)
    write = lambda name, payload: (data / name).write_text(
        json.dumps(payload, indent=2), encoding="utf-8")

    write("config_catalog.json", {"schema_version": 1, "config_sources": [
        {"file": "app_commands.json", "app_code": "jobs",
         "display_name": "Scheduled app commands",
         "description": "What the daemon runs, how often, and in which node role.",
         "collections": [{"collection": "app_commands", "key_fields": ["app_command_id"],
                          "label_field": "display_name"}]},
        {"file": "db_instances.json", "app_code": "metrics", "display_name": "Database instances",
         "description": "Every instance the estate monitors.",
         "collections": [{"collection": "db_instances", "key_fields": ["db_instance_name"],
                          "label_field": "db_instance_name"}]},
        {"file": "metric_definitions.json", "app_code": "metrics",
         "display_name": "Metric definitions", "description": "What each metric collects.",
         "collections": [{"collection": "metric_definitions", "key_fields": ["metric_code"],
                          "label_field": "metric_code"}]},
        {"file": "reports_config.json", "app_code": "reports", "display_name": "Reports",
         "description": "Which reports are produced and where they are published.",
         "collections": [{"collection": "reports", "key_fields": ["report_id"],
                          "label_field": "report_id"}]},
        {"file": "telegram_users.json", "app_code": "telegram", "display_name": "Telegram users",
         "description": "People the bot has seen, and the permission level each holds.",
         "collections": [{"collection": "telegram_users", "key_fields": ["user_id"],
                          "label_field": "username"}]},
        # The dashboard draws its app blocks from the *store*, not from the folder — they arrive
        # through this catalog entry. Leaving it out renders a console that knows no apps at all.
        {"file": "webhost_config.json", "app_code": "webhost", "display_name": "Web console",
         "description": "Login/session rules and the app blocks the dashboard draws.",
         "collections": [{"collection": "apps", "key_fields": ["app_code"],
                          "label_field": "display_name"}]},
    ]})

    write("app_commands.json", {"app_commands": [
        {
                "app_command_id": "APP-BACKUP-RESTORE",
                "app_code": "APP-BACKUP-RESTORE",
                "app_name": "dbabrain_backup",
                "display_name": "Run backup then restore workflow",
                "log_scope": "backup",
                "working_dir": "tools/dbabrain",
                "active": True,
                "node_role": "worker",
                "command_text": "python -m dbabrain.backup_restore.cli workflow --config config.json",
                "time_window": {
                        "from_hour": 0,
                        "to_hour": 23,
                        "repeat_interval": 300,
                        "retry_interval": 60,
                        "timeout": 7200
                }
        },
        {
                "app_command_id": "APP-CONTROL",
                "app_code": "APP-CONTROL",
                "app_name": "dbabrain_control",
                "display_name": "Watch dbabrain itself: alert on an app that starts failing, summarise every app hourly",
                "log_scope": "control",
                "working_dir": "tools/dbabrain",
                "active": True,
                "node_role": "worker",
                "command_text": "python -m dbabrain.db.cli ops-status '{\"mode\": \"auto\", \"telegram_chat\": \"control\", \"summary_from_hour\": 8, \"summary_to_hour\": 20, \"summary_interval_seconds\": 3600, \"window_hours\": 24}'",
                "time_window": {
                        "from_hour": 0,
                        "to_hour": 23,
                        "repeat_interval": 60,
                        "retry_interval": 60,
                        "timeout": 120
                }
        },
        {
                "app_command_id": "APP-METRICS",
                "app_code": "APP-METRICS",
                "app_name": "dbabrain_metrics",
                "display_name": "Collect DB metrics",
                "log_scope": "metrics",
                "working_dir": "tools/dbabrain",
                "active": True,
                "node_role": "worker",
                "command_text": "python -m dbabrain.metrics.cli --config config.json collect",
                "time_window": {
                        "from_hour": 0,
                        "to_hour": 23,
                        "repeat_interval": 120,
                        "retry_interval": 60,
                        "timeout": 2400
                }
        },
        {
                "app_command_id": "APP-REPORTS-CREATE",
                "app_code": "APP-REPORTS-CREATE",
                "app_name": "dbabrain_reports",
                "display_name": "Run scheduled reports",
                "log_scope": "reports",
                "working_dir": "tools/dbabrain",
                "active": True,
                "node_role": "worker",
                "command_text": "python -m dbabrain.reports.cli --config config.json run-scheduled --summary-limit 150 --backup-days 7",
                "time_window": {
                        "from_hour": 0,
                        "to_hour": 23,
                        "repeat_interval": 120,
                        "retry_interval": 60,
                        "timeout": 600
                }
        },
        {
                "app_command_id": "APP-SLA-VALIDATE",
                "app_code": "APP-SLA-VALIDATE",
                "app_name": "dbabrain_sla",
                "display_name": "Validate SLA/SLO compliance",
                "log_scope": "sla",
                "working_dir": "tools/dbabrain",
                "active": True,
                "node_role": "worker",
                "command_text": "python -m dbabrain.sla.cli --config config.json validate --format text --notify --publish-web --allow-fail",
                "time_window": {
                        "from_hour": 0,
                        "to_hour": 23,
                        "repeat_interval": 3600,
                        "retry_interval": 60,
                        "timeout": 600
                }
        },
        {
                "app_command_id": "APP-SQL_TASKS",
                "app_code": "APP-SQL_TASKS",
                "app_name": "dbabrain_sql_tasks",
                "display_name": "Run SQL task scheduler",
                "log_scope": "sql_tasks",
                "working_dir": "tools/dbabrain",
                "active": True,
                "node_role": "worker",
                "command_text": "python -m dbabrain.sql_tasks.runner --config config.json",
                "time_window": {
                        "from_hour": 0,
                        "to_hour": 23,
                        "repeat_interval": 60,
                        "retry_interval": 60,
                        "timeout": 1800
                }
        },
        {
                "app_command_id": "APP-TELEGRAM",
                "app_code": "APP-TELEGRAM",
                "app_name": "dbabrain_telegram",
                "display_name": "Run Telegram workflow",
                "log_scope": "telegram",
                "working_dir": "tools/dbabrain",
                "active": True,
                "node_role": "worker",
                "command_text": "python -m dbabrain.telegram.cli --config config.json run-workflow",
                "time_window": {
                        "from_hour": 0,
                        "to_hour": 23,
                        "repeat_interval": 1,
                        "retry_interval": 60,
                        "timeout": 300
                }
        },
        {
                "app_command_id": "APP-WEBHOST",
                "app_code": "APP-WEBHOST",
                "app_name": "dbabrain_webhost",
                "display_name": "Serve inventory report over HTTP (web host)",
                "log_scope": "webhost",
                "working_dir": "tools/dbabrain",
                "active": True,
                "node_role": "worker",
                "command_text": "python -m dbabrain.webhost.cli --config config.json serve --root runtime/reports --mount report_dba --port 8080",
                "time_window": {
                        "from_hour": 0,
                        "to_hour": 23,
                        "repeat_interval": 0,
                        "retry_interval": 60,
                        "timeout": 0
                }
        }
]})
    write("db_instances.json", {"db_instances": [
        {"db_instance_name": "sqlserver_192.0.2.10", "server_id": "ACME-192-0-2-10", "site": "ACME",
         "environment": "test", "ip": "192.0.2.10", "port": 1433, "db_type": "sqlserver", "active": True},
    ]})
    write("metric_definitions.json", {"metric_definitions": [
        {"metric_code": "DATABASE_STATUS", "db_type": "sqlserver", "active": True},
        {"metric_code": "BACKUP_LAST_RESULT", "db_type": "sqlserver", "active": True},
    ]})
    # `report_base_url` sits beside `reports` at the top level, which is what produces the
    # `__document__` row the record count has to exclude. `time_window` is the nested block the
    # record page draws as its own section.
    write("reports_config.json", {"report_base_url": "", "reports": [
        {"report_id": "rp_metric_daily_logging", "report_code": "METRIC_DAILY", "active": True,
         "description": "Daily metrics summary.",
         "time_window": {"repeat_interval": 3600, "from_hour": 1, "to_hour": 6}},
        {"report_id": "rp_backup_health", "report_code": "BACKUP_HEALTH", "active": True,
         "description": "Backup health.",
         "time_window": {"repeat_interval": 86400, "from_hour": 0, "to_hour": 23}},
    ]})
    write("telegram_users.json", {"telegram_users": [
        {"user_id": "100000001", "username": "operator", "display_name": "Operator",
         "user_type": 100, "active": True},
        # A second row on purpose: deleting the only record would leave the collection empty, and
        # the test that retires one still expects a file with rows in it.
        {"user_id": "100000002", "username": "viewer", "display_name": "Viewer",
         "user_type": 1, "active": True},
    ]})
    write("webhost_config.json", {"schema_version": 1, "web": {
        "mount": "dbabrain", "cookie_name": "dbabrain_session", "session_days": 7,
        "cookie_secure": False, "cookie_samesite": "Lax", "max_failed_logins": 5,
        "lockout_minutes": 10, "min_level_view": 1, "min_level_read_config": 50, "min_level_edit": 100, "min_level_run": 50,
        "min_level_admin": 90,
    }, "apps": [
        {
                "app_code": "db",
                "ord": 1,
                "display_name": "Runtime Store",
                "doc": "docs/01_runtime_store.md",
                "summary": "The database dbabrain keeps its own data in: job runs, metric results, reports, the Telegram queue, and the config mirror.",
                "app_command_ids": []
        },
        {
                "app_code": "logging_ops",
                "ord": 2,
                "display_name": "Logging Engine",
                "doc": "docs/02_logging_engine.md",
                "summary": "One logger per app: files under logs/, rows in job_runs, and the notify level that decides which Telegram chat hears about it.",
                "app_command_ids": []
        },
        {
                "app_code": "jobs",
                "ord": 3,
                "display_name": "App Command Daemon",
                "doc": "docs/03_app_command_daemon.md",
                "summary": "The scheduler. Reads app_commands.json and runs every other app on its own interval, forwarding the secret key to each child process.",
                "app_command_ids": []
        },
        {
                "app_code": "metrics",
                "ord": 4,
                "display_name": "Metrics Engine",
                "doc": "docs/04_metrics_engine.md",
                "summary": "Collects every metric from every enabled target and writes metric_results. Reports and SLA both read what it produces.",
                "app_command_ids": [
                        "APP-METRICS"
                ]
        },
        {
                "app_code": "sql_tasks",
                "ord": 5,
                "display_name": "SQL Task Runner",
                "doc": "docs/05_sql_task_runner.md",
                "summary": "Runs the scheduled SQL scripts against their configured targets and delivers the output as text or a spreadsheet.",
                "app_command_ids": [
                        "APP-SQL_TASKS"
                ]
        },
        {
                "app_code": "reports",
                "ord": 6,
                "display_name": "Reports App",
                "doc": "docs/06_reports_app.md",
                "summary": "Turns collected metrics into the scheduled reports and the inventory pages the web host publishes.",
                "app_command_ids": [
                        "APP-REPORTS-CREATE"
                ]
        },
        {
                "app_code": "telegram",
                "ord": 7,
                "display_name": "Telegram App",
                "doc": "docs/07_telegram_app.md",
                "summary": "The bot: delivers the outgoing queue one message at a time, and executes the commands people send back.",
                "app_command_ids": [
                        "APP-TELEGRAM"
                ]
        },
        {
                "app_code": "backup_restore",
                "ord": 8,
                "display_name": "Backup / Restore App",
                "doc": "docs/08_backup_restore_app.md",
                "summary": "Runs backups, proves them by restoring, and records what was verified and when.",
                "app_command_ids": [
                        "APP-BACKUP-RESTORE"
                ]
        },
        {
                "app_code": "sla",
                "ord": 9,
                "display_name": "SLA / SLO Compliance",
                "doc": "docs/09_sla_slo_compliance_app.md",
                "summary": "Validates the objectives against collected metrics and reports the error budget left on each.",
                "app_command_ids": [
                        "APP-SLA-VALIDATE"
                ]
        },
        {
                "app_code": "sre",
                "ord": 10,
                "display_name": "SRE App",
                "doc": "docs/10_sre_app.md",
                "summary": "Provisions and moves the lab databases in Docker that drills and tests run against.",
                "app_command_ids": []
        },
        {
                "app_code": "control",
                "ord": 11,
                "display_name": "Control App",
                "doc": "docs/11_control_app.md",
                "summary": "Builds and deploys dbabrain to the worker, and watches dbabrain itself - the only app that reports on the others.",
                "app_command_ids": [
                        "APP-CONTROL"
                ]
        },
        {
                "app_code": "webhost",
                "ord": 12,
                "display_name": "Web Host",
                "doc": "docs/12_webhost_app.md",
                "summary": "Serves the reports over HTTP and hosts this console. Runs once and stays up rather than repeating on an interval.",
                "app_command_ids": [
                        "APP-WEBHOST"
                ]
        },
        {
                "app_code": "common",
                "ord": 13,
                "display_name": "Common Operations",
                "doc": "docs/13_common.md",
                "summary": "The shared operations layer: run SQL, reach a host, move a file, rotate a password. Apps call it through its CLI, never by import.",
                "app_command_ids": []
        },
        {
                "app_code": "lib",
                "ord": 14,
                "display_name": "Shared Rules",
                "doc": "docs/14_lib.md",
                "summary": "Pure values and rules - time windows, notify routing, severity, formatting. Imported everywhere, runs nothing.",
                "app_command_ids": []
        },
        {
                "app_code": "transport",
                "ord": 15,
                "display_name": "Transport",
                "doc": "docs/15_transport.md",
                "summary": "The one client of common.cli and db.cli: lib builds the command and reads the answer, this starts the process between them.",
                "app_command_ids": []
        },
        {
                "app_code": "mcp",
                "ord": 16,
                "display_name": "MCP Server",
                "doc": "docs/16_mcp_app.md",
                "summary": "dbabrain for Claude Desktop and Claude Code: every common.cli command and the runtime store as MCP tools.",
                "app_command_ids": []
        }
]})

    return data


#: The SQL Server instance-portability policy, as the shipped file states it. Verified to contain
#: no host, account or database name — it is a set of decisions about *what is portable between
#: two instances*, which is why the tests can carry it verbatim. `notes` is dropped: the prose is
#: documentation for the operator editing the real file, not something a test asserts on.
SQLSERVER_INSTANCE_POLICY = {
    "schema_version": 1,
    "artifacts": {
        "note": "Each artifact is one file under server/ in the bundle, applied in this order. 'phase' says whether it must run BEFORE the user databases are restored or AFTER: logins must exist before, or every restored database's users are orphaned; Agent jobs must come after, because their steps name databases that have to exist. 'min_major_version' gates replay onto an older target.",
        "sp_configure": {
            "order": 1,
            "phase": "pre-database",
            "min_major_version": 10
        },
        "credentials": {
            "order": 2,
            "phase": "pre-database",
            "min_major_version": 10
        },
        "logins": {
            "order": 3,
            "phase": "pre-database",
            "min_major_version": 10
        },
        "server_roles": {
            "order": 4,
            "phase": "pre-database",
            "min_major_version": 10,
            "user_defined_min_major_version": 11
        },
        "permissions": {
            "order": 5,
            "phase": "pre-database",
            "min_major_version": 10
        },
        "endpoints": {
            "order": 6,
            "phase": "pre-database",
            "min_major_version": 10
        },
        "linked_servers": {
            "order": 7,
            "phase": "pre-database",
            "min_major_version": 10
        },
        "db_mail": {
            "order": 8,
            "phase": "post-database",
            "min_major_version": 10,
            "requires_agent": True
        },
        "operators": {
            "order": 9,
            "phase": "post-database",
            "min_major_version": 10,
            "requires_agent": True
        },
        "proxies": {
            "order": 10,
            "phase": "post-database",
            "min_major_version": 10,
            "requires_agent": True
        },
        "agent_schedules": {
            "order": 11,
            "phase": "post-database",
            "min_major_version": 10,
            "requires_agent": True
        },
        "agent_jobs": {
            "order": 12,
            "phase": "post-database",
            "min_major_version": 10,
            "requires_agent": True
        },
        "alerts": {
            "order": 13,
            "phase": "post-database",
            "min_major_version": 10,
            "requires_agent": True
        },
        "model_options": {
            "order": 14,
            "phase": "post-database",
            "min_major_version": 10
        }
    },
    "sp_configure": {
        "note": "'portable' is replayed as-is. 'host_specific' describes the MACHINE, not the workload, so it is exported COMMENTED OUT with the source value visible and reported as skipped - replaying a 256 GB source's memory ceiling onto a 32 GB target is worse than not replaying it. Anything not listed here is exported commented out too, because an unclassified option is an option nobody has decided about.",
        "portable": [
            "backup compression default",
            "blocked process threshold (s)",
            "clr enabled",
            "contained database authentication",
            "cost threshold for parallelism",
            "database mail XPs",
            "default trace enabled",
            "optimize for ad hoc workloads",
            "remote admin connections",
            "remote login timeout (s)",
            "remote query timeout (s)",
            "xp_cmdshell",
            "Agent XPs",
            "Ole Automation Procedures",
            "backup checksum default",
            "default full-text language",
            "default language",
            "nested triggers",
            "two digit year cutoff"
        ],
        "host_specific": [
            "max server memory (MB)",
            "min server memory (MB)",
            "max degree of parallelism",
            "affinity mask",
            "affinity I/O mask",
            "affinity64 mask",
            "affinity64 I/O mask",
            "max worker threads",
            "index create memory (KB)",
            "min memory per query (KB)",
            "fill factor (%)",
            "recovery interval (min)",
            "lightweight pooling",
            "priority boost"
        ]
    },
    "model_options": {
        "note": "The portable subset of ALTER DATABASE model SET. Sizing (file size/growth) and anything naming a path is deliberately absent: a new instance's disks are its own. is_trustworthy_on is excluded: SQL Server exposes the column but refuses ALTER DATABASE model SET TRUSTWORTHY (error 15309).",
        "portable": [
            "recovery_model_desc",
            "page_verify_option_desc",
            "is_auto_create_stats_on",
            "is_auto_update_stats_on",
            "is_auto_update_stats_async_on",
            "is_auto_shrink_on",
            "is_auto_close_on",
            "is_parameterization_forced",
            "is_date_correlation_on",
            "is_read_committed_snapshot_on",
            "snapshot_isolation_state_desc"
        ]
    },
    "logins": {
        "note": "SQL logins are replayed WITH their SID and password hash, which is what stops restored user databases having orphaned users and lets applications keep their connection strings. Windows logins carry no hash and their SID comes from the domain, so they are created FROM WINDOWS with no SID clause. 'skip_name_prefixes' are the built-ins every instance already has.",
        "preserve_sid": True,
        "preserve_password_hash": True,
        "skip_name_prefixes": [
            "##",
            "NT AUTHORITY\\",
            "NT SERVICE\\",
            "BUILTIN\\"
        ],
        "skip_names": [
            "sa",
            "distributor_admin"
        ],
        "on_unmapped_windows_login": "skip"
    },
    "agent_jobs": {
        "note": "preserve_job_id keeps job history correlatable across a rebuild and makes replay idempotent; a collision with a job of the same id but a different name is gated rather than overwritten. default_owner is used when the source owner is a login that was skipped (a domain account that does not exist on the target).",
        "preserve_job_id": True,
        "default_owner": "sa",
        "skip_categories": [
            "REPL-*",
            "Database Maintenance Plan"
        ]
    },
    "secrets": {
        "note": "SQL Server encrypts these with the service master key and offers no read path, so an export CANNOT contain them. Each is emitted as a placeholder naming a key in data/encrypted_secret_text.json, resolved only at replay. Replay fails closed and lists every unresolved reference BEFORE executing anything, rather than creating a credential with a placeholder string that fails at first use.",
        "placeholder_format": "{{secret:%s}}",
        "kinds": [
            "credential",
            "linked_server_login",
            "proxy",
            "db_mail_account",
            "endpoint_certificate"
        ]
    }
}


def write_sqlserver_instance_policy(data: Path) -> Path:
    """Write the policy the instance-export tests read, into *data*.

    They used to read `data/sqlserver_instance_policy.json` through `DEFAULT_DATA_DIR`, so they
    could not run without the operator's folder — and the loader refuses to invent a default,
    deliberately: "dbabrain has no built-in answer on purpose".
    """
    data.mkdir(parents=True, exist_ok=True)
    path = data / "sqlserver_instance_policy.json"
    path.write_text(json.dumps(SQLSERVER_INSTANCE_POLICY, indent=2), encoding="utf-8")
    return path


def shipped_config(name: str) -> Path:
    """A configuration file as *this installation* has it: the real one, else the shipped example.

    Some checks are about the definitions the project ships rather than about code — that the
    `/spbot_report_metric_history` command is wired to the right CLI, say. They have to read a
    file, and which file depends on where they are running: an operator's checkout has
    `data/telegram_support_commands.json`, a fresh clone has only
    `data/telegram_support_commands.example.json`.

    Asking for the real one first keeps an operator's suite checking what that operator actually
    runs. Falling back to the example is what lets the same test run at all in a public checkout —
    and it puts a real obligation on the example: it must contain the definitions the tests name,
    or those tests fail there. That is the right pressure. An example nobody exercises drifts.
    """
    from dbabrain.lib.paths import DEFAULT_DATA_DIR

    real = DEFAULT_DATA_DIR / name
    if real.exists():
        return real
    stem, _, suffix = name.rpartition(".")
    return DEFAULT_DATA_DIR / f"{stem}.example.{suffix}"


_REPO_ROOT = Path(__file__).resolve().parents[1]

#: The worker layout ``lib.sealed_tree.sealed_compose`` rewrites, as a public checkout stands it in: the operator's
#: ``docker-compose.runtime.yml`` is kept out of the export (``distribution.py``: its bind mounts and subnet are the
#: estate's), and 2.0.0's CI failed five tests that read it there. The binds, the unlock file, the image and the network
#: a second node joins are the worker's, and one comment holds an arrow no Windows code page has (2.7.0: nine tests of
#: the two nodes' files asked for them); nothing else of that file is needed.
WORKER_COMPOSE_STAND_IN = """\
# A worker's compose, as the deploy bundle lays it out (a stand-in for the tests): this folder → the container.
services:
  dbabrain:
    image: dbabrain:latest
    container_name: dbabrain_daemon
    restart: unless-stopped
    init: true
    environment:
      DBABRAIN_CONFIG: config.json
      DBABRAIN_UNLOCK_FILE: /run/dbabrain/unlock
    ports:
      - "8080:8080"
    volumes:
      - /run/dbabrain:/run/dbabrain
      - ./config.json:/app/tools/dbabrain/config.json:ro
      - ./data:/app/tools/dbabrain/data
      - ./assets:/app/tools/dbabrain/assets
      - ./logs:/app/tools/dbabrain/logs
      - ./runtime:/app/tools/dbabrain/runtime
      - /var/run/docker.sock:/var/run/docker.sock
networks:
  default:
    name: db_ops_default
    ipam:
      config:
        - subnet: 172.30.240.0/24
"""


def worker_compose() -> str:
    """The worker's compose file as this checkout has it: the operator's ``docker-compose.runtime.yml`` - the one a
    deploy rewrites, so the operator's suite keeps checking it - else :data:`WORKER_COMPOSE_STAND_IN` (the
    ``shipped_config`` rule, for a file that is never shipped)."""
    real = _REPO_ROOT / "docker-compose.runtime.yml"
    return real.read_text(encoding="utf-8") if real.is_file() else WORKER_COMPOSE_STAND_IN


def worker_compose_file(folder: Path) -> str:
    """:func:`worker_compose` as a file in *folder*, for a command that takes one (``node-compose --template``): left
    to its default the command reads the operator's file, which a public checkout does not have."""
    path = folder / "runtime-compose.yml"
    path.write_text(worker_compose(), encoding="utf-8", newline="\n")
    return str(path)


def present_copies(*copies):
    """Every copy of a shipped file this checkout has: the operator's ``data/<name>.json`` only where it is.

    Some checks hold *each* copy of a file to one rule - the catalogue in the package, the example
    beside it, and the operator's own ``data/<name>.json``. The last exists only on an operator's
    checkout. Listed unconditionally, it failed 39 tests of 0.30.0's public suite (2026-10-20) on a
    file that never ships, while the private suite, which has it, passed every one. Only that copy
    is dropped where it is absent: a missing example or catalogue still fails the test naming it.
    Takes paths relative to the repository or absolute ones, and returns them as given.
    """
    def operators_own(copy) -> bool:
        path = Path(copy)
        relative = path.relative_to(_REPO_ROOT) if path.is_absolute() else path
        return relative.parts[:1] == ("data",) and ".example." not in relative.name

    return tuple(copy for copy in copies if not operators_own(copy) or (_REPO_ROOT / copy).exists())


#: Materialised once per session by :func:`shipped_data_dir`, because it is read at *collection*
#: time — a parametrize argument cannot ask for a fixture, and building it per call would copy the
#: same files for every test that asks.
_SHIPPED_DATA_DIR: Path | None = None


def shipped_data_dir() -> Path:
    """A whole ``data/`` directory as this installation has it, file by file.

    The directory-level counterpart of :func:`shipped_config`, for the handful of checks whose
    subject is the *set* of configuration files rather than one of them — that the config catalog
    names every file, that every catalogued file splits into rows and rebuilds unchanged.

    On an operator's checkout this is the real ``data/`` and nothing is copied, so those checks go
    on measuring what that operator actually runs. On a public checkout the real files are absent
    and the examples stand in for them, **renamed to the name they are an example of** — which is
    the only way a catalog keyed by ``telegram_groups.json`` can be checked against a tree that
    ships ``telegram_groups.example.json``.

    That renaming is the point, not a workaround. `test_config_sync.py` used to fail at
    *collection* on a clean checkout — one missing catalog took the entire suite down before a
    single test ran — and the examples it now reads are held to the same losslessness the real
    files are. An example that drifts out of the shape the catalog declares fails here rather than
    in a stranger's first hour.
    """
    global _SHIPPED_DATA_DIR
    if _SHIPPED_DATA_DIR is not None:
        return _SHIPPED_DATA_DIR

    import shutil
    import tempfile

    from dbabrain.lib.paths import DEFAULT_DATA_DIR

    real = [path for path in DEFAULT_DATA_DIR.glob("*.json") if ".example." not in path.name]
    if real:
        _SHIPPED_DATA_DIR = DEFAULT_DATA_DIR
        return _SHIPPED_DATA_DIR

    target = Path(tempfile.mkdtemp(prefix="dbabrain_shipped_data_"))
    for example in DEFAULT_DATA_DIR.glob("*.example.json"):
        shutil.copy(example, target / example.name.replace(".example.json", ".json"))
    _SHIPPED_DATA_DIR = target
    return _SHIPPED_DATA_DIR


#: Materialised once per session, for the same reason as :data:`_SHIPPED_DATA_DIR`.
_SHIPPED_TOOL_ROOT: Path | None = None


def shipped_tool_root() -> Path:
    """A tool root as this installation has it — ``config.json`` plus a ``data/`` beside it.

    The few checks whose subject is *the configuration this project ships* need both halves at
    once: `config.json` names `data/store_config.json`, which then has to be there. On an
    operator's checkout that is the repository root and nothing is copied. On a public checkout it
    is a directory built from `config.example.json` and the examples that
    :func:`shipped_data_dir` renames — which is precisely the layout a stranger has after
    following the quickstart, and therefore the one worth checking.
    """
    global _SHIPPED_TOOL_ROOT
    if _SHIPPED_TOOL_ROOT is not None:
        return _SHIPPED_TOOL_ROOT

    import shutil
    import tempfile

    from dbabrain.lib.paths import TOOL_ROOT

    if (TOOL_ROOT / "config.json").exists():
        _SHIPPED_TOOL_ROOT = TOOL_ROOT
        return _SHIPPED_TOOL_ROOT

    target = Path(tempfile.mkdtemp(prefix="dbabrain_shipped_root_"))
    shutil.copy(TOOL_ROOT / "config.example.json", target / "config.json")
    shutil.copytree(shipped_data_dir(), target / "data")
    _SHIPPED_TOOL_ROOT = target
    return _SHIPPED_TOOL_ROOT


@pytest.fixture
def shipped_metric_catalog(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """The metric catalog as this installation ships it, with the report readers pointed at it.

    `server_report.metric_catalog()` and `metric_intervals()` read `data/metric_definitions.json`
    from the operator's data directory and **cache the result in a module global**. Both are
    best-effort by design — a missing catalog yields an empty one rather than raising — so on a
    checkout without that file the coverage section quietly reports no expectation at all, and a
    test asserting on a gap sees an empty set instead of an error. That is the failure this
    fixture removes: it names the file, so an absent one is loud.

    The caches are cleared on the way in *and* out. Left set, they would leak this catalog into
    every later test in the session, which is the kind of order-dependent pass that is only found
    weeks later by running one file on its own.
    """
    # The catalog and its caches live in server_series since the page was split (2026-10-03);
    # a patch on server_report's re-exported names would reach none of the functions that read them.
    from dbabrain.reports import server_series

    catalog_path = shipped_config("metric_definitions.json")
    assert catalog_path.exists(), f"no shipped metric catalog at {catalog_path}"

    monkeypatch.setattr(server_series, "METRIC_DEFINITIONS", catalog_path)
    monkeypatch.setattr(server_series, "_METRIC_CATALOG", None)
    monkeypatch.setattr(server_series, "_METRIC_INTERVALS", None)
    catalog = server_series.metric_catalog(catalog_path)
    yield catalog
    server_series._METRIC_CATALOG = None
    server_series._METRIC_INTERVALS = None


#: Notify levels the suite's own fixtures write, beyond the standard set.
#:
#: `logging`, `warning`, `critical`, `error`, `test` and `private` are built in; anything else is
#: **configuration** — an operator defines a level by putting it in `telegram_config.json`'s
#: `level_chat_map`, and `known_chat_levels()` reads that from the ambient config at parse time.
#: The example configs beside `data/` route backups to `backup` and SQL tasks to `sql`, and so do
#: the fixtures modelled on them.
#: error_backup / error_restore: the operator's own groups for backup and restore errors (2026-12-14), named by
#: the entries in his data/restore_config.json that tests read through shipped_config.
#: warning_backup / warning_restore: his groups for backup and restore warnings (alert_on_warning, 2026-12-18).
SUITE_NOTIFY_LEVELS: tuple[str, ...] = ("backup", "sql", "restore", "sla", "control", "error_backup", "error_restore",
                                         "warning_backup", "warning_restore")


@pytest.fixture(autouse=True)
def _notify_vocabulary_is_declared_not_inherited(monkeypatch):
    """Pin the notify levels the suite validates against, instead of reading the machine's config.

    `known_chat_levels()` answers "which levels may a notify block name" by loading the ambient
    configuration — correct in production, and a coupling in a test suite: the same assertion
    passed on a developer's checkout, where `config.json` defines `backup` and `sql`, and failed on
    any tree without it with `telegram_chat must be one of ...`. **Fifty-three failures in the
    complete export came from this one difference**, and every one of them read as a broken backup
    or report rather than as a missing config file.

    So the suite declares its own vocabulary. `test_notify_object` still monkeypatches this
    function where the *mechanism* is the subject, and the rejection path still has teeth: a level
    that is in neither list — `urgent` — is refused exactly as before.
    """
    from dbabrain.lib import notify

    monkeypatch.setattr(
        notify,
        "known_chat_levels",
        lambda: notify.NOTIFY_CHAT_LEVELS + SUITE_NOTIFY_LEVELS,
    )


#: Module-level default paths that point at the operator's own `data/` file, and the shipped
#: example each one should read in a test.
#:
#: These are correct in production — a running installation *does* read `data/metric_definitions
#: .json` — and wrong in a suite, where they make the assertion depend on whichever estate the
#: checkout belongs to. The same test then passes here and fails in an export with `StopIteration`
#: or an empty set, naming nothing that would lead you to a missing file.
DEFAULT_PATHS_TO_REDIRECT: tuple[tuple[str, str], ...] = (
    ("dbabrain.reports.metrics_reports.DEFAULT_METRIC_DEFINITIONS_PATH", "metric_definitions.json"),
    ("dbabrain.reports.push.DEFAULT_REPORTS_CONFIG_PATH", "reports_config.json"),
    # The pages' own texts (page_texts: the areas, the fleet cards - 0.39.0) are read from it too.
    ("dbabrain.reports.page_texts.REPORTS_CONFIG", "reports_config.json"),
    ("dbabrain.telegram.command_processor.DEFAULT_COMMANDS_PATH", "telegram_support_commands.json"),
    # A metric's label and its *What to do* sentence are the metric's own since 0.39.0
    # (report_policy.label / action): read here, a page test passed on the operator's file and
    # failed in the export, where data/ holds only the examples.
    ("dbabrain.reports.server_series.METRIC_DEFINITIONS", "metric_definitions.json"),
)

#: Readers whose default path is bound when they are defined, so the attribute above does not reach it. A pass asks this one
#: beside the catalog's others, which its tests stand in for: 69 of them failed in the export of 2.10.0 on a file that never ships.
DEFAULT_READERS_TO_REDIRECT: tuple[tuple[str, str], ...] = (
    ("dbabrain.metrics.definitions.load_refused_login_sign_ins", "metric_definitions.json"),
)

#: What the readers of a redirected file keep in a module global: emptied for each test, or the
#: first test's file - whichever path it read - would answer for every later one.
CACHES_OF_REDIRECTED_FILES: tuple[str, ...] = (
    "dbabrain.reports.server_series._METRIC_LABELS",
    "dbabrain.reports.server_series._METRIC_SUMMARY_ITEMS",
    "dbabrain.reports.server_health._METRIC_ACTIONS",
)


@pytest.fixture(autouse=True)
def _defaults_read_the_shipped_examples(monkeypatch):
    """Point the module defaults at the examples that ship, for the length of a test.

    A test that reads a module's default path is asking "what does a real installation see", and
    answers it with whatever this machine has. The examples are the installation every reader
    gets, so they are the honest stand-in — and they are checked into the tree, so the answer is
    the same on every checkout.

    Redirection is skipped where the attribute does not exist, because the withheld packages are
    absent from an exported tree and a fixture that fails on `dbabrain.reports` would take the whole
    suite with it there.
    """
    for target, example in DEFAULT_PATHS_TO_REDIRECT:
        module_name, _, attribute = target.rpartition(".")
        try:
            module = importlib.import_module(module_name)
        except Exception:  # noqa: BLE001 - the package is not in this distribution.
            continue
        if hasattr(module, attribute):
            monkeypatch.setattr(target, shipped_config(example))
    for target, example in DEFAULT_READERS_TO_REDIRECT:
        module_name, _, attribute = target.rpartition(".")
        try:
            reader = getattr(importlib.import_module(module_name), attribute)
        except Exception:  # noqa: BLE001 - the package is not in this distribution.
            continue
        monkeypatch.setattr(reader, "__defaults__", (shipped_config(example),))
    for target in CACHES_OF_REDIRECTED_FILES:
        module_name, _, attribute = target.rpartition(".")
        try:
            module = importlib.import_module(module_name)
        except Exception:  # noqa: BLE001 - the package is not in this distribution.
            continue
        if hasattr(module, attribute):
            monkeypatch.setattr(target, None)


@pytest.fixture(autouse=True)
def _the_operator_s_passphrase_is_not_in_scope(monkeypatch):
    """No test may see the real ``DBABRAIN_SECRET_KEY``, whatever the shell was exporting.

    Found by an operator running the suite in the shell they had just used to start the daemon:
    `test_daemon_sets_secret_key_env_for_spawned_restore_command` failed with

        assert '<the estate's passphrase, in clear>' == 'secret-phrase'

    Two things were wrong and only one of them was the test. The daemon was preferring an
    inherited key over the `--key-base64` it had been given (fixed in `dbabrain.jobs.daemon`), and
    the suite was reading the ambient environment at all — so a run's outcome depended on the
    shell, and a failure **printed the estate's passphrase into the test report**. A CI log is a
    place that keeps things - and so is a docstring: this one quoted that failure verbatim, and the
    passphrase shipped in every public tree and sdist from v0.4.3 (2026-08-27) until the 0.23.0
    release run found it (2026-09-25). `check-secret-literals` now searches for the passphrase too.

    Cleared for every test rather than for the ones known to look: a test that starts reading it
    tomorrow gets the isolation without anybody remembering to ask for it.
    """
    monkeypatch.delenv("DBABRAIN_SECRET_KEY", raising=False)
    # Nor the worker's broker (2.0.0): a socket in the shell's environment would answer for the
    # suite, and a passphrase one test held would be there for the next.
    monkeypatch.delenv("DBABRAIN_SECRET_SOCKET", raising=False)
    from dbabrain.lib import secret_text

    monkeypatch.setattr(secret_text, "_HELD_KEY", [])
    # Nor a test that runs the daemon's main on Linux (CI) turn off pytest's own core dumps and
    # mark it undumpable: the guard is the daemon's, and its tests call it by name.
    from dbabrain.jobs import memory_guard

    monkeypatch.setattr(memory_guard, "keep_memory_off_disk", lambda **_k: {"applied": "no", "reason": "test"})
    # And a secret file a test writes goes to its tmp folder, not this machine's /dev/shm.
    monkeypatch.delenv("DBABRAIN_SECRET_TMPDIR", raising=False)


@pytest.fixture(autouse=True)
def _every_test_runs_on_a_declared_role(request, monkeypatch):
    """A node's role is ``DBABRAIN_NODE_ROLE``, unset meaning ``master`` (``lib.node_role``).

    The suite is the operator's machine: ``master``, set for every test whatever the shell had, so a
    run does not depend on the shell either. The Telegram processor's tests (``test_telegram_*``)
    are the worker's - APP-TELEGRAM runs there, and the processor assumed ``worker`` when nothing
    was declared. A test of the other role sets it itself; a test of the refusal removes it.
    """
    worker_side = request.node.path.name.startswith("test_telegram_")
    monkeypatch.setenv("DBABRAIN_NODE_ROLE", "worker" if worker_side else "master")


@pytest.fixture(autouse=True)
def _no_test_keeps_a_host_key_in_this_node_s_file(monkeypatch, tmp_path_factory):
    """``common.ssh`` keeps the key of each SSH host it meets in ``runtime/ssh_known_hosts`` of the tool root: here that is the
    operator's own, and a made-up host of a test has no place in it."""
    monkeypatch.setenv("DBABRAIN_SSH_KNOWN_HOSTS", str(tmp_path_factory.getbasetemp() / "ssh_known_hosts"))


@pytest.fixture(autouse=True)
def _no_page_reads_the_store_another_test_named(monkeypatch):
    """A run that publishes names its store once for all its pages (``db.lockdown_store.watch_for_pages``), and that is module
    state. A test that ran the reports command left this machine's own configuration named: a page built by a later test of the
    same process asked the operator's store what its blocks are called, and stopped."""
    from dbabrain.db import lockdown_store

    for name, empty in (("_PAGE_SOURCE", []), ("_NOTICE", []), ("READ_ONCE", {})):
        monkeypatch.setattr(lockdown_store, name, empty)


@pytest.fixture(autouse=True)
def _the_display_timezone_starts_at_its_default(monkeypatch):
    """Every test starts with the display zone unbound — UTC — and leaves nothing bound behind.

    `lib.timezone` holds the display zone as module state, bound by `parse_config` whenever a
    config is read. Five Telegram test files read this tree's own `config.json` (+07) through the
    command processor and never unbound it, so `test_metric_windows` and `test_daemon_state`'s
    uptime line then failed in a combined run and passed alone — a failure that named a schedule
    window or an uptime, never the test that had moved the clock seven hours.

    Pinned for every test rather than for the five: the next test that reads a config gets the
    isolation without anybody knowing it needed it. `monkeypatch` restores the pre-test value on
    teardown, so a test that binds a zone on purpose still cannot leak it.
    """
    from dbabrain.lib import timezone as display_timezone

    monkeypatch.setattr(display_timezone, "_display_declaration", display_timezone.DEFAULT_TIMEZONE)
    monkeypatch.setattr(display_timezone, "_display_zone", display_timezone.resolve(
        display_timezone.DEFAULT_TIMEZONE))


@pytest.fixture
def restore_targets_are_lab(monkeypatch):
    """Every restore target a test names is one the inventory marks ``lab``.

    A restore onto a target whose ``environment`` the inventory does not state - or that it does
    not list - is refused before anything runs (0.39.0, D-39.6). Most restore tests build their
    entry with no inventory at all: they are about the copy, the steps or the chain, not about
    which machine is production, and until D-39.6 an unlisted target passed. This stands in for the
    inventory's answer only (``backup_restore.config.target_environment``); the refusal itself
    still runs, and ``tests/lib/test_an_unmarked_restore_target_is_refused.py`` holds it. Opt in with
    ``pytestmark = pytest.mark.usefixtures("restore_targets_are_lab")`` - never autouse, or the
    tests of the guard would be testing this stand-in.
    """
    from dbabrain.backup_restore import config as restore_config

    monkeypatch.setattr(restore_config, "target_environment",
                        lambda target_server_id, *, data_dir=None: "lab")


@pytest.fixture
def stdin_holding(monkeypatch):
    """Put text on ``sys.stdin`` the way a pipe does — bytes underneath, ``.buffer`` on top.

    The CLIs read ``sys.stdin.buffer.read().decode("utf-8-sig")``, never ``sys.stdin.read()``, so
    that a request does not travel through the machine's code page — the bug in
    `test_common_cli_pipe_encoding`. A test that hands them an `io.StringIO` is therefore handing
    them something a real stdin never is: text with no bytes behind it. Sixty tests failed with
    `'_io.StringIO' object has no attribute 'buffer'` on the commit that pinned the decoding, and
    every one of them was the stand-in being wrong, not the code.
    """
    def _hold(payload: str, *, encoding: str = "utf-8") -> None:
        monkeypatch.setattr(
            "sys.stdin", io.TextIOWrapper(io.BytesIO(payload.encode(encoding)), encoding=encoding)
        )

    return _hold


@pytest.fixture(autouse=True)
def _metric_batch_runs_in_this_process(monkeypatch):
    """`common.cli metric-batch`, run in the test's own process - across a JSON round trip.

    Since 0.24.0 the metrics app executes through that command, one process per target (rules R03,
    R10). A real process would not see what a test fakes - the driver connect, `subprocess.run`,
    `remote_exec.run_script`, the 8i bridge - and those fakes are how the metrics suite says what a
    target does. So the command runs here; the request and the answer still go through
    `json.dumps`/`loads`, because the boundary is where a value that is not JSON would break it,
    and a test must break there too. A real-process run is its own test
    (`tests/common/test_metric_batch_runs_as_its_own_process.py`).

    Since 2.7.0.34 a collect pass sends its batches to the standing processes it keeps
    (`transport.standing`), so that is the call answered here too - for the same reason, and the
    kept processes have their own tests against real ones (`tests/transport/test_standing_*.py`,
    `tests/common/test_a_standing_process_*.py`, `tests/common/test_metric_batch_standing_*.py`). A pass
    also reads how many processes it keeps from the node's catalog and has no default; the suite
    states a number here rather than read this checkout's `data/` - wide enough to cap no test's own
    width. The tests of that reading call `definitions.load_batch_workers` themselves, or put the
    real one back.
    """
    from dbabrain.transport import common_cli, standing

    real_run, real_standing_run = common_cli.run, standing.run

    def in_this_process(request):
        from dbabrain.common import metric_batch

        return json.loads(json.dumps(metric_batch.run(json.loads(json.dumps(request)))))

    def run(command, request, **kwargs):
        if command != "metric-batch":
            return real_run(command, request, **kwargs)
        return in_this_process(request)

    def standing_run(command, request, **kwargs):
        if command != "metric-batch":
            return real_standing_run(command, request, **kwargs)
        return in_this_process(request)

    monkeypatch.setattr(common_cli, "run", run)
    monkeypatch.setattr(standing, "run", standing_run)
    try:
        from dbabrain.metrics import collector
        from dbabrain.metrics.definitions import BatchWorkers
    except Exception:  # noqa: BLE001 - the package is not in this distribution.
        return
    monkeypatch.setattr(collector, "load_batch_workers",
                        lambda: BatchWorkers(processes=64, max_batches=200, leave_seconds=5, process_seconds=60))


def answer_metric_items(monkeypatch, answer):
    """Stand in for `metric-batch` altogether: record every item the metrics app sends, and answer
    each with ``answer(item)`` - a dict like the command's own (``rows``; or ``exit_code``,
    ``stdout``, ``stderr``; or ``error``). Returns the list the sent items land in.

    For a test about what the app *sends* and what it makes of an answer, where running the item
    - even in-process - would reach for a driver or a host the test has no business touching.
    """
    from dbabrain.metrics import batch

    sent: list[dict[str, Any]] = []

    def run(target, secrets, items):
        sent.extend(items)
        return [{"id": item.get("id"), "kind": item.get("kind"), "started_at": 0, **answer(item)}
                for item in items]

    monkeypatch.setattr(batch, "run", run)
    return sent


#: The modules ``backup_restore/restore_database.py`` was split into on 2026-10-03 (Q11). A test
#: that replaces a collaborator must replace it where the calling code looks it up, and a call now
#: lives in whichever of these holds the caller - ``restore_database`` re-exports every name, but a
#: re-export is a second binding, and a patch on it reaches only the callers in that module.
RESTORE_MODULES = ("restore_database", "restore_base", "restore_find", "restore_sql", "restore_sqlcmd")


def listing_of(files_by_kind: dict[str, list[dict[str, Any]]], *, database: str, asked: list | None = None):
    """A stand-in for ``restore_by_id._list_backup_files`` that answers as ``list-backup-files`` does: every kind the
    request names, each row with its kind and the database its header carries (``database`` where the test's row says
    none), the request's ``database_name`` kept when it names one, in the order the backups ended. The planner lists
    the staging once for the whole plan and keeps each database's rows itself (ORD 531), so a stand-in that answers
    the first kind only, or rows of no database, is not the command."""
    def listed(request: dict[str, Any]) -> dict[str, Any]:
        if asked is not None:
            asked.append(request)
        rows = [{"database_name": database, **item, "kind": kind}
                for kind in request["kinds"] for item in files_by_kind.get(kind) or []]
        wanted = str(request.get("database_name") or "").lower()
        rows = [row for row in rows if not wanted or row["database_name"].lower() == wanted]
        rows.sort(key=lambda row: str(row.get("finished_at") or ""))
        return {"files": rows, "newest_finished_at": rows[-1].get("finished_at") if rows else None}

    return listed


def landing_of(*names: str):
    """What a stand-in SQL Server restore job states it restores: each database under its own name.

    Since 0.39.0 (1.362) the plan reads the entry's ``database_mappings`` / ``restore_all_databases``
    (:mod:`dbabrain.lib.restore.landing`), not ``env.MSSQL_DATABASES``; a job that states neither is
    refused. ``landing_of()`` with no name is ``restore_all_databases: true``.
    """
    from dbabrain.lib.restore.landing import Landing

    return Landing(names=tuple((name, name) for name in names), all_databases=not names)


#: The rows :func:`sequenced` numbered, by ``id`` - with the number it gave, so a row a test numbered itself is told
#: from one numbered here, which a later call over more rows numbers again.
_SEQUENCED: dict[int, Any] = {}


def sequenced(rows):
    """Oracle archivelog rows given the sequences an RMAN receipt carries since 2.6.0.4, read off their SCNs: in each
    thread (``chain_base``) and incarnation, in SCN order, one sequence after the other - a set beginning where the one
    before ended is the next sequence, one beginning later is a log missing between them (a sequence skipped), one
    with the same range is another piece of the same set. A row that states its own sequences, or carries no range,
    is left as it is; one numbered by an earlier call is numbered again with the rows it is given now. The rows are
    changed in place and returned, so a test's own dicts keep their identity."""
    lines: dict[tuple[Any, Any], list[dict[str, Any]]] = {}
    for row in rows:
        own = row.get("chain_sequence_first") is not None and _SEQUENCED.get(id(row)) != row["chain_sequence_first"]
        if (str(row.get("file_type") or "").upper() == "ARCHIVELOG" and row.get("chain_first") is not None
                and row.get("chain_last") is not None and not own):
            lines.setdefault((row.get("chain_base") or 1, row.get("chain_timeline")), []).append(row)
    for line in lines.values():
        line.sort(key=lambda row: (int(row["chain_first"]), int(row["chain_last"])))
        sequence, before = 0, None
        for row in line:
            here = (int(row["chain_first"]), int(row["chain_last"]))
            if before is None or here != before:
                sequence += 1 if before is None or here[0] <= before[1] else 2
            row["chain_sequence_first"] = row["chain_sequence_last"] = sequence
            _SEQUENCED[id(row)] = sequence
            before = here
    return rows


def stated(record: dict[str, Any], **where: Any) -> dict[str, Any]:
    """``record`` - a restore entry, a backup entry or a backup job a test builds - with every field
    that decides its run stated, at the value a record that said nothing had been running on.

    Since 0.39.0 (1.366, :mod:`dbabrain.lib.restore.stated`) a record that leaves one out still loads
    and is refused inside its own run, by name: the time window's three intervals, the switch, the
    notify rules, a restore's checks and copy, a backup's scrub. Most tests build their record for
    something else - a copy, a chain, a message - and stated nothing of the kind before; this states
    it the way ``upgrade-config`` would, so the test still runs what it is about. What the record
    states is kept. ``where`` is :func:`~dbabrain.lib.restore.stated.state_record`'s: ``kind``
    (a restore entry's own when not given), ``above`` (a share-driven entry's block), ``parent`` (a
    backup job's entry). Changed in place, and returned.
    """
    from dbabrain.lib.restore import stated as record_stated

    record_stated.state_record(record, **where)
    return record


#: A test machine's facts, per engine: what a db_instances record or an instance-add request a test builds
#: states when the test is about something else (2.2, item 1.604; rules R59).
_MACHINE = {
    "sqlserver": {"major_version": 16, "instance_name": "MSSQLSERVER", "default_credential_name": "test_login"},
    "postgresql": {"major_version": 18, "database_name": "postgres", "pg_data_dir": "/var/lib/postgresql/18/main",
                   "default_credential_name": "test_login"},
    "oracle": {"major_version": 23, "instance_name": "FREE", "service_name": "FREEPDB1",
               "default_credential_name": "test_login"},
    "mysql": {"major_version": 8, "database_name": "mysql", "default_credential_name": "test_login"},
    "host": {},
}
_ON_HOST = {"postgresql": {"pg_bin_dir": "/usr/lib/postgresql/18/bin"},
            "oracle": {"oracle_home": "/opt/oracle/product/23ai/dbhomeFree"}}


def machine(record: dict[str, Any], *, access: bool = False) -> dict[str, Any]:
    """``record`` - a ``db_instances.json`` record or an ``instance-add`` request a test builds - with every
    field its engine requires stated (``lib.instance_fields``), at a test value; what it states is kept.

    Since 2.2 (1.604) each engine's fields are required: ``instance-add`` refuses an active record that leaves
    one out and ``check-objects`` counts it. Most tests build a record for something else - a connection, a
    login, a metric - and stated none of the machine's facts before; this states them, so the test still runs
    what it is about. A test about a missing field builds its record without this. ``access`` adds a
    ``cmd_access`` (required on a host; ``instance-add`` leaves it to ``remote-credential-add``). Changed in
    place, and returned."""
    from dbabrain.lib import instance_fields

    engine = instance_fields.engine(record) or "host"
    windows = engine == "sqlserver" or str((record.get("cmd_access") or {}).get("method") or "") == "winrm"
    facts = {"os": "Windows Server 2022" if windows else "Ubuntu 24.04", "platform": "windows" if windows else "linux",
             "owner": "DBA", "server_name": str(record.get("server_id") or "test-machine").lower(),
             **_MACHINE[engine]}
    if instance_fields.on_host(record):
        facts.update(_ON_HOST.get(engine, {}))
    if access:
        facts["cmd_access"] = {"enabled": True, "method": "winrm" if windows else "ssh",
                               "host": str(record.get("ip") or "192.0.2.1"), "port": 5985 if windows else 22,
                               "shell": "powershell" if windows else "bash", "auth_type": "password",
                               "credential_name": "test_os_login"}
    for name, value in facts.items():
        if not instance_fields.stated(instance_fields.value_of(record, name)) \
                and instance_fields.term(name, record) != instance_fields.NOT_USED:
            record[name] = value
    return record


def restore_target(data_dir: Path, server_id: str = "TGT", db_type: str = "oracle", **fields: Any) -> dict[str, Any]:
    """Write ``data_dir/db_instances.json`` with the restore target ``server_id``, every field its engine requires
    stated (:func:`machine`), ``fields`` over them - and return the record. Since 2.2 (1.604) a restore reads its
    target machine's own facts - Oracle's SID and home, PostgreSQL's data directory, binaries and port - from the
    target's record, never from the entry; a test that plans a restore says where it lands this way. A record
    already in the file under another server_id is kept."""
    path = Path(data_dir) / "db_instances.json"
    document = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"db_instances": []}
    record = {"server_id": server_id, "db_type": db_type, "ip": "192.0.2.50", "site": "TEST", "environment": "lab",
              "active": True, "port": {"oracle": 1521, "postgresql": 5432}.get(db_type, 1433), **fields}
    machine(record)
    document["db_instances"] = [item for item in document["db_instances"] if item.get("server_id") != server_id]
    document["db_instances"].append(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")
    return record


def target_instance(monkeypatch: pytest.MonkeyPatch, db_type: str = "oracle", **fields: Any) -> dict[str, Any]:
    """The restore target ``restore_by_id`` reads its machine's facts from (1.604), without a file: a test that plans
    a restore for something else - the chain, the check, the limits - names the facts here (``fields`` over a
    :func:`machine` record) instead of in the entry's env, which a restore now refuses. Returns the record."""
    from dbabrain.backup_restore import restore_by_id

    record = machine({"server_id": "TGT", "db_type": db_type, "ip": "192.0.2.50", "site": "TEST",
                      "environment": "lab", "active": True,
                      "port": {"oracle": 1521, "postgresql": 5432}.get(db_type, 1433), **fields})
    monkeypatch.setattr(restore_by_id, "_target_record", lambda job, *, data_dir: record)
    return record


def stated_document(document: dict[str, Any]) -> dict[str, Any]:
    """A whole ``restore_config.json`` document with every record :func:`stated` - each restore
    entry, each backup entry and each of its jobs, as ``upgrade-config`` writes them."""
    from dbabrain.lib.restore import stated as record_stated

    record_stated.state_restore_fields(document)
    return document


def patch_restore(monkeypatch, name: str, value) -> None:
    """Replace ``name`` in every split restore module that binds it."""
    hit = False
    for module_name in RESTORE_MODULES:
        module = importlib.import_module(f"dbabrain.backup_restore.{module_name}")
        if hasattr(module, name):
            monkeypatch.setattr(module, name, value)
            hit = True
    assert hit, f"no restore module binds {name!r}"


#: The modules ``telegram/command_processor.py`` was split into on 2026-10-03 (Q11) - see
#: :data:`RESTORE_MODULES` for why a patch has to reach every module that binds the name.
TELEGRAM_COMMAND_MODULES = ("command_processor", "command_base", "command_replies", "command_permissions",
                            "command_cli", "command_conversation", "command_background", "command_listing",
                            "command_sql")


def patch_telegram(monkeypatch, name: str, value, raising: bool = True) -> None:
    """Replace ``name`` in every split Telegram command module that binds it.

    ``raising=False`` is for a name no module binds yet (a builtin such as ``open``): it is then
    set on every one of them, as ``monkeypatch.setattr(..., raising=False)`` would on the one.
    """
    modules = [importlib.import_module(f"dbabrain.telegram.{m}") for m in TELEGRAM_COMMAND_MODULES]
    bound = [module for module in modules if hasattr(module, name)]
    if not bound and not raising:
        bound = modules
    assert bound, f"no Telegram command module binds {name!r}"
    for module in bound:
        monkeypatch.setattr(module, name, value, raising=raising)


#: The modules ``sql_tasks/runner.py`` was split into on 2026-10-03 (Q11) - see
#: :data:`RESTORE_MODULES` for why a patch has to reach every module that binds the name.
SQL_RUNNER_MODULES = ("runner", "runner_plan", "runner_parameters", "runner_output", "runner_execute")


def patch_sql_runner(monkeypatch, name: str, value) -> None:
    """Replace ``name`` in every split SQL-task runner module that binds it."""
    hit = False
    for module_name in SQL_RUNNER_MODULES:
        module = importlib.import_module(f"dbabrain.sql_tasks.{module_name}")
        if hasattr(module, name):
            monkeypatch.setattr(module, name, value)
            hit = True
    assert hit, f"no SQL-task runner module binds {name!r}"


@pytest.fixture(autouse=True)
def _no_test_writes_the_credential_manager(monkeypatch):
    """The Windows credential manager is the account's own, and it outlives the test that wrote it (2.7.0.82).

    Two tests stored made-up share logins on the PC that ran them: they faked ``cmdkey``, and 2.88.31 had moved the write to
    ``CredWriteW``. A test about the write puts its own function here; any other that reaches it fails, naming itself."""
    from dbabrain.common import smb

    reached: list[str] = []
    monkeypatch.setattr(smb, "_credential_write", lambda target, _user, _password: reached.append(target))
    yield
    assert not reached, f"this test would have stored a login for {reached} in this PC's credential manager"


@pytest.fixture(autouse=True)
def _no_lockdown_unless_the_test_is_about_it(request, monkeypatch):
    """A lockdown (1.220) is read from the runtime store, and an unreadable store counts as ON - the
    safe answer in production, where an unknown state must never allow a delete. A test has no store
    to read, so every destructive path would be refused; this answers "off" instead. A test about the
    lockdown itself is marked ``real_lockdown`` and sees the real function."""
    if request.node.get_closest_marker("real_lockdown"):
        return
    from dbabrain.db import lockdown_store

    monkeypatch.setattr(lockdown_store, "lockdown_on", lambda app_config=None: False)
    monkeypatch.setattr(lockdown_store, "refuse_if_locked", lambda app_config, action: None)


#: The suite's data key (2.4.0.1): every catalog a test writes is signed with it, as a registered node's is with its own.
TEST_DATA_KEY = bytes(range(32))
TEST_NODE_ID = "00000000-0000-4000-8000-000000000001"


def suite_signer():
    """A signer holding the suite's data key - what a test hands a catalog it means to be this node's."""
    from dbabrain.db import data_keys, data_signing

    dkid = data_keys.dkid_of(TEST_DATA_KEY)
    return data_signing.Signer(node_id=TEST_NODE_ID, keys={dkid: TEST_DATA_KEY}, signing=dkid)


@pytest.fixture(autouse=True)
def _the_catalog_signs_with_the_suites_data_key(request, monkeypatch):
    """A catalog's writers sign with the node's data key (2.4.0.1), opened from the node's store and its certificate -
    a test has neither, so every write would be refused. The suite's key stands in. A test about the real key is
    marked ``real_data_key``."""
    if request.node.get_closest_marker("real_data_key"):
        return
    from dbabrain.db import data_signing

    signer = suite_signer()
    monkeypatch.setattr(data_signing, "signer_here", lambda data_dir=None, *, key=None: signer)
    # The rows written before signing (phase 2.4) are a node's once-only step; a test's catalog has none to sign, and
    # the door would open the catalog its config names.
    monkeypatch.setattr(data_signing, "require_signed", lambda open_catalog: None)


@pytest.fixture(autouse=True)
def _no_source_database_is_asked_its_clock(request, monkeypatch):
    """An Oracle / PostgreSQL point in time asks the source database its clock (1.385), through the
    node's own inventory and secret store - a test naming a server_id the estate has would connect to
    it. Unasked here: the clock is unknown, as for a source that does not answer. A test about the
    question itself is marked ``real_source_clock``."""
    if request.node.get_closest_marker("real_source_clock"):
        return
    from dbabrain.backup_restore import source_clock

    monkeypatch.setattr(source_clock, "ask", lambda server_id, **_k: (None, "not asked in a test"))


@pytest.fixture(autouse=True)
def _a_restore_reads_its_chain_ahead_from_its_planner(request, monkeypatch):
    """Step 0 of a restore onto another machine reads the chain its copy will bring where the copy reads it - on the
    source or the repository host, through ``plan_transfer`` (2.5.0, item 2.2.0.5). A test of a restore fakes its copy
    and its planner, never the hosts: here step 0 reads the chain from the test's own planner instead, as a restore in
    place does. A test of the reading itself is marked ``real_chain_ahead``."""
    if request.node.get_closest_marker("real_chain_ahead"):
        return
    from dbabrain.backup_restore import restore_flow
    from dbabrain.backup_restore import steps as S

    def from_the_planner(prep, catalog):
        if prep.copy_only:
            return None
        return S.chain_of_planner(prep.planner(
            prep.job, prep.secrets, point_in_time=prep.point_in_time, host=prep.host, data_dir=prep.data_dir,
            dry_run=True, **({"catalog": catalog} if prep.engine in ("oracle", "postgresql", "postgres") else {})),
            engine=prep.engine)

    monkeypatch.setattr(restore_flow, "chain_ahead", from_the_planner)


@pytest.fixture(autouse=True)
def _a_faked_plan_needs_no_facts_of_its_target(monkeypatch):
    """Before a restore copies anything it reads what its plan will need of the target's record - the SID, the home, the
    data directory, the port, the login. A test that fakes the planner of its engine plans from none of them and names a
    target no inventory holds, so there is nothing to read; with the engine's own planner the reading is the real one."""
    from dbabrain.backup_restore import restore_by_id

    real, planners = restore_by_id.read_what_the_target_states, set(restore_by_id._PLANNERS.values())
    monkeypatch.setattr(restore_by_id, "read_what_the_target_states",
                        lambda prep: real(prep) if getattr(prep, "planner", None) in planners else None)


def _staged_catalog_rows(job: Any) -> list[dict[str, Any]]:
    """The catalog rows of what a test stages for a SQL Server restore: each file its test's listing answers, with
    its header LSNs as the catalog's ``chain_*`` columns and its end (the header's, read as UTC) as its catalogued
    end - the catalog that placed exactly those files."""
    from dbabrain.backup_restore import restore_by_id
    from dbabrain.lib.restore.moment import stored_moment

    from dbabrain.lib.restore import windows as windows_target

    landing = getattr(job, "landing", None)
    databases = [None] if landing is None or landing.all_databases else list(landing.sources)
    # The folder the planner lists, as the engine names it (a Windows target's with backslashes).
    folder = restore_by_id._visible_dir(job)
    if len(folder) > 1 and folder[1] == ":":
        folder = windows_target.sql_server_path(folder, field="target_visible_dir")
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for database in databases:
        for kind in ("full", "diff", "log"):
            request = {"db_type": "sqlserver", "path": folder, "target": {}, "kinds": [kind],
                       **({"database_name": database} if database else {})}
            for item in restore_by_id._list_backup_files(request).get("files") or []:
                name = restore_by_id._file_name(str(item.get("path") or ""))
                owner = str(item.get("database_name") or database or "")
                if (owner.lower(), name.lower()) in seen:
                    continue
                seen.add((owner.lower(), name.lower()))
                ended = str(item.get("finished_at_utc") or item.get("finished_at") or "")[:19].replace("T", " ")
                rows.append({"file_name": name, "file_type": kind.upper(), "database_name": owner,
                             "host_path": f"/staged/{len(rows)}/{name}", "verdict": "ok", "state": "present",
                             "backup_ended_at": stored_moment(f"{ended} +00:00") if ended else None,
                             "chain_first": item.get("first_lsn"), "chain_last": item.get("last_lsn"),
                             "chain_checkpoint": item.get("checkpoint_lsn"),
                             "chain_diff_base": item.get("differential_base_lsn")})
    return rows


@pytest.fixture(autouse=True)
def _a_sql_server_line_is_read_from_what_its_test_stages(request, monkeypatch):
    """A planner applies the line the one choice reads from the backup catalog by position (2.7.0.11) - and refuses
    with no catalog. A SQL Server planner test that predates it stages its files through a fake listing and hands no
    catalog: here the line is chosen, by the real ``position_chain.choose``, from catalog rows of exactly what the
    test stages (:func:`_staged_catalog_rows`); an Oracle one restores one level 0 to the moment asked. A test that
    states its chain (:func:`chain_read_by_position`) has that line. A test of the refusal is marked ``real_line``."""
    if request.node.get_closest_marker("real_line"):
        return
    from dbabrain.backup_restore import restore_by_id
    from dbabrain.lib.restore import position_chain
    from dbabrain.lib.restore.moment import parse_moment

    original = restore_by_id._chosen

    def the_tests_line(job, catalog, point_in_time, *, engine):
        from dbabrain.backup_restore import restore_script

        if restore_script._position_chain is not _ORIGINAL_POSITION_CHAIN:
            # The test states the chain itself (chain_read_by_position): that is the line, catalog or none - and a
            # stand-in job that states no db_type is the planner's engine.
            if not getattr(job, "db_type", ""):
                job = _with_db_type(job, engine)
            return original(job, object() if catalog is None else catalog, point_in_time, engine=engine)
        if catalog is None and engine == "oracle" and getattr(job, "oracle_restore_method", "") != "imp":
            # RMAN applies the pieces itself: a test about anything else restores one level 0, to the moment asked.
            return stated_line(["L0.bkp"], engine="oracle", moment=(
                f"{parse_moment(point_in_time):%Y-%m-%d %H:%M:%S}" if point_in_time else ""))
        if catalog is not None or engine != "sqlserver":
            return original(job, catalog, point_in_time, engine=engine)
        landing = getattr(job, "landing", None)
        try:
            return position_chain.choose(
                "sqlserver", _staged_catalog_rows(job), [],
                moment=parse_moment(point_in_time) if point_in_time else None, where=position_chain.SERVER,
                server_id=str(getattr(job, "server_id", "") or ""), root="/staged",
                databases=() if landing is None or landing.all_databases else tuple(landing.sources))
        except (position_chain.ChainNotPlaced, position_chain.ChainRefused) as exc:
            raise restore_by_id.RestoreByIdError(str(exc)) from exc

    monkeypatch.setattr(restore_by_id, "_chosen", the_tests_line)


def _with_db_type(job: Any, engine: str) -> Any:
    import dataclasses
    from types import SimpleNamespace

    if dataclasses.is_dataclass(job):
        return dataclasses.replace(job, db_type=engine)
    return SimpleNamespace(**{**vars(job), "db_type": engine})


def _the_original_position_chain():
    from dbabrain.backup_restore import restore_script

    return restore_script._position_chain


_ORIGINAL_POSITION_CHAIN = _the_original_position_chain()


@pytest.fixture(autouse=True)
def _a_restore_runs_on_a_backup_catalog(request, monkeypatch, tmp_path_factory):
    """A restore runs its kind's list of steps from the backup catalog and records each step there (2.5.0, item
    2.2.0.5): with none open it is refused by name. A test that drives a restore and gives no catalog - most predate
    the rule - runs on a catalog of its own, empty but for the shipped lists, as a node's is on its first day. A test
    of the refusal is marked ``real_catalog_rule``."""
    if request.node.get_closest_marker("real_catalog_rule"):
        return
    from dbabrain.backup_restore import restore_flow
    from dbabrain.db.backup_catalog import BackupCatalogStore

    held: list[Any] = []
    required = restore_flow.required_catalog

    def the_tests_own(catalog, *, restore_id):
        if catalog is not None:
            return required(catalog, restore_id=restore_id)
        if not held:
            store = BackupCatalogStore(tmp_path_factory.mktemp("restore_catalog") / "catalog.sqlite")
            store.initialize()
            held.append(store)
        return held[0]

    monkeypatch.setattr(restore_flow, "required_catalog", the_tests_own)


def run_restore_said(monkeypatch, request: dict[str, Any], said: list, *, target: str = "TGT", source: str = "SRC",
                     **kwargs: Any) -> dict[str, Any]:
    """A restore run the way the workflow runs it - each row of its kind's list called and said there (0.40.0, 1.375;
    2.5.0, 2.2.0.5) - with every message it says appended to ``said`` as ``(phase, message, metadata)``."""
    from dbabrain.backup_restore import workflow

    monkeypatch.setattr(workflow, "emit_backup_restore_event",
                        lambda **k: said.append((k["phase"], k["message"], k["metadata"])))
    say = workflow._RestoreSay(app_config=None, logger=None, notify=None, metadata={},
                               restore_id=str(request.get("restore_id") or ""), target=target, source=source)
    return workflow.run_restore_by_id(request, say=say, **kwargs)


@pytest.fixture(autouse=True)
def _a_node_holds_a_valid_dbabrain_key(request, monkeypatch):
    """Every test's node holds a valid dbabrain key and (2.3) a valid registration certificate, unless it is about
    the gate (1.0.0, K4).

    Reports, backup / restore, SRE, the MCP tools that change something and the assistant refuse to start without
    the certificate, and linking without the key; the suite tests what they do, not that a test machine is not
    registered. A test of the gate itself is marked ``real_key_gate`` and reads the node's stores the way a real run
    does.
    """
    if request.node.get_closest_marker("real_key_gate"):
        return
    from datetime import datetime, timedelta, timezone

    from dbabrain.lib import dbabrain_key

    now = datetime.now(timezone.utc)
    key = dbabrain_key.DbabrainKey(
        kid="test-suite", email="suite@example.com", plan="free", features=tuple(dbabrain_key.FEATURES),
        issued_at=now - timedelta(days=1), expires_at=now + timedelta(days=300), node="suite", skid="",
        server="https://dbabrain-dev.example")  # 2.3: a key names dbabrain.dev's address (srv), or it links nothing
    active = dbabrain_key.KeyStanding("active", key, "the test suite's key", 300.0)
    monkeypatch.setattr(dbabrain_key, "node_standing", lambda *_args, **_kwargs: active)
    from dbabrain.db import node_certificate
    from dbabrain.lib import node_registration

    registered = node_registration.CertificateStanding(
        "active", "the test suite's certificate",
        {"cert_id": "test-suite", "admin_account": "suite@example.com", "node_id": "suite",
         "valid_until": int((now + timedelta(days=13)).timestamp())}, 13.0)
    monkeypatch.setattr(node_certificate, "node_standing", lambda *_args, **_kwargs: registered)
    # Nor does a scan check that key online once a day, or write what it said beside data/.
    from dbabrain.jobs import key_watch

    monkeypatch.setattr(key_watch, "watch", lambda _data_dir, gate, **_kwargs: gate)


def pytest_collection_modifyitems(items):
    """Each test carries its file's kind as a marker - guard, contract, case or unit (``tests/kinds.py``), so
    ``pytest -m guard`` runs the guards and ``-m "not unit"`` everything but a module's own behaviour."""
    import kinds

    seen: dict[Path, str] = {}
    for item in items:
        path = Path(str(item.fspath))
        if path not in seen:
            seen[path] = kinds.kind_of(path)
        item.add_marker(getattr(pytest.mark, seen[path]))


def metric_run(store: Any, run_id: int = 1) -> int:
    """``run_id``, with the metric run it names made first if the store has none (1.536).

    A result row holds its run by a foreign key on both backends, so a test that writes results for a
    made-up run (``run_id=1``) writes that run too - the collector always starts it before it writes."""
    store.initialize()
    with store.connect() as conn:
        if conn.execute("SELECT 1 AS present FROM metric_runs WHERE run_id = ?", (int(run_id),)).fetchone() is None:
            conn.execute("INSERT INTO metric_runs (run_id, started_at, status) VALUES (?, ?, 'SUCCESS')",
                         (int(run_id), "2026-01-01T00:00:00Z"))
    return int(run_id)


def restore_run(catalog: Any, run_id: int = 1) -> int:
    """``run_id``, with the offload or restore run it names made first if the catalog has none (1.536):
    a backup file holds the run that copied it (``offload_run_id``) by a foreign key."""
    catalog.initialize()
    with catalog.connect() as conn:
        if conn.execute("SELECT 1 AS present FROM restore_runs WHERE restore_run_id = ?",
                        (int(run_id),)).fetchone() is None:
            conn.execute("INSERT INTO restore_runs (restore_run_id, action, source_server_id, target_server_id, "
                         "point_in_time, started_at, copy_max_retry) VALUES (?, 'offload', '', '', ?, ?, 0)",
                         (int(run_id), "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"))
    return int(run_id)


def repository_key(store: Any, key_id: int = 1) -> int:
    """``key_id``, with a repository key of that id made first if the store has none (1.536): an
    encrypted copy holds the key that sealed it by a foreign key, and the offload always reads its key
    from that table."""
    store.initialize()
    with store.connect() as conn:
        if conn.execute("SELECT 1 AS present FROM repository_keys WHERE key_id = ?", (int(key_id),)).fetchone() is None:
            conn.execute("INSERT INTO repository_keys (key_id, server_id, algorithm, recipient, identity_envelope, "
                         "created_at, encrypt_until, lifetime_days, created_by) "
                         "VALUES (?, 'REPO', 'age-x25519', 'age1test', '{}', ?, ?, 90, 'test')",
                         (int(key_id), "2026-01-01T00:00:00Z", "2027-01-01T00:00:00Z"))
    return int(key_id)


def stated_line(include, *, engine: str = "sqlserver", moment: str = ""):
    """A ``position_chain.Chosen`` of these paths, with the line a planner applies (2.7.0.11): PostgreSQL's
    ``base/<folder>`` entries its bases (the first the full) and ``wal/<segment>`` its WAL, in order; an Oracle
    path a piece; a SQL Server ``<database>/FULL|DIFF|LOG/<file>`` a file of its database's line."""
    from dbabrain.lib.restore.position_chain import Chosen, Line, LineFile

    paths = tuple(include)
    stop = bool(moment)
    if engine in ("postgresql", "postgres"):
        bases = [p.strip("/").split("/", 1)[1] for p in paths if p.startswith("base/") and p.strip("/") != "base"]
        wal = [p.split("/", 1)[1] for p in paths if p.startswith("wal/") and p.strip("/") != "wal"]
        lines = (Line(database="", files=tuple(
            LineFile(path=f"base/{name}", name=name, kind="FULL_BASE" if index == 0 else "INCR_BASE")
            for index, name in enumerate(bases)) + tuple(
            LineFile(path=f"wal/{name}", name=name, kind="WAL") for name in wal), moment=moment, stop=stop),)
        members = tuple(bases)
    elif engine == "oracle":
        lines = (Line(database="", files=tuple(LineFile(path=p, name=p.rsplit("/", 1)[-1], kind="RMAN_L0")
                                               for p in paths), moment=moment, stop=stop),)
        members = paths
    else:
        by_db: dict[str, list[LineFile]] = {}
        for p in paths:
            parts = p.replace("\\", "/").split("/")
            by_db.setdefault(parts[0] if len(parts) > 2 else "", []).append(LineFile(
                path=p, name=parts[-1], kind=(parts[-2].upper() if len(parts) > 2 else "FULL")))
        lines = tuple(Line(database=db, files=tuple(files), moment=moment, stop=False) for db, files in by_db.items())
        members = paths
    return Chosen(engine=engine, include=paths, paths=paths, members=members, logs=0, first_log="", last_log="",
                  reached=False, said="read by position (stated by the test)", lines=lines)


def chain_read_by_position(monkeypatch, include, *, engine: str = "sqlserver", moment: str = ""):
    """The chain a restore reads by LSN from the backup catalog (2.2.0, 1.592), stated for a test that is about
    something else: ``restore_script._position_chain`` answers these paths (:func:`stated_line`), the copy then takes
    exactly them and the planner applies their line."""
    from dbabrain.backup_restore import restore_script

    chosen = stated_line(include, engine=engine, moment=moment)
    monkeypatch.setattr(restore_script, "_position_chain", lambda job, **_k: chosen)
    return chosen.paths


def shows(text: str | bytes, secret: str) -> bool:
    """Whether ``text`` gives ``secret`` to whoever reads it: as it stands, or inside base64 wherever it starts, of
    UTF-8 or of UTF-16 (PowerShell's). Base64 is not encryption: the plain value alone was looked for once, and a
    passphrase went by on a command line for hours."""
    import base64
    import re

    said = text.decode("latin-1") if isinstance(text, bytes) else text
    if secret in said:
        return True
    for token in re.findall(r"[A-Za-z0-9+/_-]{8,}", said):
        letters = token.replace("-", "+").replace("_", "/")
        for start in range(4):  # the token may be glued to what stands before it
            part = letters[start:]
            part = part[:-1] if len(part) % 4 == 1 else part
            raw = base64.b64decode(part + "=" * (-len(part) % 4))
            if any(secret.encode(encoding) in raw for encoding in ("utf-8", "utf-16-le")):
                return True
    return False


class OracleInstance:
    """An Oracle instance as a restore step sees it (2.2, 1.615): each step's command moves it, and the state
    question (``lib.oracle_state.SCRIPT``) answers its declared JSON - what a real instance says after that step.
    ``reply(command, stdin)`` answers the state question, ``None`` for anything else;
    ``stuck`` names a step after which the instance stays where it was (a step that did not do its work)."""

    def __init__(self, sid: str = "FREE", *, stuck: str = "") -> None:
        self.sid, self.stuck = sid.upper(), stuck
        self.status, self.open_mode = "OPEN", "READ WRITE"

    def reply(self, command: str, stdin: str | None = None) -> dict[str, Any] | None:
        from dbabrain.lib import oracle_state

        script = stdin or command
        if script == oracle_state.SCRIPT:
            lines = [json.dumps({"instance_name": self.sid, "status": self.status})]
            if self.status != "STARTED":
                lines.append(json.dumps({"name": self.sid, "open_mode": self.open_mode,
                                         "database_role": "PRIMARY", "dbid": 1461960322}))
            else:
                lines.append("ORA-01507: database not mounted")
            return {"exit_code": 0, "stdout": "\n".join(lines) + "\n", "stderr": ""}
        moves = [("STARTUP NOMOUNT", "nomount", "STARTED", "MOUNTED"), ("STARTUP MOUNT", "mount", "MOUNTED", "MOUNTED"),
                 ("DUPLICATE DATABASE", "duplicate", "OPEN", "READ WRITE"),
                 ("OPEN RESETLOGS", "open", "OPEN", "READ WRITE")]
        for word, step, status, open_mode in moves:
            if word in script and step != self.stuck:
                self.status, self.open_mode = status, open_mode
        return None


def oracle_state_answer(open_mode: str, *, sid: str = "FREE") -> str:
    """sqlplus's output for ``lib.oracle_state.SCRIPT`` on an instance whose database is ``open_mode`` (2.2, 1.615)."""
    status = "OPEN" if open_mode.startswith("READ") else "MOUNTED"
    return (json.dumps({"instance_name": sid, "status": status}) + "\n"
            + json.dumps({"name": sid, "open_mode": open_mode, "database_role": "PRIMARY", "dbid": 1461960322}) + "\n")


#: The two answers the verify tests ask for most.
ORACLE_OPEN = oracle_state_answer("READ WRITE")
ORACLE_MOUNTED = oracle_state_answer("MOUNTED")


# --------------------------------------------------------------------------- #
# A configuration record its strict model accepts (2.2, P4)
# --------------------------------------------------------------------------- #
#: The shipped examples: every record in them is its model's (``tests/lib/test_a_config_record_that_breaks_its_model_is_left_out.py``).
EXAMPLES = Path(__file__).resolve().parents[1] / "data"


def example_record(file_name: str, path: str, index: int = 0, **fields: Any) -> dict[str, Any]:
    """Record ``index`` of ``path`` (``backup_restore.restores``) in ``data/<file_name>``'s example - a record the
    node's reader keeps - with ``fields`` laid over it; a field given ``None`` is removed.

    Since P4 a configuration file is read through its models and a record that breaks one is left out: a test's
    own three-key entry is not read at all. So a test starts from a whole record and states what it is about."""
    document = json.loads((EXAMPLES / file_name.replace(".json", ".example.json")).read_text(encoding="utf-8"))
    node: Any = document
    for part in path.split("."):
        node = node[part]
    record = copy.deepcopy(node[index])
    for key, value in fields.items():
        if value is None:
            record.pop(key, None)
        else:
            record[key] = value
    return record


def _example_of(object_name: str) -> dict[str, Any]:
    """The first record of ``object_name`` in the shipped examples, found at the reference's ``used_in`` sites."""
    from dbabrain.lib import config_check

    for sites in config_check._sites().values():
        for entry, site in sites:
            if entry["object"] != object_name:
                continue
            example = EXAMPLES / str(site["file"]).replace(".json", ".example.json")
            if not example.is_file():
                continue
            document = json.loads(example.read_text(encoding="utf-8"))
            for _container, _key, record, _label, _many in config_check._places(document, str(site.get("path") or "")):
                if isinstance(record, dict) and entry.get("kind") != "field" and object_name in record:
                    return record[object_name]
                if isinstance(record, dict):
                    return record
    raise KeyError(f"no example record of {object_name} in data/*.example.json")


def whole(object_name: str, record: dict[str, Any]) -> dict[str, Any]:
    """``record`` completed with what its model requires and it does not state, from the shipped example - so a test
    states only what it is about, and the node's reader (P4) still keeps it. Nothing the model leaves optional is
    added: an engine's own fields stay the test's. A value the test states is never changed - one its model refuses
    is the test's to correct."""
    from dbabrain.lib import models

    example = _example_of(object_name)
    required = [name for name, field in models.MODELS[object_name].model_fields.items() if field.is_required()]
    filled = {name: copy.deepcopy(example[name]) for name in required if name not in record and name in example}
    if object_name == "db_instance" and "environment" in filled:
        # The example's instance is production; a test's machine is not, unless it says so (a restore onto
        # production is refused, 1.223).
        filled["environment"] = "lab"
    if object_name == "backup_job" and "level" not in record:
        # A job's level is what its BACKUP_LEVEL or its script says (2.5.0, Q10) - the example's would contradict a
        # log job's BACKUP_LEVEL, and the loader refuses that. The engine is its script's folder.
        from dbabrain.lib.backup_level import level_of_job

        said = level_of_job(Path(str(record.get("script") or "")).parent.name, record.get("env"), record.get("script"))
        if said:
            filled["level"] = said
    return {**filled, **record}


# --------------------------------------------------------------------------- #
# A backup script's receipt, as the scripts print it (2.2, 1.620)
# --------------------------------------------------------------------------- #
def receipt_file(db: str, file_type: str, path: str, *, sha: str = "a" * 64, verify: str = "passed",
                 size: Any = 1024, **more: Any) -> str:
    """One ``{"backup_file": ...}`` line - the declared ``output_receipt_backup_file``, every required field
    stated, as a script prints it; ``more`` adds or replaces fields (``note``, ``start``, ``chain``,
    ``encrypted``, ``host_path``, ``container`` ...)."""
    item = {"db": db, "type": file_type, "size": size, "sha256": sha, "verify": verify, "encrypted": False,
            "start": "", "host_path": path, "container": "", "path": path, **more}
    return json.dumps({"backup_file": item}, separators=(",", ":"))


def step_row(function: str, number: int, name: str) -> dict[str, Any]:
    """A run's step as step 0 wrote it (2.5.0, item 2.2.0.5): a backup message says the row's number and name, never
    a title of its own."""
    return {"function": function, "number": number, "name": name}


def no_repository() -> Any:
    """A backup entry's offload fields stating it has no repository - every entry states them (rule R50), and since
    2.5.0 its run's repository steps are ``off`` by ``offload_enabled`` (item 2.2.0.5): an entry that states none is
    refused at step 0."""
    from dbabrain.lib.offload import BackupOffload

    return BackupOffload(enabled=False, server_id="", folder="", copy_max_retry=0, scan="none", delete_source=False,
                         source_share="", source_username="", source_password_ref="")


def receipt_result(status: str = "ok", **fields: Any) -> str:
    """The ``{"result": ...}`` line a script ends with - the declared ``output_script_result``."""
    return json.dumps({"result": {"status": status, **fields}}, separators=(",", ":"))


def script_json_helpers(script: Any) -> str:
    """A bash backup script's own ``json_text`` / ``json_int`` / ``json_bool`` (2.2, 1.620): a block cut out of
    the script prints its receipt through them, so a harness that runs the block carries them first."""
    text = Path(script).read_text(encoding="utf-8")
    return text[text.index("json_text() {"):text.index("die() {")]


def stop_step(step: str, *, pid: Any = None, found: Any = None, alive: Any = None, session_id: Any = None,
              database: Any = None) -> str:
    """One ``{"stop_step": ...}`` line as a backup stop script prints it (``output_receipt_stop_step``, 2.2, 1.624)."""
    return json.dumps({"stop_step": {"step": step, "pid": pid, "found": found, "alive": alive,
                                     "session_id": session_id, "database": database}}, separators=(",", ":"))


# --------------------------------------------------------------------------- #
# A local MCP call runs as a stated user (2.3, the operator 2026-12-17)
# --------------------------------------------------------------------------- #
#: The admin user a test node's local (stdio) calls run as, and the email it is tied to.
LOCAL_USER_ID, LOCAL_ACCOUNT = "local-admin", "local-admin@example.org"


def run_locally_as_an_admin(node: Any) -> Any:
    """Make ``node`` (an ``mcp.server.Node``) answer local calls as :data:`LOCAL_USER_ID`, an admin tied to an email -
    since 2.3 a local call runs as the node's stated ``local_user_id``, checked and stored in ``mcp_requests`` like a
    relayed one, and ``local_user_id`` null refuses it. Writes the node's ``mcp_tools.json`` (the shipped one, or the
    test's own) with that field, and a SQLite store beside the data folder holding the user; answers the store. A test
    of what a tool does starts from here; a test of who may call holds its own users."""
    from dbabrain.db import mcp_requests as requests
    from dbabrain.db.store import DbaBrainStore
    from dbabrain.lib import mcp_tools as tools
    from dbabrain.lib.json_io import load_json_file
    from dbabrain.lib.mcp_rights import load_tool_levels
    from dbabrain.mcp import users as node_users

    data = Path(node.data_dir)
    data.mkdir(parents=True, exist_ok=True)
    own = data / tools.FILE_NAME
    document = load_json_file(own if own.is_file() else
                              Path(tools.__file__).resolve().parents[1] / "mcp" / "catalogue" / tools.FILE_NAME)
    document["local_user_id"] = LOCAL_USER_ID
    own.write_text(json.dumps(document), encoding="utf-8")
    store = DbaBrainStore(data.parent / f"{data.name}_local_caller.sqlite")
    store.initialize()
    admin = {"user_id": LOCAL_USER_ID, "level": load_tool_levels(data_dir=data).admin_level, "roles": [], "grants": [],
             "allowed_apps": ["claude.ai"], "tunnel_key_seconds": None, "active": True, "added_by": LOCAL_USER_ID,
             "note": "the admin a test node's local calls run as"}
    if requests.live_binding(store, LOCAL_USER_ID) is None:
        requests.user_upsert_tied(store, admin, LOCAL_ACCOUNT, by="test")
    node._users = node_users.NodeUsers(node, store_=store)
    return store


@pytest.fixture
def restore_from_the_store(monkeypatch, tmp_path, restore_targets_are_lab):
    """A restore run through its kind's rows (2.5.0, item 2.2.0.5) on a catalog of its own, every host faked: the
    copy, the planner, each ``common.cli`` step and the metadata replay. ``run(job, plan=...)`` answers what the run
    answered (or raises what it raised); ``run.catalog`` is the catalog it wrote its rows into, ``run.said`` the
    ``(phase, title)`` of every message, ``run.ops`` the operations sent, ``run.copies`` the copies made."""
    from dbabrain.backup_restore import restore_by_id, restore_script, workflow
    from dbabrain.db.backup_catalog import BackupCatalogStore

    catalog = BackupCatalogStore(tmp_path / "restore_steps.sqlite")
    catalog.initialize()
    said: list[tuple[str, str]] = []
    ops: list[str] = []
    copies: list[dict[str, Any]] = []

    def run(job, *, plan, fail_op=None, verify=None, copy=None, request=None, copy_fails=None,
            metadata=None, finish=True, execute=None, replay=None, prune=None):
        """``execute``, ``replay``, ``prune``: a test's own stand-in for the step command, the metadata replay or the
        staging cleanup, in place of the harness's."""
        monkeypatch.setattr(restore_script, "load_script_restores", lambda _p=None: [job])
        monkeypatch.setattr(restore_by_id, "_host_block", lambda j, **_: {"host": "h"})
        monkeypatch.setattr(restore_by_id, "assert_target_is_not_source", lambda *a, **k: None)
        monkeypatch.setitem(restore_by_id._PLANNERS, job.db_type, lambda *a, **k: [dict(step) for step in plan])
        monkeypatch.setattr("dbabrain.backup_restore.backup.resolve_ssh_target",
                            lambda *a, **k: SimpleNamespace(host="h", port=22, username="u", container_name="c",
                                                            key_file=None, server_id=a[0] if a else ""))

        def transfer(*_a, **k):
            copies.append(k)
            if copy_fails is not None:
                raise copy_fails
            return dict(copy or {"copied": 3, "skipped": 0, "bytes_copied": 300, "include": ["x"],
                                 "restore_run_id": k.get("restore_run_id")})

        def sent(op, _request):
            ops.append(op)
            if op == fail_op:
                raise restore_by_id.RestoreByIdError(f"{op} failed: the engine refused it")
            if op == "verify-restore":
                return dict(verify or {"ok": True, "checked": 1, "failed": 0, "databases": []})
            return {"ok": True}

        monkeypatch.setattr(restore_script, "transfer_backup_to_target", transfer)
        monkeypatch.setattr(restore_script, "prune_staged_backups",
                            prune or (lambda *a, **k: {"ran": True, "pruned": 0, "retention_seconds": 259200}))
        monkeypatch.setattr(restore_script, "replay_metadata_phase",
                            replay or (lambda job, *, phase, data_dir=None, on_phase=None, restored=None: (
                                "", dict(metadata or {"ok": True, "target": "TGT"}))))
        monkeypatch.setattr(restore_by_id, "_execute", (lambda op, request: (ops.append(op), execute(op, request))[1])
                            if execute else sent)
        monkeypatch.setattr(workflow, "emit_backup_restore_event",
                            lambda **k: said.append((k["phase"], k["metadata"]["flow_title"])))
        say = workflow._RestoreSay(app_config=None, logger=None, notify=None, metadata={}, restore_id=job.restore_id,
                                   target=str(job.target_server_id), source=str(job.server_id))
        try:
            answer = workflow.run_restore_by_id({"restore_id": job.restore_id, **(request or {})}, say=say,
                                                catalog=catalog)
        except Exception as exc:
            if finish:
                say.finished(status="error", error=str(exc))
            raise
        if finish and not answer.get("dry_run"):
            say.finished(status="done", copy_only=bool(answer.get("copy_only")))
        return answer

    run.catalog, run.said, run.ops, run.copies = catalog, said, ops, copies
    return run


def restore_entry(db_type: str = "sqlserver", **fields: Any) -> Any:
    """A restore entry as the loader gives it, onto another machine (``is_remote``), stating what decides its run -
    its action, its kind's match - and what its copy and check read. ``fields`` over the defaults. A dataclass, as the
    loader's is: a copy-only run replaces its action."""
    import dataclasses

    from dbabrain.backup_restore.server_metadata import ServerMetadataPlan
    from dbabrain.lib import restore_space
    from dbabrain.lib.integrity import RestoreIntegrity

    values = {
        "restore_id": "APP_TO_LAB", "db_type": db_type, "label": f"APP_TO_LAB ({db_type})", "action": "restore",
        "oracle_restore_method": "rman" if db_type == "oracle" else "", "server_id": "SRC-01",
        "target_server_id": "LAB-01", "target_container": "", "is_remote": True, "env": {}, "env_secrets": {},
        "backup_dir": "/b/APP", "source_backup_host_dir": "/b/APP", "target_backup_dir": "/stage/APP",
        "target_visible_dir": "/stage/APP", "cleanup_retention": 259200, "copy_mode": "auto",
        "space_check": restore_space.SpaceCheck(), "staging_copy_timeout_seconds": 86400,
        "hash_timeout_seconds": 3600, "staging_listing_timeout_seconds": 600, "staging_stall_seconds": 300,
        "copy_selection": "chain", "copy_recent_hours": 24, "staging_marker": "",
        "integrity": RestoreIntegrity(copy_retry_interval_seconds=0), "landing": landing_of(), "checkdb": True,
        "server_metadata": ServerMetadataPlan(enabled=False, phases=("pre-database", "post-database")),
        **fields}
    return dataclasses.make_dataclass("RestoreEntry", list(values))(**values)


def run_rows(catalog, restore_id: str = "APP_TO_LAB") -> list[dict[str, Any]]:
    """The ``run_steps`` rows of the restore's last run, in their order."""
    from dbabrain.db import flow_steps as FS

    with catalog.connect() as conn:
        run_id = conn.execute("SELECT MAX(restore_run_id) AS id FROM restore_runs WHERE restore_id = ?",
                              (restore_id,)).fetchone()["id"]
        return FS.run_steps_of(conn, restore_run_id=int(run_id))


def console_settings(**stated):
    """The console's settings as the shipped ``webhost_config.json`` states them, with ``stated`` over them."""
    from dbabrain.webhost.app import WebSettings

    shipped = Path(__file__).resolve().parents[1] / "dbabrain" / "webhost" / "catalogue" / "webhost_config.json"
    return WebSettings.from_payload({"web": {**json.loads(shipped.read_text(encoding="utf-8"))["web"], **stated}})
