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

import importlib
import io
import json
from pathlib import Path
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
            "env": "test",
            "enabled": True,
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
        {"db_instance_name": "sqlserver_192.0.2.10", "server_id": "ACME-192-0-2-10",
         "ip": "192.0.2.10", "port": 1433, "db_type": "sqlserver", "enabled": True},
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
        "lockout_minutes": 10, "min_level_view": 1, "min_level_edit": 50, "min_level_run": 50,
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
#: estate's), and 2.0.0's CI failed five tests that read it there. The binds, the unlock file and the image are the
#: worker's; nothing else of that file is needed.
WORKER_COMPOSE_STAND_IN = """\
# A worker's compose, as the deploy bundle lays it out (a stand-in for the tests).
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
"""


def worker_compose() -> str:
    """The worker's compose file as this checkout has it: the operator's ``docker-compose.runtime.yml`` - the one a
    deploy rewrites, so the operator's suite keeps checking it - else :data:`WORKER_COMPOSE_STAND_IN` (the
    ``shipped_config`` rule, for a file that is never shipped)."""
    real = _REPO_ROOT / "docker-compose.runtime.yml"
    return real.read_text(encoding="utf-8") if real.is_file() else WORKER_COMPOSE_STAND_IN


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
SUITE_NOTIFY_LEVELS: tuple[str, ...] = ("backup", "sql", "restore", "sla", "control")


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

#: What the readers of a redirected file keep in a module global: emptied for each test, or the
#: first test's file - whichever path it read - would answer for every later one.
CACHES_OF_REDIRECTED_FILES: tuple[str, ...] = (
    "dbabrain.reports.server_series._METRIC_LABELS",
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
    """
    from dbabrain.transport import common_cli

    real_run = common_cli.run

    def run(command, request, **kwargs):
        if command != "metric-batch":
            return real_run(command, request, **kwargs)
        from dbabrain.common import metric_batch

        return json.loads(json.dumps(metric_batch.run(json.loads(json.dumps(request)))))

    monkeypatch.setattr(common_cli, "run", run)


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


def landing_of(*names: str):
    """What a stand-in SQL Server restore job states it restores: each database under its own name.

    Since 0.39.0 (1.362) the plan reads the entry's ``database_mappings`` / ``restore_all_databases``
    (:mod:`dbabrain.lib.restore.landing`), not ``env.MSSQL_DATABASES``; a job that states neither is
    refused. ``landing_of()`` with no name is ``restore_all_databases: true``.
    """
    from dbabrain.lib.restore.landing import Landing

    return Landing(names=tuple((name, name) for name in names), all_databases=not names)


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


def run_restore_said(monkeypatch, request: dict[str, Any], said: list, *, engine: str = "sqlserver",
                     target: str = "TGT", source: str = "SRC", **kwargs: Any) -> dict[str, Any]:
    """A restore run the way the workflow runs it - each step called and said there (0.40.0, 1.375) - with
    every message it says appended to ``said`` as ``(phase, message, metadata)``."""
    from dbabrain.backup_restore import workflow

    monkeypatch.setattr(workflow, "emit_backup_restore_event",
                        lambda **k: said.append((k["phase"], k["message"], k["metadata"])))
    say = workflow._RestoreSay(app_config=None, logger=None, notify=None, metadata={},
                               restore_id=str(request.get("restore_id") or ""), engine=engine, target=target,
                               source=source)
    return workflow.run_restore_by_id(request, say=say, **kwargs)


@pytest.fixture(autouse=True)
def _a_node_holds_a_valid_dbabrain_key(request, monkeypatch):
    """Every test's node holds a valid dbabrain key, unless it is about the key (1.0.0, K4).

    Reports, backup / restore, SRE and the MCP server refuse to start without one; the suite tests
    what they do, not that a test machine has no key. A test of the gate itself is marked
    ``real_key_gate`` and reads the node's store the way a real run does.
    """
    if request.node.get_closest_marker("real_key_gate"):
        return
    from datetime import datetime, timedelta, timezone

    from dbabrain.lib import dbabrain_key

    now = datetime.now(timezone.utc)
    key = dbabrain_key.DbabrainKey(
        kid="test-suite", email="suite@example.com", plan="free", features=tuple(dbabrain_key.FEATURES),
        issued_at=now - timedelta(days=1), expires_at=now + timedelta(days=300), node="suite", skid="")
    active = dbabrain_key.KeyStanding("active", key, "the test suite's key", 300.0)
    monkeypatch.setattr(dbabrain_key, "node_standing", lambda *_args, **_kwargs: active)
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
