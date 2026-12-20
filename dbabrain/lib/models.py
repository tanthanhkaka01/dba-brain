# A field names the model of its child object, which is built later by its own factory: the name is found in this
# module's namespace when the class builds (model_rules.Models), never at import - so it is undefined to a linter.
# ruff: noqa: F821
"""Every shared object as a strict pydantic model - GENERATED, do not edit.

Rendered from ``shared_config_objects.json`` by ``dbabrain.lib.request_types.render_models`` and held to it by
``tests/lib/test_the_models_are_the_reference_rendered.py``. Change the reference, then write this file again with
``python -m dbabrain.control.cli request-types --write``. What the models share - strict, closed, failing by
name, and the readings they deliberately leave out - is ``dbabrain.lib.model_rules``.

``MODELS`` maps each object's name in the reference to its class, built the first time it is asked for;
``COMMAND_REQUESTS`` / ``COMMAND_ANSWERS`` name each ``common.cli`` command's request and answer objects.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Annotated, Any, Literal

from pydantic import Field, StrictBool, StrictFloat, StrictInt, StrictStr

from dbabrain.lib.model_rules import NOT_BLANK, UNIQUE, Declared, Models, checked_by, map_of



def _TimeWindow() -> type[Declared]:
    class TimeWindow(Declared):
        'When something may run, how often, and how long it may take.'

        object_name = 'time_window'
        from_year: Annotated[StrictInt, Field(ge=1970, le=9999)] | None = None
        to_year: Annotated[StrictInt, Field(ge=1970, le=9999)] | None = None
        from_month: Annotated[StrictInt, Field(ge=1, le=12)] | None = None
        to_month: Annotated[StrictInt, Field(ge=1, le=12)] | None = None
        from_day: Annotated[StrictInt, Field(ge=1, le=31)] | None = None
        to_day: Annotated[StrictInt, Field(ge=1, le=31)] | None = None
        from_hour: Annotated[StrictInt, Field(ge=0, le=23)] | None = None
        to_hour: Annotated[StrictInt, Field(ge=0, le=23)] | None = None
        from_minute: Annotated[StrictInt, Field(ge=0, le=59)] | None = None
        to_minute: Annotated[StrictInt, Field(ge=0, le=59)] | None = None
        repeat_interval: Annotated[StrictInt, Field(ge=-1)] | None = None
        retry_interval: Annotated[StrictInt, Field(ge=0)] | None = None
        timeout: Annotated[StrictInt, Field(ge=0)] | None = None
        weekdays: Annotated[list[Literal[1, 2, 3, 4, 5, 6, 7]], UNIQUE] | None = None
    return TimeWindow


def _Notify() -> type[Declared]:
    class Notify(Declared):
        'Who hears that something ran, that it warned, and that it failed.'

        object_name = 'notify'
        logging_on_run: NotifyRule | StrictBool | None = None
        alert_on_warning: NotifyRule | StrictBool
        alert_on_error: NotifyRule | StrictBool | None = None
    return Notify


def _NotifyRule() -> type[Declared]:
    class NotifyRule(Declared):
        'One notification switch: notify or not, at which level, optionally to which chat.'

        object_name = 'notify_rule'
        enabled: StrictBool = None
        telegram_chat: StrictStr | None = None
        chat_id: StrictStr | None = None
    return NotifyRule


def _Output() -> type[Declared]:
    class Output(Declared):
        'What a scheduled SQL task does with its result set: nothing, rows in the chat, or a file.'

        object_name = 'output'
        f_format: Literal['none', 'plain', 'xlsx', 'csv', 'txt', 'xml', 'json', ''] | None = Field(default=None, alias='format')
        telegram_chat: StrictStr | None = None
        chat_id: StrictStr | None = None
        max_rows: Annotated[StrictInt, Field(ge=1, le=5000)] | None = None
    return Output


def _CmdAccess() -> type[Declared]:
    class CmdAccess(Declared):
        "How to reach a HOST's operating system - the block metrics and host_ops read."

        object_name = 'cmd_access'
        enabled: StrictBool = None
        method: Literal['local', 'ssh', 'winrm', 'wmi']
        host: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
        shell: StrictStr | None = None
        shell_version: StrictStr | None = None
        auth_type: Literal['key', 'password', ''] | None = None
        key_file: StrictStr | None = None
        ssl: StrictBool | None = None
        smb_min_protocol: Literal['NT1', 'SMB2', 'SMB2_02', 'SMB2_10', 'SMB3', 'SMB3_00', 'SMB3_02', 'SMB3_11', ''] | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        password_ref: StrictStr | None = None
        passphrase: StrictStr | None = None
    return CmdAccess


def _SqlAccess() -> type[Declared]:
    class SqlAccess(Declared):
        "How to reach a DATABASE when a normal driver cannot - the legacy transports, and run-sql on the database's own host."

        object_name = 'sql_access'
        method: Literal['direct', 'api', 'subprocess', 'host', ''] | None = None
        bridge_url: StrictStr | None = None
        mode: Literal['normal', 'sysdba', ''] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
        secret_ref: StrictStr | None = None
        connect_ref: StrictStr | None = None
        login: Literal['os', 'database', ''] | None = None
        container: StrictStr | None = None
        run_as: StrictStr | None = None
        client_path: StrictStr | None = None
        oracle_sid: StrictStr | None = None
        role: Literal['SYSDBA', 'SYSOPER', 'SYSBACKUP', 'SYSDG', 'SYSKM', ''] | None = None
    return SqlAccess


def _CleanupRetention() -> type[Declared]:
    class CleanupRetention(Declared):
        'How long a directory of backups keeps them, in SECONDS, spelled one way.'

        object_name = 'cleanup_retention'
        cleanup_retention: Annotated[StrictInt, Field(ge=0)] | Annotated[dict[str, Any], checked_by('dbabrain.lib.cleanup_retention.problems')]
        target_retention_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        retention_days: Annotated[StrictInt, Field(ge=0)] | None = None
    return CleanupRetention


def _AppCommand() -> type[Declared]:
    class AppCommand(Declared):
        'One scheduled process the daemon runs: what it is, where it runs, when, and how many at once.'

        object_name = 'app_command'
        app_command_id: Annotated[StrictStr, NOT_BLANK, Field(min_length=1)]
        sort_order: Annotated[StrictInt, Field(ge=0)]
        app_code: Annotated[StrictStr, NOT_BLANK]
        app_name: Annotated[StrictStr, NOT_BLANK]
        display_name: Annotated[StrictStr, NOT_BLANK]
        log_scope: Annotated[StrictStr, NOT_BLANK, Field(min_length=1)]
        working_dir: StrictStr
        command_text: Annotated[StrictStr, NOT_BLANK]
        active: StrictBool
        node_role: Literal['master', 'worker', 'all']
        run_mode: Literal['sync', 'async']
        max_parallel: Annotated[StrictInt, Field(ge=1, le=32)]
        time_window: TimeWindow
        note: StrictStr
    return AppCommand


def _BackupEntry() -> type[Declared]:
    class BackupEntry(Declared):
        "One machine's backup registration in restore_config.json -> backup_restore.backups: what to back up and where to put it. It carries NO schedule of its own."

        object_name = 'backup_entry'
        backup_id: Annotated[StrictStr, NOT_BLANK]
        server_id: Annotated[StrictStr, NOT_BLANK]
        db_type: Literal['sqlserver', 'oracle', 'postgresql']
        oracle_backup_method: Literal['rman', 'exp', 'expdp'] | None = None
        oracle_rman_compression: Literal['basic', 'none'] | None = None
        backup_dir: Annotated[StrictStr, NOT_BLANK]
        jobs: list[dict[str, Any]]
        env_secrets: dict[str, Any]
        offload_enabled: StrictBool
        offload_server_id: StrictStr
        offload_folder: StrictStr
        offload_copy_max_retry: Annotated[StrictInt, Field(ge=0, le=10)]
        offload_scan: Literal['none', 'clamav']
        offload_delete_source: StrictBool
        offload_source_keeps_newest_chain: StrictBool
        offload_files_since: StrictStr
        offload_copy_overwrite: StrictBool
        offload_encrypt: StrictBool
        offload_encrypt_key_days: Annotated[StrictInt, Field(ge=1, le=3650)]
        offload_transfer: Literal['cat', 'sftp']
        offload_repository_check: StrictBool
        offload_source_share: StrictStr
        offload_source_username: StrictStr
        offload_source_password_ref: StrictStr
        offload_retention: Annotated[dict[str, Any], checked_by('dbabrain.lib.offload.retention_problems')]
        offload_files_per_pass: Annotated[StrictInt, Field(ge=1, le=10000)]
        offload_copy_retry_interval_seconds: Annotated[StrictInt, Field(ge=0, le=3600)]
        offload_retry_interval_seconds: Annotated[StrictInt, Field(ge=0)]
        offload_run_timeout_seconds: Annotated[StrictInt, Field(ge=60)]
        offload_copy_timeout_seconds: Annotated[StrictInt, Field(ge=60)]
        offload_hash_timeout_seconds: Annotated[StrictInt, Field(ge=60)]
        offload_stall_seconds: Annotated[StrictInt, Field(ge=10, le=86400)]
        offload_smb_timeout_seconds: Annotated[StrictInt, Field(ge=5, le=3600)]
        active: StrictBool
        server_metadata: dict[str, Any] | None = None
        note: Annotated[StrictStr, NOT_BLANK] | None = None
        scrub_files_per_run: Annotated[StrictInt, Field(ge=0, le=1000)]
        late_hash_window_seconds: Annotated[StrictInt, Field(ge=0, le=604800)]
        unrecorded_recover_window_seconds: Annotated[StrictInt, Field(ge=0, le=604800)]
    return BackupEntry


def _BackupJob() -> type[Declared]:
    class BackupJob(Declared):
        "One scheduled piece of work inside a backup_entry's jobs[]: a level, a script, and the schedule that decides when it runs. THE SCHEDULE LIVES HERE, not on the entry."

        object_name = 'backup_job'
        job: Annotated[StrictStr, NOT_BLANK]
        script: Annotated[StrictStr, NOT_BLANK] | None = None
        level: Literal['full', 'diff', 'log']
        databases: list[StrictStr]
        all_databases: StrictBool
        env: dict[str, Any]
        time_window: TimeWindow
        cleanup_retention: Annotated[StrictInt, Field(ge=0)] | None = None
        notify: Notify
        active: StrictBool
        note: Annotated[StrictStr, NOT_BLANK] | None = None
    return BackupJob


def _RestoreEntry() -> type[Declared]:
    class RestoreEntry(Declared):
        'One restore drill in restore_config.json -> backup_restore.restores: which backup to take, which machine to put it on, and when. It carries its schedule DIRECTLY, unlike a backup_entry.'

        object_name = 'restore_entry'
        restore_id: Annotated[StrictStr, NOT_BLANK]
        server_id: Annotated[StrictStr, NOT_BLANK] | None
        target_server_id: Annotated[StrictStr, NOT_BLANK] | None
        database_mappings: list[Any] | None = None
        server_metadata: dict[str, Any] | None = None
        time_window: TimeWindow
        cleanup_retention: Annotated[StrictInt, Field(ge=0)]
        notify: Notify
        active: StrictBool
        checkdb: StrictBool
        checkdb_timeout_seconds: Annotated[StrictInt, Field(ge=60, le=86400)]
        checkdb_jobs: Annotated[StrictInt, Field(ge=1, le=16)]
        tier: Literal['daily', 'weekly', 'monthly', ''] | None
        overwrite_existing: StrictBool
        restore_onto_source: StrictBool = None
        oracle_restore_method: Literal['rman', 'imp'] | None = None
        allow_production_target: StrictBool
        restore_all_databases: StrictBool = None
        note: Annotated[StrictStr, NOT_BLANK] | None = None
        copy_file_patterns: list[StrictStr] | None = None
        copy_recent_hours: Annotated[StrictInt, Field(ge=1)] = None
        copy_selection: Literal['chain', 'window']
        space_check: RestoreSpaceCheck
        integrity: Integrity
        action: Literal['restore', 'copy_only']
        restore_from: Literal['server', 'repository']
        sql_runs_as: dict[str, Any] = None
        env: dict[str, Any] = None
        env_secrets: dict[str, Any] = None
        db_type: Annotated[StrictStr, NOT_BLANK]
        script: Annotated[StrictStr, NOT_BLANK]
        backup_dir: Annotated[StrictStr, NOT_BLANK]
        source_backup_host_dir: Annotated[StrictStr, NOT_BLANK] = None
        target_backup_dir: Annotated[StrictStr, NOT_BLANK] = None
        target_container: StrictStr = None
        target_visible_dir: StrictStr | None = None
        copy_mode: Literal['auto', 'cat', 'sftp'] = None
        staging_marker: Annotated[StrictStr, NOT_BLANK] = None
        full_backup_subdir: Annotated[StrictStr, NOT_BLANK] = None
        execution_mode: Literal['sync', 'unsync'] = None
    return RestoreEntry


def _Integrity() -> type[Declared]:
    class Integrity(Declared):
        'How a restore or a copy-only run proves each staged file before it is used: checksum before and after the copy, and how many times a bad copy is copied again.'

        object_name = 'integrity'
        copy_max_retry: Annotated[StrictInt, Field(ge=0, le=10)]
        copy_retry_interval_seconds: Annotated[StrictInt, Field(ge=0, le=3600)]
        verify_source_before_copy: StrictBool
        uncatalogued: Literal['compare_copy', 'refuse', '']
        engine_verify_before_restore: StrictBool
        algorithm: Literal['sha256', '']
    return Integrity


def _SqlCommand() -> type[Declared]:
    class SqlCommand(Declared):
        'WHAT a scheduled SQL task runs: its script or scripts, the engine, and anything that feeds it rows.'

        object_name = 'sql_command'
        sql_id: Annotated[StrictInt, Field(ge=1)]
        sql_code: Annotated[StrictStr, NOT_BLANK, Field(min_length=1)]
        display_name: Annotated[StrictStr, NOT_BLANK]
        db_type: Literal['sqlserver', 'oracle', 'postgresql']
        script_type: Literal['single', 'array', 'folder']
        script_path: Annotated[StrictStr, NOT_BLANK] | None = None
        script_paths: list[Any] | None = None
        final_script_paths: list[Any] | None = None
        version_from: StrictStr | None = None
        version_to: StrictStr | None = None
        active: StrictBool | None = None
        parameters: list[Any] | None = None
        autocommit: StrictBool | None = None
        progress_per_file: StrictBool | None = None
        input_type: Literal['none', 'python'] | None = None
        f_input: dict[str, Any] | None = Field(default=None, alias='input')
        note: StrictStr | None = None
    return SqlCommand


def _SqlTarget() -> type[Declared]:
    class SqlTarget(Declared):
        'WHERE and WHEN a SQL task runs: one server, one database, one schedule, one route for its output.'

        object_name = 'sql_target'
        sql_id: Annotated[StrictInt, Field(ge=1)]
        target_no: Annotated[StrictInt, Field(ge=0)]
        server_id: Annotated[StrictStr, NOT_BLANK]
        db_type: Literal['sqlserver', 'oracle', 'postgresql', ''] | None = None
        service_name: StrictStr | None = None
        instance_name: StrictStr | None = None
        database_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        time_window: TimeWindow | None = None
        active: StrictBool | None = None
        notify: Notify
        output: Output
        sql_access: SqlAccess | None = None
        note: StrictStr | None = None
    return SqlTarget


def _DbInstance() -> type[Declared]:
    class DbInstance(Declared):
        'One machine or database instance in the inventory: how to reach it, what it is, and what runs against it.'

        object_name = 'db_instance'
        server_id: Annotated[StrictStr, NOT_BLANK]
        site: Annotated[StrictStr, NOT_BLANK]
        environment: Annotated[StrictStr, NOT_BLANK]
        ip: Annotated[StrictStr, NOT_BLANK]
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
        db_type: Literal['sqlserver', 'oracle', 'postgresql', 'mysql', 'postgres', 'host', ''] | None
        instance_name: StrictStr | None = None
        service_name: StrictStr | None = None
        database_name: StrictStr | None = None
        database_names: list[Any] | None = None
        sid: StrictStr | None = None
        major_version: Annotated[StrictInt, Field(ge=1)] | None = None
        server_name: StrictStr | None = None
        default_credential_name: StrictStr | None = None
        os: StrictStr | None = None
        platform: Literal['windows', 'linux', ''] | None = None
        owner: StrictStr | None = None
        active: StrictBool | None
        status_os: StrictStr | None = None
        status_db: StrictStr | None = None
        status_connect: StrictStr | None = None
        metrics: dict[str, Any] | None = None
        report_policy: dict[str, Any] | None = None
        reports: dict[str, Any] | StrictBool | None = None
        alerts: dict[str, Any] | StrictBool | None = None
        cmd_access: CmdAccess | None = None
        sql_access: SqlAccess | None = None
        container_name: StrictStr | None = None
        target_id: StrictStr | None = None
        sqlserver_driver: StrictStr | None = None
        sqlserver_tls_verify: StrictBool = None
        sort_order: Annotated[StrictInt, Field(ge=0)] | None = None
        db_instance_name: StrictStr | None = None
        note: StrictStr | None = None
        oracle_home: StrictStr | None = None
        pg_bin_dir: StrictStr | None = None
        pg_data_dir: StrictStr | None = None
    return DbInstance


def _DbabrainNode() -> type[Declared]:
    class DbabrainNode(Declared):
        "This dbabrain node's own record - a server_id an MCP grant names for the tools that reach no server (the store, the target list); never collected."

        object_name = 'dbabrain_node'
        server_id: Annotated[StrictStr, NOT_BLANK]
        store_server_id: Annotated[StrictStr, NOT_BLANK]
        host_server_id: Annotated[StrictStr, NOT_BLANK]
        note: Annotated[StrictStr, NOT_BLANK]
    return DbabrainNode


def _TelegramSupportCommand() -> type[Declared]:
    class TelegramSupportCommand(Declared):
        'One /spbot_ command: who may send it, where, and what it runs.'

        object_name = 'telegram_support_command'
        command_id: Annotated[StrictInt, Field(ge=1)]
        command_text: Annotated[StrictStr, NOT_BLANK]
        menu_description: StrictStr | None = None
        command_type: Annotated[StrictInt, Field(ge=-1, le=100)]
        node_role: Literal['master', 'worker', 'all', 'both', 'any', ''] | None = None
        sort_order: Annotated[StrictFloat, Field(ge=0)] | None = None
        reply_default: Annotated[StrictInt, Field(ge=0, le=1)] | None = None
        reply_text: StrictStr | None = None
        reply_parse_mode: StrictStr | None = None
        reply_with_name: Annotated[StrictInt, Field(ge=0, le=1)] | None = None
        is_group: Annotated[StrictInt, Field(ge=0, le=1)] | None = None
        is_private: Annotated[StrictInt, Field(ge=0, le=1)] | None = None
        need_file: Annotated[StrictInt, Field(ge=0, le=1)] | None = None
        action_type: Literal['cli_execute', 'sql_execute', 'sql_to_xlsx', 'add_sql_task', 'list_server_id', 'list_all_command', 'list_sql_tasks', 'list_metrics', 'metric_toggle', 'create_table_from_xlsx', ''] | None = None
        action_config: dict[str, Any] | None = None
    return TelegramSupportCommand


def _TelegramCliExecute() -> type[Declared]:
    class TelegramCliExecute(Declared):
        'The action_config of a cli_execute Telegram command: which dbabrain command it runs, and what it replies.'

        object_name = 'telegram_cli_execute'
        command_argv: list[Any] | None = None
        working_dir: Annotated[StrictStr, NOT_BLANK] | None = None
        start_text: StrictStr | None = None
        success_text: StrictStr | None = None
        failure_text: StrictStr | None = None
        timeout_text: StrictStr | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
        parameters: list[Any] | None = None
        background: StrictBool | None = None
        detached: StrictBool | None = None
        startup_grace_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        success_output_contains: StrictStr | None = None
        requires_secret_key: StrictBool | None = None
        defaults: dict[str, Any] | None = None
        conditional_args: list[Any] | None = None
        env_from_parameters: dict[str, Any] | None = None
        emergency_operation: StrictStr | None = None
        completion_probe: dict[str, Any] | None = None
    return TelegramCliExecute


def _MetricDefinition() -> type[Declared]:
    class MetricDefinition(Declared):
        'One metric: what it collects, how, when, and how loudly its failures are reported.'

        object_name = 'metric_definition'
        metric_code: Annotated[StrictStr, NOT_BLANK]
        metric_id: Annotated[StrictInt, Field(ge=1)] | None = None
        db_type: Literal['sqlserver', 'oracle', 'postgresql', 'postgres', 'mysql', 'multi', 'all', '*', ''] | None = None
        category: Annotated[StrictStr, NOT_BLANK]
        default_importance: Annotated[StrictInt, Field(ge=1, le=5)]
        active: StrictBool
        collector_type: Literal['sql', 'cmd', 'docker', 'k8s', 'store']
        time_window: TimeWindow | None = None
        connection_error_severity: Literal['OK', 'LOGGING', 'WARNING', 'WARN', 'CRITICAL', 'ERROR', 'NO_DATA', ''] | None = None
        execution_error_severity: Literal['OK', 'LOGGING', 'WARNING', 'WARN', 'CRITICAL', 'ERROR', 'NO_DATA', ''] | None = None
        max_rows: Annotated[StrictInt, Field(ge=0)] | None = None
        empty_result_is_ok: StrictBool | None = None
        variants: list[Any] | None = None
        file: StrictStr | None = None
        sql_settings: dict[str, Any] | None = None
        target_env: list[Any] | None = None
        collector_env: dict[str, Any] | None = None
        host_fallback: StrictBool | None = None
        store_reads: MetricStoreReads | None = None
        grader: MetricGrader | None = None
        gates_the_batch: StrictBool | None = None
        report_policy: dict[str, Any] | None = None
        retired_reason: StrictStr | None = None
        note: StrictStr | None = None
    return MetricDefinition


def _MetricVariant() -> type[Declared]:
    class MetricVariant(Declared):
        'One implementation of a metric: for which engine, version range and platform, and in which file.'

        object_name = 'metric_variant'
        name: Annotated[StrictStr, NOT_BLANK]
        db_type: Literal['sqlserver', 'oracle', 'postgresql', 'postgres', 'mysql', ''] | None = None
        min_major_version: Annotated[StrictInt, Field(ge=0)] | None = None
        max_major_version: Annotated[StrictInt, Field(ge=0)] | None = None
        platform: Literal['windows', 'linux', ''] | None = None
        method: Literal['wmi', ''] | None = None
        file: StrictStr | None = None
        supported: StrictBool | None = None
        unsupported_reason: StrictStr | None = None
        per_database: StrictBool | None = None
        sql_settings: dict[str, Any] | None = None
        repeat_interval: Annotated[StrictInt, Field(ge=1)] | None = None
    return MetricVariant


def _DatabaseCredentialGroup() -> type[Declared]:
    class DatabaseCredentialGroup(Declared):
        'Which logins one database instance has: the server it belongs to and its list of credentials.'

        object_name = 'database_credential_group'
        server_id: Annotated[StrictStr, NOT_BLANK]
        db_type: Literal['sqlserver', 'oracle', 'postgresql', 'postgres', 'mysql']
        service_name: StrictStr | None = None
        instance_name: StrictStr | None = None
        sid: StrictStr | None = None
        credentials: list[dict[str, Any]]
    return DatabaseCredentialGroup


def _DatabaseCredential() -> type[Declared]:
    class DatabaseCredential(Declared):
        'One database login: its name, the user, and the REF of its password in the encrypted store.'

        object_name = 'database_credential'
        credential_name: Annotated[StrictStr, NOT_BLANK]
        username: Annotated[StrictStr, NOT_BLANK]
        password_ref: Annotated[StrictStr, NOT_BLANK]
        role: StrictStr | None = None
        note: StrictStr | None = None
    return DatabaseCredential


def _RemoteCredentialGroup() -> type[Declared]:
    class RemoteCredentialGroup(Declared):
        'Which OS logins one machine has: the server, the address to reach it, and its credentials.'

        object_name = 'remote_credential_group'
        server_id: Annotated[StrictStr, NOT_BLANK]
        host: Annotated[StrictStr, NOT_BLANK]
        server_description: StrictStr | None = None
        credentials: list[dict[str, Any]]
    return RemoteCredentialGroup


def _RemoteCredential() -> type[Declared]:
    class RemoteCredential(Declared):
        'One OS login (SSH or WinRM): its name, the user, and the REF of its password.'

        object_name = 'remote_credential'
        credential_name: Annotated[StrictStr, NOT_BLANK]
        username: Annotated[StrictStr, NOT_BLANK]
        password_ref: StrictStr | None = None
        role: StrictStr | None = None
        account_owner: StrictStr | None = None
        note: StrictStr | None = None
    return RemoteCredential


def _TelegramGroup() -> type[Declared]:
    class TelegramGroup(Declared):
        'One Telegram chat: which alert level is routed to it and how much it may command the node.'

        object_name = 'telegram_group'
        group_id: Annotated[StrictStr, NOT_BLANK]
        title: StrictStr | None = None
        group_type: Annotated[StrictStr, NOT_BLANK] | None = None
        notify_level: StrictStr | None = None
        source_notify_level: StrictStr | None = None
        allow_command: Annotated[StrictInt, Field(ge=0, le=100)] = None
        active: StrictBool = None
        note: StrictStr | None = None
    return TelegramGroup


def _TelegramUser() -> type[Declared]:
    class TelegramUser(Declared):
        'One person on Telegram and the command level they have in a private chat.'

        object_name = 'telegram_user'
        user_id: StrictStr
        is_bot: StrictBool = None
        user_type: Annotated[StrictInt, Field(ge=0, le=100)] = None
        first_name: StrictStr | None = None
        last_name: StrictStr | None = None
        username: StrictStr | None = None
        language_code: StrictStr | None = None
        active: StrictBool = None
        note: StrictStr | None = None
    return TelegramUser


def _ReportEntry() -> type[Declared]:
    class ReportEntry(Declared):
        'One scheduled report: which one, how old a metric may be to count, and when it is produced - the inventory included.'

        object_name = 'report_entry'
        report_code: Annotated[StrictStr, NOT_BLANK]
        display_name: Annotated[StrictStr, NOT_BLANK] | None = None
        metric_max_age_seconds: Annotated[StrictInt, Field(ge=1)]
        active: StrictBool = None
        time_window: TimeWindow | None = None
        note: StrictStr | None = None
    return ReportEntry


def _WebhostApp() -> type[Declared]:
    class WebhostApp(Declared):
        "One block on the web console: an app's page, its documentation, and the app commands it shows."

        object_name = 'webhost_app'
        app_code: Annotated[StrictStr, NOT_BLANK]
        sort_order: Annotated[StrictInt, Field(ge=0)] = None
        display_name: Annotated[StrictStr, NOT_BLANK] | None = None
        doc: StrictStr | None = None
        summary: StrictStr | None = None
        app_command_ids: list[StrictStr] = None
    return WebhostApp


def _RestoreSpaceCheck() -> type[Declared]:
    class RestoreSpaceCheck(Declared):
        "Whether a restore's staged copy must fit the target's free space before anything is copied (restore_config.json -> backup_restore.restores[].space_check)."

        object_name = 'restore_space_check'
        enabled: StrictBool
        factor: Annotated[StrictFloat, Field(ge=1)] = None
        on_unknown: Literal['refuse', 'proceed'] = None
        measure_restore: StrictBool = None
    return RestoreSpaceCheck


def _DockerDbConnection() -> type[Declared]:
    class DockerDbConnection(Declared):
        'One database container the SRE provisioner created, and how to reach it.'

        object_name = 'docker_db_connection'
        f_id: Annotated[StrictStr, NOT_BLANK] = Field(alias='id')
        db_type: Literal['mssql', 'mysql', 'oracle', 'oracle-xe', 'postgres']
        host: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=1, le=65535)]
        database_name: StrictStr | None = None
        username: Annotated[StrictStr, NOT_BLANK]
        password_ref: Annotated[StrictStr, NOT_BLANK]
        docker: dict[str, Any] | None = None
        created_by: StrictStr | None = None
        worker_host: StrictStr | None = None
    return DockerDbConnection


def _StoreConfig() -> type[Declared]:
    class StoreConfig(Declared):
        'Which database dbabrain keeps its own runtime data in.'

        object_name = 'store_config'
        backend: Literal['sqlite', 'postgresql']
        sqlite: StoreSqlite | None = None
        postgresql: StorePostgresql | None = None
        certificate_vault: StoreCertificateVault | None = None
        job_runs_archive_after_seconds: Annotated[StrictInt, Field(ge=1)] = None
        schema_version: Any = Field(default=None)
        notes: Any = Field(default=None)
    return StoreConfig


def _StoreSqlite() -> type[Declared]:
    class StoreSqlite(Declared):
        'The SQLite runtime store: one file.'

        object_name = 'store_sqlite'
        path: StrictStr | None = None
        connection_string: StrictStr | None = None
        note: StrictStr | None = None
    return StoreSqlite


def _StorePostgresql() -> type[Declared]:
    class StorePostgresql(Declared):
        'The PostgreSQL runtime store: where it is and how dbabrain logs in.'

        object_name = 'store_postgresql'
        host: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=1, le=65535)] = None
        database_name: StrictStr | None = None
        f_schema: StrictStr | None = Field(default=None, alias='schema')
        username: StrictStr | None = None
        password_ref: StrictStr | None = None
        credential_name: StrictStr | None = None
        sslmode: Literal['disable', 'allow', 'prefer', 'require', 'verify-ca', 'verify-full'] | None = None
        connect_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = None
        application_name: StrictStr | None = None
        connection_string: StrictStr | None = None
        note: StrictStr | None = None
    return StorePostgresql


def _StoreCertificateVault() -> type[Declared]:
    class StoreCertificateVault(Declared):
        "The certificate vault's files: each proven row sealed with age for dbabrain and an offline recovery key (0.37.0)."

        object_name = 'store_certificate_vault'
        file_folder: Annotated[StrictStr, NOT_BLANK]
        identity_ref: Annotated[StrictStr, NOT_BLANK]
        recovery_recipients: list[StrictStr]
    return StoreCertificateVault


def _TelegramSettings() -> type[Declared]:
    class TelegramSettings(Declared):
        'How dbabrain talks to Telegram: whether it does, which bot, which API, where chats are.'

        object_name = 'telegram_settings'
        enabled: StrictBool = None
        bot_token_env: StrictStr | None = None
        bot_config_file: StrictStr | None = None
        secret_text_file: StrictStr | None = None
        bot_token_secret_file: StrictStr | None = None
        bot_token: StrictStr | None = None
        api_url: StrictStr | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] = None
        send_per_chat: Annotated[StrictInt, Field(ge=1)] = None
        send_threads: Annotated[StrictInt, Field(ge=1)] = None
        update_offset: Annotated[StrictInt, Field(ge=0)] | None = None
        groups_file: StrictStr | None = None
        level_chat_map: dict[str, Any] | None = None
        telegram_bot_token_ref: StrictStr | None = None
        telegram_bot_id: StrictStr | None = None
        telegram_bot_username: StrictStr | None = None
        notes: Any = Field(default=None)
        schema_version: Any = Field(default=None)
    return TelegramSettings


def _TelegramBot() -> type[Declared]:
    class TelegramBot(Declared):
        'Which bot dbabrain speaks as: its token by ref, its id and its name.'

        object_name = 'telegram_bot'
        telegram_bot_token_ref: StrictStr
        telegram_bot_id: StrictStr | None = None
        telegram_bot_username: StrictStr | None = None
        notes: Any = Field(default=None)
        schema_version: Any = Field(default=None)
    return TelegramBot


def _BackupPolicy() -> type[Declared]:
    class BackupPolicy(Declared):
        'How old each type of backup may be before it is a finding, by default and per server.'

        object_name = 'backup_policy'
        description: StrictStr | None = None
        defaults: dict[str, Any]
        overrides: list[dict[str, Any]] | None = None
        exclude_databases: list[StrictStr] | None = None
    return BackupPolicy


def _BackupPolicyOverride() -> type[Declared]:
    class BackupPolicyOverride(Declared):
        'One exception to the backup policy: a server, optionally one database, and its own rules.'

        object_name = 'backup_policy_override'
        server_id: StrictStr | None = None
        database_name: StrictStr | None = None
        types: dict[str, BackupTypeRule]
        data_backup: dict[str, Any] | None = None
        note: StrictStr | None = None
    return BackupPolicyOverride


def _BackupTypeRule() -> type[Declared]:
    class BackupTypeRule(Declared):
        'The rule for one backup type (FULL, DIFF or LOG): required or not, and how old is too old.'

        object_name = 'backup_type_rule'
        required: StrictBool = None
        required_for_recovery_models: list[Literal['FULL', 'BULK_LOGGED', 'SIMPLE']] | None = None
        warn_hours: Annotated[StrictFloat, Field(ge=0)] = None
        critical_hours: Annotated[StrictFloat, Field(ge=0)] = None
        note: StrictStr | None = None
    return BackupTypeRule


def _CapacityDefaults() -> type[Declared]:
    class CapacityDefaults(Declared):
        'How close to full a volume may be forecast before it is a finding.'

        object_name = 'capacity_defaults'
        critical_days_to_full: Annotated[StrictInt, Field(ge=0)] = None
        warning_days_to_full: Annotated[StrictInt, Field(ge=0)] = None
        reserve_gb: Annotated[StrictFloat, Field(ge=0)] = None
    return CapacityDefaults


def _CapacityOverride() -> type[Declared]:
    class CapacityOverride(Declared):
        'The same thresholds for one volume on one server.'

        object_name = 'capacity_override'
        server_id: Annotated[StrictStr, NOT_BLANK]
        item: Annotated[StrictStr, NOT_BLANK]
        critical_days_to_full: Annotated[StrictInt, Field(ge=0)] = None
        warning_days_to_full: Annotated[StrictInt, Field(ge=0)] = None
        reserve_gb: Annotated[StrictFloat, Field(ge=0)] = None
    return CapacityOverride


def _RestoreDrillDefaults() -> type[Declared]:
    class RestoreDrillDefaults(Declared):
        'How old a successful restore drill may be and still count as proof.'

        object_name = 'restore_drill_defaults'
        max_age_hours: Annotated[StrictFloat, Field(ge=1)]
    return RestoreDrillDefaults


def _RestoreDrillOverride() -> type[Declared]:
    class RestoreDrillOverride(Declared):
        'The same limit for one database.'

        object_name = 'restore_drill_override'
        database_name: Annotated[StrictStr, NOT_BLANK]
        max_age_hours: Annotated[StrictFloat, Field(ge=1)] = None
        required: StrictBool = None
    return RestoreDrillOverride


def _MaintenanceSettings() -> type[Declared]:
    class MaintenanceSettings(Declared):
        'How long host maintenance waits for each step, and the preconditions it checks. A per-server block under maintenance_policy.servers takes the same keys.'

        object_name = 'maintenance_settings'
        down_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = None
        up_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = None
        services_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = None
        poll_seconds: Annotated[StrictInt, Field(ge=1)] = None
        connect_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = None
        facts_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = None
        max_uptime_days_warn: Annotated[StrictInt, Field(ge=0)] = None
        min_free_gb_system: Annotated[StrictFloat, Field(ge=0)] = None
        min_free_gb_installer: Annotated[StrictFloat, Field(ge=0)] = None
        max_backup_age_hours: Annotated[StrictFloat, Field(ge=0)] = None
        patch_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = None
        sql_reconnect_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = None
    return MaintenanceSettings


def _EmergencyLevel() -> type[Declared]:
    class EmergencyLevel(Declared):
        'What a confirmation level demands before a break-glass action runs.'

        object_name = 'emergency_level'
        confirmations: Annotated[StrictInt, Field(ge=0, le=2)]
        challenge: Literal['target_id'] | None = None
        note: StrictStr | None = None
    return EmergencyLevel


def _EmergencyOperation() -> type[Declared]:
    class EmergencyOperation(Declared):
        'One break-glass action: its confirmation level and what it does to the machine.'

        object_name = 'emergency_operation'
        level: Annotated[StrictInt, Field(ge=0, le=100)]
        effects: list[StrictStr]
    return EmergencyOperation


def _ImportanceScale() -> type[Declared]:
    class ImportanceScale(Declared):
        'The importance scale metrics are ranked on.'

        object_name = 'importance_scale'
        f_min: Annotated[StrictInt, Field(ge=0)] = Field(alias='min')
        f_max: Annotated[StrictInt, Field(ge=1)] = Field(alias='max')
        labels: dict[str, Any] | None = None
    return ImportanceScale


def _ImportanceOverride() -> type[Declared]:
    class ImportanceOverride(Declared):
        'Different importances for the metrics of the instances one match selects.'

        object_name = 'importance_override'
        match: dict[str, Any]
        reason: StrictStr | None = None
        importance: dict[str, Any]
    return ImportanceOverride


def _NetworkRange() -> type[Declared]:
    class NetworkRange(Declared):
        'One address range and who owns it, so a container network is never put on it.'

        object_name = 'network_range'
        cidr: Annotated[StrictStr, NOT_BLANK]
        owner: Annotated[StrictStr, NOT_BLANK]
        note: StrictStr | None = None
    return NetworkRange


def _OpsStatusRequest() -> type[Declared]:
    class OpsStatusRequest(Declared):
        'The request APP-CONTROL passes to ops-status on its schedule.'

        object_name = 'ops_status_request'
        mode: Literal['auto', 'summary', 'failures', 'report'] | None = None
        telegram_chat: StrictStr | None = None
        summary_from_hour: Annotated[StrictInt, Field(ge=0, le=23)] = None
        summary_to_hour: Annotated[StrictInt, Field(ge=0, le=23)] = None
        summary_interval_seconds: Annotated[StrictInt, Field(ge=1)] = None
        lockdown_alert_interval_seconds: Annotated[StrictInt, Field(ge=60)] = None
        window_hours: Annotated[StrictInt, Field(ge=1)] = None
    return OpsStatusRequest


def _SlaPolicy() -> type[Declared]:
    class SlaPolicy(Declared):
        'One objective the collected metrics are held to.'

        object_name = 'sla_policy'
        policy_id: Annotated[StrictStr, NOT_BLANK]
        display_name: Annotated[StrictStr, NOT_BLANK] | None = None
        description: StrictStr | None = None
        category: StrictStr | None = None
        active: StrictBool = None
        db_types: list[StrictStr] | None = None
        target_ids: list[StrictStr] | None = None
        metric_codes: list[StrictStr] = None
        policy_model: Literal['time_slo', 'current_state', 'finding_inventory', 'backup_rpo', 'restore_drill'] | None = None
        database_scope: Literal['user', 'all'] | None = None
        objective_percent: Annotated[StrictFloat, Field(ge=0, le=100)] = None
        window_hours: Annotated[StrictInt, Field(ge=1)] = None
        at_risk_budget_percent: Annotated[StrictFloat, Field(ge=0, le=100)] = None
        good_statuses: list[StrictStr] | None = None
        aggregation: Literal['success_ratio', 'average', 'minimum', 'maximum', 'sum', 'count', 'latest', 'percentile', 'minutes'] | None = None
        aggregate: StrictBool = None
        percentile: Annotated[StrictFloat, Field(ge=0, le=100)] = None
        comparison_operator: Literal['>=', '>', '<=', '<', '==', '!='] | None = None
        target_value: Annotated[StrictFloat, Field(ge=0)] | None = None
        unit: StrictStr | None = None
        sli_code: StrictStr | None = None
        required: StrictBool = None
        minimum_sample_count: Annotated[StrictInt, Field(ge=1)] = None
        expected_collection_interval_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
        freshness_threshold_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
        missing_data_policy: Literal['unknown', 'bad', 'good', 'ignore'] | None = None
        maintenance_windows: list[dict[str, Any]] | None = None
        rto_target_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
        burn_rate_alerts: list[dict[str, Any]] = None
        calendar_month_report: StrictBool = None
        objective_from_tier: StrictBool | None = None
        unreachable_is_down: StrictBool | None = None
        sli_source: Literal['metric_results', 'sql_runs'] | None = None
        sql_codes: list[StrictStr] | None = None
        server_ids: list[StrictStr] | None = None
    return SlaPolicy


def _SlaNotification() -> type[Declared]:
    class SlaNotification(Declared):
        'How SLA findings are re-announced.'

        object_name = 'sla_notification'
        reminder_after_seconds: Annotated[StrictInt, Field(ge=0)] = None
        note: StrictStr | None = None
    return SlaNotification


def _SlaTier() -> type[Declared]:
    class SlaTier(Declared):
        'One service tier: the objectives a unit assigned to it is graded against.'

        object_name = 'sla_tier'
        display_name: Annotated[StrictStr, NOT_BLANK]
        availability_objective_percent: Annotated[StrictFloat, Field(ge=0, le=100)] | None
        rpo_objective_minutes: Annotated[StrictFloat, Field(ge=0)]
        rto_objective_seconds: Annotated[StrictFloat, Field(ge=0)]
        restore_drill_max_age_hours: Annotated[StrictFloat, Field(ge=0)]
        burn_rate_alerts: Literal['page', 'ticket', 'none']
        note: StrictStr
    return SlaTier


def _SlaTierAssignment() -> type[Declared]:
    class SlaTierAssignment(Declared):
        'Which tier one instance is in.'

        object_name = 'sla_tier_assignment'
        server_id: Annotated[StrictStr, NOT_BLANK]
        tier: Annotated[StrictStr, NOT_BLANK]
        note: StrictStr | None = None
    return SlaTierAssignment


def _SqlserverInstancePolicy() -> type[Declared]:
    class SqlserverInstancePolicy(Declared):
        'What an instance-metadata export or replay carries, and how each part is handled.'

        object_name = 'sqlserver_instance_policy'
        artifacts: Annotated[dict[str, Any], map_of('sqlserver_artifact_rule', ('note',))]
        sp_configure: dict[str, Any]
        f_model_options: dict[str, Any] | None = Field(default=None, alias='model_options')
        logins: dict[str, Any]
        agent_jobs: dict[str, Any] | None = None
        secrets: dict[str, Any] | None = None
        schema_version: Any = Field(default=None)
        notes: Any = Field(default=None)
    return SqlserverInstancePolicy


def _SqlserverArtifactRule() -> type[Declared]:
    class SqlserverArtifactRule(Declared):
        'One artifact of an instance export: when it is applied and on which versions.'

        object_name = 'sqlserver_artifact_rule'
        order: Annotated[StrictInt, Field(ge=1)]
        phase: Literal['pre-database', 'post-database']
        min_major_version: Annotated[StrictInt, Field(ge=8)] = None
        user_defined_min_major_version: Annotated[StrictInt, Field(ge=8)] = None
        requires_agent: StrictBool = None
    return SqlserverArtifactRule


def _SreConfig() -> type[Declared]:
    class SreConfig(Declared):
        "The lab provisioner's settings file: logging and its sre block."

        object_name = 'sre_config'
        app_name: StrictStr | None = None
        console_level: StrictStr | None = None
        file_level: StrictStr | None = None
        sre: SreSettings
        notes: Any = Field(default=None)
    return SreConfig


def _SreSettings() -> type[Declared]:
    class SreSettings(Declared):
        'Where lab machines are built, with what, and the defaults each engine is installed with.'

        object_name = 'sre_settings'
        vmware: dict[str, Any] | None = None
        automation: dict[str, Any] | None = None
        credentials: dict[str, Any] | None = None
        inventory: dict[str, Any] | None = None
        oracle: dict[str, Any] | None = None
        database_defaults: dict[str, Any] | None = None
        docker_db: dict[str, Any] | None = None
    return SreSettings


def _CliResponse() -> type[Declared]:
    class CliResponse(Declared):
        'The envelope every common.cli command answers in.'

        object_name = 'cli_response'
        success: StrictBool | None
        operation: StrictStr | None
        message: StrictStr | None
        error: StrictStr | None
        error_kind: Literal['request', 'not_configured', 'refused', 'unreachable', 'failed', 'config', 'internal', ''] | None
        data: dict[str, Any] | None
        metrics: dict[str, Any] | None
    return CliResponse


def _GateReportAnswer() -> type[Declared]:
    class GateReportAnswer(Declared):
        "A gated operation's report: every gate, what blocked it, and the facts it decided from."

        object_name = 'output_gate_report'
        ok: StrictBool | None = None
        operation: StrictStr | None = None
        target: StrictStr | None = None
        run_id: StrictStr | None = None
        started_at: StrictStr | None = None
        status: StrictStr | None = None
        counts: dict[str, Any] | None = None
        overrides: list[Any] | None = None
        blockers: list[Any] | None = None
        gates: list[Any] | None = None
        facts: dict[str, Any] | None = None
        evidence_file: StrictStr | None = None
        local_elapsed_minutes: Annotated[StrictFloat, Field(ge=0)] | None = None
    return GateReportAnswer


def _AskAnswer() -> type[Declared]:
    class AskAnswer(Declared):
        'What the terminal answered, or that there was nobody to ask.'

        object_name = 'output_ask'
        interactive: StrictBool | None = None
        answer: StrictStr | None = None
        source: StrictStr | None = None
    return AskAnswer


def _GateAnswer() -> type[Declared]:
    class GateAnswer(Declared):
        'One gate of a gated operation.'

        object_name = 'output_gate'
        name: StrictStr | None = None
        status: StrictStr | None = None
        detail: StrictStr | None = None
        blocking: StrictBool | None = None
        override: StrictStr | None = None
        data: dict[str, Any] | None = None
    return GateAnswer


def _FileCopyAnswer() -> type[Declared]:
    class FileCopyAnswer(Declared):
        'One file fetched from or sent to a host.'

        object_name = 'output_file_copy'
        ok: StrictBool | None = None
        direction: StrictStr | None = None
        status: StrictStr | None = None
        server_id: StrictStr | None = None
        host: StrictStr | None = None
        remote_path: StrictStr | None = None
        local_path: StrictStr | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
        replace_mode: Literal['posix-rename', 'remove+rename', ''] | None = None
    return FileCopyAnswer


def _FilePackAnswer() -> type[Declared]:
    class FilePackAnswer(Declared):
        'An archive packed on a host (or here) from named files.'

        object_name = 'output_file_pack'
        ok: StrictBool | None = None
        packed_on: StrictStr | None = None
        server_id: StrictStr | None = None
        archive_path: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        sha256: StrictStr | None = None
        file_count: Annotated[StrictInt, Field(ge=0)] | None = None
        files: list[Any] | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
    return FilePackAnswer


def _FileRelayAnswer() -> type[Declared]:
    class FileRelayAnswer(Declared):
        'One file moved from one host to another through this node.'

        object_name = 'output_file_relay'
        ok: StrictBool | None = None
        direction: StrictStr | None = None
        status: StrictStr | None = None
        source: dict[str, Any] | None = None
        destination: dict[str, Any] | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        sha256: StrictStr | None = None
        verified: StrictBool | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
        replace_mode: Literal['posix-rename', 'remove+rename', ''] | None = None
    return FileRelayAnswer


def _BackupPackAnswer() -> type[Declared]:
    class BackupPackAnswer(Declared):
        'A backup folder packed into one archive on its host.'

        object_name = 'output_backup_pack'
        archive_path: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        sha256: StrictStr | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        file_count: Annotated[StrictInt, Field(ge=0)] | None = None
        folder: StrictStr | None = None
    return BackupPackAnswer


def _FilePullPushAnswer() -> type[Declared]:
    class FilePullPushAnswer(Declared):
        'One file pulled from or pushed to a host, with its checksum.'

        object_name = 'output_file_pull_push'
        remote_path: StrictStr | None = None
        local_path: StrictStr | None = None
        sha256: StrictStr | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        verified: StrictBool | None = None
    return FilePullPushAnswer


def _BuildDigestAnswer() -> type[Declared]:
    class BuildDigestAnswer(Declared):
        "A build of dbabrain, measured: the dbabrain-build/1 digest of its package's files."

        object_name = 'output_build_digest'
        digest: Annotated[StrictStr, NOT_BLANK] | None = None
        version: Annotated[StrictStr, NOT_BLANK] | None = None
        file_count: Annotated[StrictInt, Field(ge=0)] | None = None
        package_dir: Annotated[StrictStr, NOT_BLANK] | None = None
        files: list[Any] | None = None
    return BuildDigestAnswer


def _FileChecksumAnswer() -> type[Declared]:
    class FileChecksumAnswer(Declared):
        'One sha256 per file, taken where the file is; the files that were not there, and the ones opened whose bytes could not be read.'

        object_name = 'output_file_checksum'
        algorithm: StrictStr | None = None
        host: StrictStr | None = None
        files: list[HashedFileAnswer] = None
        missing: list[StrictStr] | None = None
        unreadable: list[HashedFileAnswer] = None
        file_count: Annotated[StrictInt, Field(ge=0)] | None = None
        bytes_total: Annotated[StrictInt, Field(ge=0)] | None = None
        folder: StrictStr | None = None
        host_folder: StrictStr | None = None
        folder_found: StrictBool | None = None
        listed: Annotated[StrictInt, Field(ge=0)] | None = None
        truncated: StrictBool | None = None
    return FileChecksumAnswer


def _CopyFilesAnswer() -> type[Declared]:
    class CopyFilesAnswer(Declared):
        'One line per file copied or not, with the bytes that arrived.'

        object_name = 'output_copy_files'
        source_kind: StrictStr | None = None
        files: list[CopiedFileAnswer] = None
        copied: Annotated[StrictInt, Field(ge=0)] | None = None
        failed: Annotated[StrictInt, Field(ge=0)] | None = None
        bytes_copied: Annotated[StrictInt, Field(ge=0)] | None = None
        transfer: Annotated[StrictStr, NOT_BLANK] | None = None
        encrypted: StrictBool | None = None
    return CopyFilesAnswer


def _BackupStopAnswer() -> type[Declared]:
    class BackupStopAnswer(Declared):
        'What one backup stop ended on the host, and what is left.'

        object_name = 'output_backup_stop'
        run_tag: StrictStr | None = None
        db_type: StrictStr | None = None
        host: StrictStr | None = None
        platform: StrictStr | None = None
        pid: Annotated[StrictInt, Field(ge=0)] | None = None
        pid_file: StrictStr | None = None
        process_alive: StrictBool | None = None
        killed: list[StrictInt] | None = None
        sessions_killed: list[BackupStopSessionAnswer] = None
        sessions_left: list[BackupStopSessionAnswer] = None
        stopped: StrictBool | None = None
        exit_code: Annotated[StrictInt, Field(ge=0)] | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
        error: StrictStr | None = None
        problems: list[StrictStr] = None
    return BackupStopAnswer


def _BackupFileListAnswer() -> type[Declared]:
    class BackupFileListAnswer(Declared):
        'The backup files a directory holds, one row each.'

        object_name = 'output_backup_file_list'
        files: list[BackupFileListingAnswer] = None
        counts: dict[str, Any] | None = None
        newest_finished_at: StrictStr | None = None
        unreadable: list[Any] | None = None
    return BackupFileListAnswer


def _BackupFileAnswer() -> type[Declared]:
    class BackupFileAnswer(Declared):
        "One file a backup run wrote, read from its script's FILE line (lib.integrity.parse_file_lines)."

        object_name = 'output_backup_file'
        path: Annotated[StrictStr, NOT_BLANK]
        file_name: StrictStr
        file_folder: StrictStr
        database_name: StrictStr
        host_path: StrictStr
        container_name: StrictStr
        file_type: Literal['FULL', 'DIFF', 'LOG', 'FULL_BASE', 'INCR_BASE', 'MANIFEST', 'WAL', 'RMAN_L0', 'RMAN_L1', 'ARCHIVELOG', 'CONTROLFILE', 'SPFILE', 'EXP_DUMP', 'EXPDP_DUMP', 'CERT', '']
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None
        sha256: StrictStr | None
        engine_verify: Literal['passed', 'failed', 'not_run']
        engine_verify_text: StrictStr
        encrypted: StrictBool | None
        backup_started_at: StrictStr | None
        chain_first: StrictStr = None
        chain_last: StrictStr = None
        chain_checkpoint: StrictStr = None
        chain_base: StrictStr = None
        chain_diff_base: StrictStr = None
        chain_timeline: StrictStr = None
        chain_sequence_first: StrictStr = None
        chain_sequence_last: StrictStr = None
    return BackupFileAnswer


def _BackupPruneAnswer() -> type[Declared]:
    class BackupPruneAnswer(Declared):
        'Which backup files a retention rule keeps and which it would delete.'

        object_name = 'output_backup_prune'
        mode: StrictStr | None = None
        retention_days: Annotated[StrictInt, Field(ge=0)] | None = None
        retention_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        window: StrictStr | None = None
        cutoff: StrictStr | None = None
        keep: list[JudgedBackupFileAnswer] | None = None
        obsolete: list[JudgedBackupFileAnswer] | None = None
        obsolete_paths: list[StrictStr] | None = None
        counts: dict[str, Any] | None = None
        total: Annotated[StrictInt, Field(ge=0)] | None = None
        reclaimable_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        sizes_known: StrictBool | None = None
        windows: dict[str, Any] | None = None
        level_cutoffs: dict[str, Any] | None = None
        deleted: VerifiedCleanupAnswer | None = None
        refused: StrictStr | None = None
    return BackupPruneAnswer


def _FileDeleteAnswer() -> type[Declared]:
    class FileDeleteAnswer(Declared):
        'The one stray file a forced delete removed, with the bytes and sha256 the host measured.'

        object_name = 'output_file_delete'
        file: dict[str, Any] | None = None
        deleted: StrictBool | None = None
        dry_run: StrictBool | None = None
        forced: StrictBool | None = None
    return FileDeleteAnswer


def _FolderDeleteEmptyAnswer() -> type[Declared]:
    class FolderDeleteEmptyAnswer(Declared):
        'The one folder: how many entries it held, and whether it is gone.'

        object_name = 'output_folder_delete_empty'
        folder: dict[str, Any] | None = None
        deleted: StrictBool | None = None
        dry_run: StrictBool | None = None
    return FolderDeleteEmptyAnswer


def _FoldersDeleteEmptyAnswer() -> type[Declared]:
    class FoldersDeleteEmptyAnswer(Declared):
        "Each folder's row (as delete-empty-folder answers it) and the count of each outcome."

        object_name = 'output_folders_delete_empty'
        folders: list[Any] | None = None
        deleted: Annotated[StrictInt, Field(ge=0)] | None = None
        not_found: Annotated[StrictInt, Field(ge=0)] | None = None
        skipped: Annotated[StrictInt, Field(ge=0)] | None = None
        not_attempted: Annotated[StrictInt, Field(ge=0)] | None = None
        complete: StrictBool | None = None
        stopped_at: dict[str, Any] | None = None
        dry_run: StrictBool | None = None
    return FoldersDeleteEmptyAnswer


def _ReadFileAnswer() -> type[Declared]:
    class ReadFileAnswer(Declared):
        "The file's bytes as the host stated them, proven on arrival."

        object_name = 'output_read_file'
        path: Annotated[StrictStr, NOT_BLANK] | None = None
        file_name: Annotated[StrictStr, NOT_BLANK] | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        sha256: Annotated[StrictStr, NOT_BLANK] | None = None
        base64: Annotated[StrictStr, NOT_BLANK] | None = None
    return ReadFileAnswer


def _ListFilesRequest() -> type[Declared]:
    class ListFilesRequest(Declared):
        'Every entry under a folder - kind, bytes, time - without hashing (0.37.0).'

        object_name = 'input_list_files'
        host: dict[str, Any] | None = None
        folder: Annotated[StrictStr, NOT_BLANK]
        max_files: Annotated[StrictInt, Field(ge=1, le=2000000)] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10, le=86400)]
        with_folders: StrictBool | None = None
    return ListFilesRequest


def _ListFilesAnswer() -> type[Declared]:
    class ListFilesAnswer(Declared):
        "The folder's entries, each with its kind, bytes and time."

        object_name = 'output_list_files'
        folder: Annotated[StrictStr, NOT_BLANK] | None = None
        folder_found: StrictBool | None = None
        files: list[ListedFileAnswer] = None
        listed: Annotated[StrictInt, Field(ge=0)] | None = None
        truncated: StrictBool | None = None
        folders: list[Any] | None = None
    return ListFilesAnswer


def _FileEncryptAnswer() -> type[Declared]:
    class FileEncryptAnswer(Declared):
        'The plain file and the .age file, each measured.'

        object_name = 'output_file_encrypt'
        path: Annotated[StrictStr, NOT_BLANK] | None = None
        encrypted_path: Annotated[StrictStr, NOT_BLANK] | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        sha256: Annotated[StrictStr, NOT_BLANK] | None = None
        encrypted_size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        encrypted_sha256: Annotated[StrictStr, NOT_BLANK] | None = None
        key_id: Annotated[StrictInt, Field(ge=1)] | None = None
        age_version: Annotated[StrictStr, NOT_BLANK] | None = None
    return FileEncryptAnswer


def _FileVerifyEncryptedAnswer() -> type[Declared]:
    class FileVerifyEncryptedAnswer(Declared):
        'The .age file proven against both sets of facts.'

        object_name = 'output_file_verify_encrypted'
        path: Annotated[StrictStr, NOT_BLANK] | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        sha256: Annotated[StrictStr, NOT_BLANK] | None = None
        plain_size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        plain_sha256: Annotated[StrictStr, NOT_BLANK] | None = None
        proven: StrictBool | None = None
    return FileVerifyEncryptedAnswer


def _FileFetchDecryptedAnswer() -> type[Declared]:
    class FileFetchDecryptedAnswer(Declared):
        'The file restored, each set of facts proven.'

        object_name = 'output_file_fetch_decrypted'
        path: Annotated[StrictStr, NOT_BLANK] | None = None
        target_path: Annotated[StrictStr, NOT_BLANK] | None = None
        file_name: Annotated[StrictStr, NOT_BLANK] | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        sha256: Annotated[StrictStr, NOT_BLANK] | None = None
        plain_size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        plain_sha256: Annotated[StrictStr, NOT_BLANK] | None = None
        transfer: Annotated[StrictStr, NOT_BLANK] | None = None
        restored: StrictBool | None = None
    return FileFetchDecryptedAnswer


def _FileDecryptOnHostAnswer() -> type[Declared]:
    class FileDecryptOnHostAnswer(Declared):
        "The .age file and the decrypted file's facts, held to the request."

        object_name = 'output_file_decrypt_on_host'
        path: Annotated[StrictStr, NOT_BLANK] | None = None
        target_path: Annotated[StrictStr, NOT_BLANK] | None = None
        file_name: Annotated[StrictStr, NOT_BLANK] | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        sha256: Annotated[StrictStr, NOT_BLANK] | None = None
        plain_size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        plain_sha256: Annotated[StrictStr, NOT_BLANK] | None = None
        restored: StrictBool | None = None
        already_there: StrictBool | None = None
    return FileDecryptOnHostAnswer


def _FileDeleteVerifiedAnswer() -> type[Declared]:
    class FileDeleteVerifiedAnswer(Declared):
        'The one file: what was stated, what the host found, and whether it is gone.'

        object_name = 'output_file_delete_verified'
        file: dict[str, Any] | None = None
        deleted: StrictBool | None = None
        dry_run: StrictBool | None = None
    return FileDeleteVerifiedAnswer


def _FilesDeleteVerifiedAnswer() -> type[Declared]:
    class FilesDeleteVerifiedAnswer(Declared):
        "Each file's row (as delete-verified-file answers it) and the count of each outcome."

        object_name = 'output_files_delete_verified'
        files: list[Any] | None = None
        deleted: Annotated[StrictInt, Field(ge=0)] | None = None
        not_found: Annotated[StrictInt, Field(ge=0)] | None = None
        skipped: Annotated[StrictInt, Field(ge=0)] | None = None
        not_attempted: Annotated[StrictInt, Field(ge=0)] | None = None
        complete: StrictBool | None = None
        stopped_at: dict[str, Any] | None = None
        dry_run: StrictBool | None = None
    return FilesDeleteVerifiedAnswer


def _DatabaseListAnswer() -> type[Declared]:
    class DatabaseListAnswer(Declared):
        'The databases on one instance.'

        object_name = 'output_database_list'
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        ip: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=0)] | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        databases: list[Any] | None = None
        count: Annotated[StrictInt, Field(ge=0)] | None = None
        system_hidden: Annotated[StrictInt, Field(ge=0)] | None = None
        container_type: StrictStr | None = None
        note: StrictStr | None = None
    return DatabaseListAnswer


def _SchemaListAnswer() -> type[Declared]:
    class SchemaListAnswer(Declared):
        'The schemas in one database.'

        object_name = 'output_schema_list'
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        database_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        schemas: list[Any] | None = None
        count: Annotated[StrictInt, Field(ge=0)] | None = None
        system_hidden: Annotated[StrictInt, Field(ge=0)] | None = None
        note: StrictStr | None = None
    return SchemaListAnswer


def _DbInspectRequest() -> type[Declared]:
    class DbInspectRequest(Declared):
        "One database object or the server's activity read: a table, a definition, what runs now, a plan."

        object_name = 'input_db_inspect'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        credential_name: StrictStr | None = None
        sql_access: dict[str, Any] | None = None
        database_name: StrictStr | None = None
        f_object: StrictStr | None = Field(default=None, alias='object')
        view: Literal['requests', 'blocking', 'waits', 'top_queries', 'deadlocks', 'errorlog', ''] | None = None
        sql_text: StrictStr | None = None
        max_rows: Annotated[StrictInt, Field(ge=1, le=1000)] | None = None
        log_number: Annotated[StrictInt, Field(ge=0, le=99)] | None = None
        search: StrictStr | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        connection: dict[str, Any] | None = None
    return DbInspectRequest


def _TableInfoAnswer() -> type[Declared]:
    class TableInfoAnswer(Declared):
        "One table's columns, indexes, rows and size."

        object_name = 'output_table_info'
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        database_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        f_object: StrictStr | None = Field(default=None, alias='object')
        columns: list[Any] | None = None
        indexes: list[Any] | None = None
        column_count: Annotated[StrictInt, Field(ge=0)] | None = None
        index_count: Annotated[StrictInt, Field(ge=0)] | None = None
        row_count: Annotated[StrictInt, Field(ge=0)] | None = None
        reserved_mb: Annotated[StrictFloat, Field(ge=0)] | None = None
    return TableInfoAnswer


def _ObjectSourceAnswer() -> type[Declared]:
    class ObjectSourceAnswer(Declared):
        'The text of one procedure, function, view or trigger.'

        object_name = 'output_object_source'
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        database_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        f_object: StrictStr | None = Field(default=None, alias='object')
        objects: list[Any] | None = None
        count: Annotated[StrictInt, Field(ge=0)] | None = None
    return ObjectSourceAnswer


def _DbActivityAnswer() -> type[Declared]:
    class DbActivityAnswer(Declared):
        'What the server is doing now, one view of it.'

        object_name = 'output_db_activity'
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        database_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        view: StrictStr | None = None
        rows: list[Any] | None = None
        count: Annotated[StrictInt, Field(ge=0)] | None = None
    return DbActivityAnswer


def _QueryPlanAnswer() -> type[Declared]:
    class QueryPlanAnswer(Declared):
        'The estimated plan of one statement, compiled and never run.'

        object_name = 'output_query_plan'
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        database_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        plan: StrictStr | None = None
        plan_truncated: StrictBool | None = None
        estimated_cost: Annotated[StrictFloat, Field(ge=0)] | None = None
        estimated_rows: Annotated[StrictFloat, Field(ge=0)] | None = None
        top_operators: list[Any] | None = None
        missing_indexes: list[Any] | None = None
    return QueryPlanAnswer


def _JobListAnswer() -> type[Declared]:
    class JobListAnswer(Declared):
        'The scheduled jobs on one instance.'

        object_name = 'output_job_list'
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        ip: StrictStr | None = None
        credential_name: StrictStr | None = None
        jobs: list[Any] | None = None
        count: Annotated[StrictInt, Field(ge=0)] | None = None
        enabled_count: Annotated[StrictInt, Field(ge=0)] | None = None
        disabled_hidden: Annotated[StrictInt, Field(ge=0)] | None = None
        note: StrictStr | None = None
    return JobListAnswer


def _TableLoadAnswer() -> type[Declared]:
    class TableLoadAnswer(Declared):
        'A spreadsheet loaded into a new table.'

        object_name = 'output_table_load'
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        database_name: StrictStr | None = None
        f_schema: StrictStr | None = Field(default=None, alias='schema')
        table_name: StrictStr | None = None
        qualified_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        columns: list[Any] | None = None
        column_count: Annotated[StrictInt, Field(ge=0)] | None = None
        column_type: StrictStr | None = None
        created: StrictBool | None = None
        dropped_existing: StrictBool | None = None
        rows_in_sheet: Annotated[StrictInt, Field(ge=0)] | None = None
        rows_inserted: Annotated[StrictInt, Field(ge=0)] | None = None
        sheet_truncated: StrictBool | None = None
        source_format: StrictStr | None = None
        source_delimiter: StrictStr | None = None
        source_encoding: StrictStr | None = None
        ddl_transactional: StrictBool | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
    return TableLoadAnswer


def _DescribeObjectAnswer() -> type[Declared]:
    class DescribeObjectAnswer(Declared):
        "What a config object's fields mean."

        object_name = 'output_describe_object'
        objects: list[Any] | None = None
        reference: StrictStr | None = None
        f_object: dict[str, Any] | None = Field(default=None, alias='object')
        field: dict[str, Any] | None = None
    return DescribeObjectAnswer


def _DueCheckAnswer() -> type[Declared]:
    class DueCheckAnswer(Declared):
        'Whether a schedule would run now, and why not.'

        object_name = 'output_due_check'
        due: StrictBool | None = None
        reason: StrictStr | None = None
        last_run: StrictStr | None = None
        next_due_at: StrictStr | None = None
    return DueCheckAnswer


def _CheckObjectsAnswer() -> type[Declared]:
    class CheckObjectsAnswer(Declared):
        "This node's data/ held to the reference."

        object_name = 'output_check_objects'
        data_dir: StrictStr | None = None
        records_walked: Annotated[StrictInt, Field(ge=0)] | None = None
        objects_checked: Annotated[StrictInt, Field(ge=0)] | None = None
        violations: list[Any] | None = None
        notices: list[Any] | None = None
        deprecated: list[Any] | None = None
        unlisted: list[Any] | None = None
        files_missing: list[Any] | None = None
        ok: StrictBool | None = None
    return CheckObjectsAnswer


def _CheckReferencesAnswer() -> type[Declared]:
    class CheckReferencesAnswer(Declared):
        'Every pointer from one config file into another, and the ones that land nowhere.'

        object_name = 'output_check_references'
        data_dir: StrictStr | None = None
        pointers_checked: Annotated[StrictInt, Field(ge=0)] | None = None
        dangling: list[Any] | None = None
        inactive: list[Any] | None = None
        not_configured: list[Any] | None = None
        unreadable: list[Any] | None = None
        ok: StrictBool | None = None
    return CheckReferencesAnswer


def _ConfigMigrationAnswer() -> type[Declared]:
    class ConfigMigrationAnswer(Declared):
        "Config files moved to this version's shapes."

        object_name = 'output_config_migration'
        dry_run: StrictBool | None = None
        data_dir: StrictStr | None = None
        files: list[Any] | None = None
        steps: list[Any] | None = None
        records_changed: Annotated[StrictInt, Field(ge=0)] | None = None
        conflicts: Annotated[StrictInt, Field(ge=0)] | None = None
        backup_dir: StrictStr | None = None
        backed_up: list[Any] | None = None
        check_objects: dict[str, Any] | None = None
        check_references: dict[str, Any] | None = None
    return ConfigMigrationAnswer


def _PostgresqlRecoveryAnswer() -> type[Declared]:
    class PostgresqlRecoveryAnswer(Declared):
        'Whether a PostgreSQL cluster has left recovery, as the server answered it (2.2, 1.614).'

        object_name = 'output_postgresql_recovery'
        in_recovery: StrictBool
        replay_paused: StrictBool
        databases: Annotated[StrictInt, Field(ge=0)]
        server_warning: Annotated[StrictStr, NOT_BLANK] | None = None
    return PostgresqlRecoveryAnswer


def _ContainerStateAnswer() -> type[Declared]:
    class ContainerStateAnswer(Declared):
        "A Docker container's state as docker inspect answers it (2.2, 1.615)."

        object_name = 'output_container_state'
        status: Literal['created', 'running', 'paused', 'restarting', 'removing', 'exited', 'dead']
        restart_count: Annotated[StrictInt, Field(ge=0)]
    return ContainerStateAnswer


def _OracleInstanceStateAnswer() -> type[Declared]:
    class OracleInstanceStateAnswer(Declared):
        'An Oracle instance as v$instance says it is, after a restore step (2.2, 1.615).'

        object_name = 'output_oracle_instance_state'
        instance_name: Annotated[StrictStr, NOT_BLANK]
        status: Literal['STARTED', 'MOUNTED', 'OPEN', 'OPEN MIGRATE']
    return OracleInstanceStateAnswer


def _OracleDatabaseStateAnswer() -> type[Declared]:
    class OracleDatabaseStateAnswer(Declared):
        'An Oracle database as v$database says it is, after a restore step (2.2, 1.615); none in NOMOUNT.'

        object_name = 'output_oracle_database_state'
        name: Annotated[StrictStr, NOT_BLANK]
        open_mode: Literal['MOUNTED', 'READ WRITE', 'READ ONLY', 'READ ONLY WITH APPLY', 'MIGRATE']
        database_role: Literal['PRIMARY', 'PHYSICAL STANDBY', 'LOGICAL STANDBY', 'SNAPSHOT STANDBY', 'FAR SYNC']
        dbid: Annotated[StrictInt, Field(ge=0)]
    return OracleDatabaseStateAnswer


def _OracleNewestLogScnAnswer() -> type[Declared]:
    class OracleNewestLogScnAnswer(Declared):
        'The SCN the newest archived-log backup under a folder reaches, as the source database answers it (2.2, 1.615).'

        object_name = 'output_oracle_newest_log_scn'
        next_change: Annotated[StrictInt, Field(ge=0)] | None
    return OracleNewestLogScnAnswer


def _RestoreStepAnswer() -> type[Declared]:
    class RestoreStepAnswer(Declared):
        'One restore step on one engine: what it applied, or would.'

        object_name = 'output_restore_step'
        db_type: StrictStr | None = None
        level: StrictStr | None = None
        applied: list[Any] | None = None
        ran: list[Any] | None = None
        via: StrictStr | None = None
        exit_code: Annotated[StrictInt, Field(ge=-2147483648, le=2147483647)] | None = None
        stdout: StrictStr | None = None
        stderr: StrictStr | None = None
        timed_out: StrictBool | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
        dry_run: StrictBool | None = None
        statements: list[Any] | None = None
        recovered: StrictBool | None = None
        stopat: StrictStr | None = None
        mode: StrictStr | None = None
        steps: list[RestoreStepRunAnswer] | None = None
        scripts: dict[str, Any] | None = None
        cataloged: list[Any] | None = None
        backup_location: StrictStr | None = None
        note: StrictStr | None = None
        action: StrictStr | None = None
        command: StrictStr | None = None
        container: StrictStr | None = None
        data_dir: StrictStr | None = None
        wrote: StrictStr | None = None
        plan: dict[str, Any] | None = None
        recovery: PostgresqlRecoveryAnswer | None = None
        recovery_target_time: StrictStr | None = None
        staged_into_container: list[StrictStr] | None = None
        target_held: TargetHeldAnswer | None = None
        pdb: StrictStr | None = None
        schemas: dict[str, Any] | None = None
        imp_verdict: Literal['ok', 'warnings', 'failed', 'unfinished'] | None = None
        warnings: dict[str, Any] | None = None
        first_warnings: list[Any] | None = None
        tables: Annotated[StrictInt, Field(ge=0)] | None = None
        rows: Annotated[StrictInt, Field(ge=0)] | None = None
        invalid_objects: Annotated[StrictInt, Field(ge=0)] | None = None
        objects: Annotated[StrictInt, Field(ge=0)] | None = None
        replaced: list[Any] | None = None
        left: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
        read_from_host: list[StrictStr] | None = None
        wal_copy: StrictStr | None = None
    return RestoreStepAnswer


def _RestoreKeyAnswer() -> type[Declared]:
    class RestoreKeyAnswer(Declared):
        "A backup-encryption certificate imported onto the target (SQL Server), or the source's TDE keystore placed and opened (Oracle)."

        object_name = 'output_restore_key'
        certificate_name: StrictStr | None = None
        thumbprint: StrictStr | None = None
        imported: StrictBool | None = None
        statements: list[Any] | None = None
        dry_run: StrictBool | None = None
        ok: StrictBool | None = None
        db_type: StrictStr | None = None
        keystore_dir: StrictStr | None = None
        wallet_root: StrictStr | None = None
        keystore_location: StrictStr | None = None
        copied: list[Any] | None = None
        already_there: list[Any] | None = None
        pending_restart: StrictBool | None = None
        restarted: StrictBool | None = None
        status: StrictStr | None = None
        wallet_type: StrictStr | None = None
        wallets: list[Any] | None = None
        key_ids: list[Any] | None = None
        notes: list[Any] | None = None
    return RestoreKeyAnswer


def _RestoreMetadataAnswer() -> type[Declared]:
    class RestoreMetadataAnswer(Declared):
        'Server-level metadata replayed after a restore.'

        object_name = 'output_restore_metadata'
        ok: StrictBool | None = None
        files: list[Any] | None = None
        applied: list[Any] | None = None
        dry_run: StrictBool | None = None
    return RestoreMetadataAnswer


def _VerifyRestoreAnswer() -> type[Declared]:
    class VerifyRestoreAnswer(Declared):
        'Whether the restored databases open, one row each.'

        object_name = 'output_verify_restore'
        ok: StrictBool | None = None
        databases: list[VerifiedDatabaseAnswer] | None = None
        checked: Annotated[StrictInt, Field(ge=0)] | None = None
        failed: Annotated[StrictInt, Field(ge=0)] | None = None
    return VerifyRestoreAnswer


def _BackupFileListingAnswer() -> type[Declared]:
    class BackupFileListingAnswer(Declared):
        'One backup a list-backup-files answer names (common.backupfiles.row).'

        object_name = 'output_backup_file_listing'
        path: Annotated[StrictStr, NOT_BLANK]
        kind: Literal['full', 'diff', 'log', 'controlfile']
        database_name: StrictStr | None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None
        finished_at: StrictStr | None
        age_seconds: Annotated[StrictInt, Field(ge=0)] | None
        first_lsn: StrictStr | None = None
        last_lsn: StrictStr | None = None
        checkpoint_lsn: StrictStr | None = None
        differential_base_lsn: StrictStr | None = None
        finished_at_utc: StrictStr | None = None
        start_wal: StrictStr | None = None
        wal_segments: list[StrictStr] = None
    return BackupFileListingAnswer


def _BackupStopSessionAnswer() -> type[Declared]:
    class BackupStopSessionAnswer(Declared):
        'One engine session a backup stop ended or found still open.'

        object_name = 'output_backup_stop_session'
        session_id: Annotated[StrictInt, Field(ge=0)]
        database: StrictStr
    return BackupStopSessionAnswer


def _CopiedFileAnswer() -> type[Declared]:
    class CopiedFileAnswer(Declared):
        'One file a copy-files answer names, copied and proven or not.'

        object_name = 'output_copied_file'
        source: Annotated[StrictStr, NOT_BLANK]
        target: Annotated[StrictStr, NOT_BLANK]
        file_name: StrictStr
        size_bytes: Annotated[StrictInt, Field(ge=0)]
        sha256: StrictStr
        ok: StrictBool
        bytes_copied: Annotated[StrictInt, Field(ge=0)]
        sha256_streamed: StrictStr | None
        error: StrictStr
        exists: StrictBool = None
        warning: StrictStr = None
        encrypted_path: StrictStr = None
        encrypted_size_bytes: Annotated[StrictInt, Field(ge=0)] = None
        encrypted_sha256: StrictStr = None
        key_id: Annotated[StrictInt, Field(ge=0)] = None
        age_version: StrictStr = None
    return CopiedFileAnswer


def _HashedFileAnswer() -> type[Declared]:
    class HashedFileAnswer(Declared):
        'One file a file-checksum answer names - hashed, or opened and not readable.'

        object_name = 'output_hashed_file'
        path: Annotated[StrictStr, NOT_BLANK]
        sha256: StrictStr | None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None
        mtime_utc: StrictStr | None
        reason: Annotated[StrictStr, NOT_BLANK] = None
    return HashedFileAnswer


def _ListedFileAnswer() -> type[Declared]:
    class ListedFileAnswer(Declared):
        'One entry a list-files answer names.'

        object_name = 'output_listed_file'
        path: Annotated[StrictStr, NOT_BLANK]
        f_type: Literal['file', 'link', 'other'] = Field(alias='type')
        size_bytes: Annotated[StrictInt, Field(ge=0)]
        mtime_utc: StrictStr | None
    return ListedFileAnswer


def _RestoredToAnswer() -> type[Declared]:
    class RestoredToAnswer(Declared):
        'Where SQL Server says a restored database was restored to (msdb.restorehistory).'

        object_name = 'output_restored_to'
        stop_at: StrictStr | None
        last_backup_finished: StrictStr | None
        last_backup_finished_utc: StrictStr | None
        last_backup_type: StrictStr | None
        restored_at: StrictStr | None
    return RestoredToAnswer


def _OracleStateAnswer() -> type[Declared]:
    class OracleStateAnswer(Declared):
        'An Oracle instance and its database as they answered (lib.oracle_state.read).'

        object_name = 'output_oracle_state'
        instance: OracleInstanceStateAnswer | None
        database: OracleDatabaseStateAnswer | None
    return OracleStateAnswer


def _VerifiedDatabaseAnswer() -> type[Declared]:
    class VerifiedDatabaseAnswer(Declared):
        'One database a verify-restore answer judged.'

        object_name = 'output_verified_database'
        database_name: Annotated[StrictStr, NOT_BLANK]
        ok: StrictBool
        state: StrictStr | None
        detail: StrictStr
        recovery_model: StrictStr | None = None
        restored_to: RestoredToAnswer | None = None
        recovery: PostgresqlRecoveryAnswer | None = None
        oracle_state: OracleStateAnswer = None
    return VerifiedDatabaseAnswer


def _RestoreStepRunAnswer() -> type[Declared]:
    class RestoreStepRunAnswer(Declared):
        'One command a restore step ran - or, in a dry run, would run.'

        object_name = 'output_restore_step_run'
        step: Annotated[StrictStr, NOT_BLANK]
        exit_code: Annotated[StrictInt, Field(ge=-2147483648)] | None = None
        output_tail: StrictStr = None
        state: OracleStateAnswer | None = None
    return RestoreStepRunAnswer


def _TargetHeldAnswer() -> type[Declared]:
    class TargetHeldAnswer(Declared):
        "What a restore's target held before it was replaced, as the step read it (common.restorestep.target_holds.answer)."

        object_name = 'output_target_held'
        read: StrictBool
        empty: StrictBool
        what: StrictStr
        replaced: StrictBool
    return TargetHeldAnswer


def _CleanupKeptAnswer() -> type[Declared]:
    class CleanupKeptAnswer(Declared):
        'A file past its window that the catalog does not know - kept, by name (backup_restore.verified_cleanup.delete_files).'

        object_name = 'output_cleanup_kept'
        path: StrictStr
        reason: StrictStr
    return CleanupKeptAnswer


def _CleanupNotDeletedAnswer() -> type[Declared]:
    class CleanupNotDeletedAnswer(Declared):
        'An item past its window whose deletion was not proven (backup_restore.verified_cleanup).'

        object_name = 'output_cleanup_not_deleted'
        path: StrictStr
        status: StrictStr
        reason: StrictStr = None
    return CleanupNotDeletedAnswer


def _StagingPruneAnswer() -> type[Declared]:
    class StagingPruneAnswer(Declared):
        "What a restore's staging cleanup did: whether it ran, how many staged files past retention it removed, what it kept and why (backup_restore.restore_script.prune_staged_backups)."

        object_name = 'output_staging_prune'
        ran: StrictBool
        reason: StrictStr = None
        pruned: Annotated[StrictInt, Field(ge=0)]
        retention_seconds: Annotated[StrictInt, Field(ge=0)]
        folders_removed: Annotated[StrictInt, Field(ge=0)] = None
        kept_unknown: list[CleanupKeptAnswer] = None
        not_deleted: list[CleanupNotDeletedAnswer] = None
        error: StrictStr = None
    return StagingPruneAnswer


def _CleanupForcedAnswer() -> type[Declared]:
    class CleanupForcedAnswer(Declared):
        'A file deleted by hand with force: what was removed (backup_restore.verified_cleanup).'

        object_name = 'output_cleanup_forced'
        path: StrictStr
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None
        sha256: StrictStr | None
    return CleanupForcedAnswer


def _VerifiedCleanupAnswer() -> type[Declared]:
    class VerifiedCleanupAnswer(Declared):
        'What a verified cleanup did with the paths it was given: each deleted, gone already, would be deleted, not deleted, kept or forced (backup_restore.verified_cleanup.delete_files).'

        object_name = 'output_verified_cleanup'
        deleted: list[StrictStr]
        already_gone: list[StrictStr]
        would_delete: list[StrictStr]
        not_deleted: list[CleanupNotDeletedAnswer]
        kept: list[CleanupKeptAnswer]
        forced: list[CleanupForcedAnswer]
    return VerifiedCleanupAnswer


def _JudgedBackupFileAnswer() -> type[Declared]:
    class JudgedBackupFileAnswer(Declared):
        "A listed backup file with the retention rule's verdict (lib.backupfiles_retention.plan_retention)."

        object_name = 'output_judged_backup_file'
        path: Annotated[StrictStr, NOT_BLANK]
        kind: Literal['full', 'diff', 'log', 'controlfile'] = None
        database_name: StrictStr | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        finished_at: StrictStr | None = None
        age_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        first_lsn: StrictStr | None = None
        last_lsn: StrictStr | None = None
        checkpoint_lsn: StrictStr | None = None
        differential_base_lsn: StrictStr | None = None
        finished_at_utc: StrictStr | None = None
        start_wal: StrictStr | None = None
        wal_segments: list[StrictStr] = None
        verdict: Literal['keep', 'obsolete']
        reason: StrictStr
    return JudgedBackupFileAnswer


def _PruneBackupsJobAnswer() -> type[Declared]:
    class PruneBackupsJobAnswer(Declared):
        "One backup entry's prune: what it judged, deleted and kept (backup_restore.prune.run_prune)."

        object_name = 'output_prune_backups_job'
        job: StrictStr
        status: Literal['done', 'not_deleted', 'skipped', 'refused', 'error']
        reason: StrictStr = None
        error: StrictStr = None
        path: StrictStr = None
        retention_days: Annotated[StrictInt, Field(ge=0)] = None
        obsolete: Annotated[StrictInt, Field(ge=0)] = None
        deleted: Annotated[StrictInt, Field(ge=0)] = None
        kept: Annotated[StrictInt, Field(ge=0)] = None
        kept_unknown: list[CleanupKeptAnswer] = None
        forced: list[CleanupForcedAnswer] = None
        not_deleted: list[CleanupNotDeletedAnswer] = None
        report_only: StrictBool = None
    return PruneBackupsJobAnswer


def _PruneBackupsAnswer() -> type[Declared]:
    class PruneBackupsAnswer(Declared):
        'What backup_restore prune-backups did across the entries it was given (backup_restore.prune.run_prune).'

        object_name = 'output_prune_backups'
        configured: Annotated[StrictInt, Field(ge=0)]
        pruned: Annotated[StrictInt, Field(ge=0)]
        obsolete: Annotated[StrictInt, Field(ge=0)]
        deleted: Annotated[StrictInt, Field(ge=0)]
        failed: Annotated[StrictInt, Field(ge=0)]
        skipped: Annotated[StrictInt, Field(ge=0)]
        kept_unknown: Annotated[StrictInt, Field(ge=0)]
        apply: StrictBool
        force: StrictBool
        mode: Literal['age', 'recovery_window']
        jobs: list[PruneBackupsJobAnswer]
    return PruneBackupsAnswer


def _ScrubFileAnswer() -> type[Declared]:
    class ScrubFileAnswer(Declared):
        'A stored backup file the scrub found changed or gone.'

        object_name = 'output_scrub_file'
        server_id: Annotated[StrictStr, NOT_BLANK]
        file: Annotated[StrictStr, NOT_BLANK]
        host_path: Annotated[StrictStr, NOT_BLANK]
    return ScrubFileAnswer


def _ScrubSkippedAnswer() -> type[Declared]:
    class ScrubSkippedAnswer(Declared):
        'A stored backup file the scrub did not read, and why.'

        object_name = 'output_scrub_skipped'
        file: Annotated[StrictStr, NOT_BLANK]
        why: Annotated[StrictStr, NOT_BLANK]
    return ScrubSkippedAnswer


def _ScrubPrunedAnswer() -> type[Declared]:
    class ScrubPrunedAnswer(Declared):
        "A stored backup file gone by design - its retention, the archive cleanup or the offload's release - marked pruned."

        object_name = 'output_scrub_pruned'
        server_id: Annotated[StrictStr, NOT_BLANK]
        file: Annotated[StrictStr, NOT_BLANK]
        why: Annotated[StrictStr, NOT_BLANK]
    return ScrubPrunedAnswer


def _ScrubUnhashedAnswer() -> type[Declared]:
    class ScrubUnhashedAnswer(Declared):
        "A stored backup file whose run's hash step failed and whose hash could not be taken now either."

        object_name = 'output_scrub_unhashed'
        server_id: Annotated[StrictStr, NOT_BLANK]
        file: Annotated[StrictStr, NOT_BLANK]
        host_path: Annotated[StrictStr, NOT_BLANK]
        reason: Annotated[StrictStr, NOT_BLANK]
    return ScrubUnhashedAnswer


def _ScrubHashedLateAnswer() -> type[Declared]:
    class ScrubHashedLateAnswer(Declared):
        "A stored backup file whose run's hash step failed, finished by this pass."

        object_name = 'output_scrub_hashed_late'
        server_id: Annotated[StrictStr, NOT_BLANK]
        file: Annotated[StrictStr, NOT_BLANK]
        host_path: Annotated[StrictStr, NOT_BLANK]
        sha256: Annotated[StrictStr, NOT_BLANK]
        gap_seconds: Annotated[StrictInt, Field(ge=0)]
        window_seconds: Annotated[StrictInt, Field(ge=0)]
    return ScrubHashedLateAnswer


def _ScrubDiscardedAnswer() -> type[Declared]:
    class ScrubDiscardedAnswer(Declared):
        "A stored backup file whose run's hash step failed, read again only past its entry's late_hash_window_seconds: deleted at its source unproven, never offloaded (2.2.0.1)."

        object_name = 'output_scrub_discarded'
        server_id: Annotated[StrictStr, NOT_BLANK]
        file: Annotated[StrictStr, NOT_BLANK]
        host_path: Annotated[StrictStr, NOT_BLANK]
        gap_seconds: Annotated[StrictInt, Field(ge=0)]
        window_seconds: Annotated[StrictInt, Field(ge=0)]
        deleted: StrictBool
        replaced_by_run_id: Annotated[StrictInt, Field(ge=0)] | None
        replaced_by_started_at: Annotated[StrictStr, NOT_BLANK] | None
        reason: Annotated[StrictStr, NOT_BLANK]
    return ScrubDiscardedAnswer


def _ScrubDamagedAnswer() -> type[Declared]:
    class ScrubDamagedAnswer(Declared):
        'A stored backup file its server opened and could not read - a bad block, a CRC error - marked damaged in the catalog.'

        object_name = 'output_scrub_damaged'
        file: ScrubFileAnswer
        database_name: StrictStr
        file_type: Annotated[StrictStr, NOT_BLANK]
        reason: Annotated[StrictStr, NOT_BLANK]
        found_at: Annotated[StrictStr, NOT_BLANK]
        repository_copy: StrictBool
        chain_gap: ChainGapAnswer | None
        chain_whole: StrictStr
    return ScrubDamagedAnswer


def _ChainGapAnswer() -> type[Declared]:
    class ChainGapAnswer(Declared):
        'A log, WAL segment or archivelog lost, and the point-in-time window its loss breaks.'

        object_name = 'output_chain_gap'
        database_name: StrictStr
        file: Annotated[StrictStr, NOT_BLANK]
        file_type: Annotated[StrictStr, NOT_BLANK]
        placed: StrictBool
        lost_from: Annotated[StrictStr, NOT_BLANK] | None
        next_base: Annotated[StrictStr, NOT_BLANK] | None
        next_base_started_at: Annotated[StrictStr, NOT_BLANK] | None
    return ChainGapAnswer


def _BackupScrubAnswer() -> type[Declared]:
    class BackupScrubAnswer(Declared):
        'verify-backup-files: each stored backup file held to the checksum its backup recorded (backup.verify_backup_files).'

        object_name = 'output_backup_scrub'
        checked: Annotated[StrictInt, Field(ge=0)]
        match: Annotated[StrictInt, Field(ge=0)]
        mismatch: list[ScrubFileAnswer]
        missing: list[ScrubFileAnswer]
        skipped: list[ScrubSkippedAnswer]
        pruned: list[ScrubPrunedAnswer]
        unreadable: list[ScrubSkippedAnswer]
        damaged: list[ScrubDamagedAnswer]
        unhashed: list[ScrubUnhashedAnswer]
        hashed_late: list[ScrubHashedLateAnswer]
        discarded: list[ScrubDiscardedAnswer]
    return BackupScrubAnswer


def _LateChecksumAnswer() -> type[Declared]:
    class LateChecksumAnswer(Declared):
        "One file's hash step, finished by a later pass within its entry's late_hash_window_seconds - or why not (BackupCatalogStore.take_late_checksum)."

        object_name = 'output_late_checksum'
        file_id: Annotated[StrictInt, Field(ge=0)]
        file_name: Annotated[StrictStr, NOT_BLANK]
        taken: StrictBool
        reason: Annotated[StrictStr, NOT_BLANK] = None
        sha256: Annotated[StrictStr, NOT_BLANK] = None
        taken_at: Annotated[StrictStr, NOT_BLANK] = None
        window_seconds: Annotated[StrictInt, Field(ge=0)]
        gap_seconds: Annotated[StrictInt, Field(ge=0)] = None
        past_window: StrictBool = None
    return LateChecksumAnswer


def _RepositoryCountsAnswer() -> type[Declared]:
    class RepositoryCountsAnswer(Declared):
        'How many of each finding a repository folder check made.'

        object_name = 'output_repository_counts'
        stray: Annotated[StrictInt, Field(ge=0)]
        missing: Annotated[StrictInt, Field(ge=0)]
        size_differs: Annotated[StrictInt, Field(ge=0)]
        not_a_file: Annotated[StrictInt, Field(ge=0)]
    return RepositoryCountsAnswer


def _RepositoryCheckAnswer() -> type[Declared]:
    class RepositoryCheckAnswer(Declared):
        "A server's repository folder held to the copies the catalog proved there (offload.check_repository / check_folder)."

        object_name = 'output_repository_check'
        clean: StrictBool | None
        message: Annotated[StrictStr, NOT_BLANK]
        folder: Annotated[StrictStr, NOT_BLANK] = None
        files: Annotated[StrictInt, Field(ge=0)] | None = None
        expected: Annotated[StrictInt, Field(ge=0)] = None
        counts: RepositoryCountsAnswer = None
        findings: dict[str, Any] = None
        skipped: StrictBool = None
        offloads_running: list[StrictStr] = None
        found: StrictStr | None = None
    return RepositoryCheckAnswer


def _RefusedBackupEntryAnswer() -> type[Declared]:
    class RefusedBackupEntryAnswer(Declared):
        'A backup entry the loader kept out of every pass, and why (backup.load_backup_jobs(...).refused).'

        object_name = 'output_refused_backup_entry'
        backup_id: Annotated[StrictStr, NOT_BLANK]
        index: Annotated[StrictInt, Field(ge=0)]
        active: StrictBool
        reason: Annotated[StrictStr, NOT_BLANK]
    return RefusedBackupEntryAnswer


def _RefusedEntrySaidAnswer() -> type[Declared]:
    class RefusedEntrySaidAnswer(Declared):
        'What a backup pass said of a kept-out entry: refused (once per reason) or loading again (backup.say_refused_entries).'

        object_name = 'output_refused_entry_said'
        backup_id: Annotated[StrictStr, NOT_BLANK]
        phase: Literal['ERROR', 'END']
        reason: Annotated[StrictStr, NOT_BLANK] | None
    return RefusedEntrySaidAnswer


def _RefusedRestoreEntryAnswer() -> type[Declared]:
    class RefusedRestoreEntryAnswer(Declared):
        'A restore entry the loader kept out of every pass, and why (restore_script.load_script_restores(...).refused).'

        object_name = 'output_refused_restore_entry'
        restore_id: Annotated[StrictStr, NOT_BLANK]
        index: Annotated[StrictInt, Field(ge=0)]
        active: StrictBool
        reason: Annotated[StrictStr, NOT_BLANK]
    return RefusedRestoreEntryAnswer


def _RefusedRestoreSaidAnswer() -> type[Declared]:
    class RefusedRestoreSaidAnswer(Declared):
        'What a restore pass said of a kept-out entry: refused (once per reason) or loading again (backup.say_refused_entries with id_key restore_id).'

        object_name = 'output_refused_restore_said'
        restore_id: Annotated[StrictStr, NOT_BLANK]
        phase: Literal['ERROR', 'END']
        reason: Annotated[StrictStr, NOT_BLANK] | None
    return RefusedRestoreSaidAnswer


def _CheckEntriesAnswer() -> type[Declared]:
    class CheckEntriesAnswer(Declared):
        'Which backup and restore entries the scheduled passes would keep out, and whether an active one is among them (backup_restore check-entries; control deploy asks it before shipping restore_config.json).'

        object_name = 'output_check_entries'
        ok: StrictBool
        backups_loaded: Annotated[StrictInt, Field(ge=0)]
        restores_loaded: Annotated[StrictInt, Field(ge=0)]
        refused_backups: list[RefusedBackupEntryAnswer]
        refused_restores: list[RefusedRestoreEntryAnswer]
    return CheckEntriesAnswer


def _ReceiptChainAnswer() -> type[Declared]:
    class ReceiptChainAnswer(Declared):
        "Where a backup file sits in its engine's log sequence, as its script read it."

        object_name = 'output_receipt_chain'
        chain_first: StrictStr | None = None
        chain_last: StrictStr | None = None
        chain_checkpoint: StrictStr | None = None
        chain_base: StrictStr | None = None
        chain_diff_base: StrictStr | None = None
        chain_timeline: StrictStr | None = None
        chain_sequence_first: StrictStr | None = None
        chain_sequence_last: StrictStr | None = None
    return ReceiptChainAnswer


def _ReceiptBackupFileAnswer() -> type[Declared]:
    class ReceiptBackupFileAnswer(Declared):
        'One file a backup script wrote, as it states it (lib.integrity.parse_file_lines reads it).'

        object_name = 'output_receipt_backup_file'
        db: StrictStr
        f_type: Literal['FULL', 'DIFF', 'LOG', 'FULL_BASE', 'INCR_BASE', 'MANIFEST', 'WAL', 'RMAN_L0', 'RMAN_L1', 'ARCHIVELOG', 'CONTROLFILE', 'SPFILE', 'EXP_DUMP', 'EXPDP_DUMP', 'CERT'] = Field(alias='type')
        size: Annotated[StrictInt, Field(ge=0)] | None
        sha256: StrictStr
        verify: Literal['passed', 'failed', 'not_run']
        encrypted: StrictBool | None
        start: StrictStr
        note: StrictStr = None
        chain: ReceiptChainAnswer | None = None
        wal_ranges: StrictStr = None
        parent_wal_ranges: StrictStr = None
        host_path: StrictStr
        container: StrictStr
        path: Annotated[StrictStr, NOT_BLANK]
    return ReceiptBackupFileAnswer


def _ScriptResultAnswer() -> type[Declared]:
    class ScriptResultAnswer(Declared):
        'How a backup, stop or restore script ended - its last line (lib.script_receipt.ended_ok).'

        object_name = 'output_script_result'
        status: Literal['ok', 'error']
        reason: StrictStr = None
        level: StrictStr = None
        retention_days: Annotated[StrictInt, Field(ge=0)] = None
        retention_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        databases: list[StrictStr] = None
        encrypted: StrictBool = None
        archived_wal: StrictStr | None = None
        wal_files_kept: Annotated[StrictInt, Field(ge=0)] = None
        target: StrictStr = None
        size: Annotated[StrictInt, Field(ge=0)] | None = None
        export: Literal['ok', 'warnings'] = None
        verify: Literal['passed', 'failed', 'not_run'] = None
        rman_rc: Annotated[StrictInt, Field(ge=0)] = None
        note: StrictStr = None
        instance_metadata: StrictStr = None
        phase: Literal['init', 'restore-key', 'copy-backup', 'restore-data', 'verify'] = None
        restore_id: StrictStr = None
        restored: RestoreScriptVerifiedAnswer = None
    return ScriptResultAnswer


def _ScriptLineAnswer() -> type[Declared]:
    class ScriptLineAnswer(Declared):
        'One line a backup, stop or restore script answers: exactly one of its receipt objects (lib.script_receipt.read).'

        object_name = 'output_script_line'
        backup_file: ReceiptBackupFileAnswer = None
        stop_step: ReceiptStopStepAnswer = None
        restore_phase: ReceiptRestorePhaseAnswer = None
        result: ScriptResultAnswer = None
    return ScriptLineAnswer


def _ReceiptStopStepAnswer() -> type[Declared]:
    class ReceiptStopStepAnswer(Declared):
        "One step a backup stop took on the run's host: a process step (the pid file, a process ended, the run's process checked, its container checked) or a session step (a SQL Server session ended, or left)."

        object_name = 'output_receipt_stop_step'
        step: Literal['pid_file', 'process_killed', 'process_checked', 'container_checked', 'session_killed', 'session_left']
        pid: Annotated[StrictInt, Field(ge=0)] | None
        found: StrictBool | None
        alive: StrictBool | None
        session_id: Annotated[StrictInt, Field(ge=0)] | None
        database: StrictStr | None
    return ReceiptStopStepAnswer


def _ReceiptRestorePhaseAnswer() -> type[Declared]:
    class ReceiptRestorePhaseAnswer(Declared):
        'A restore script entering one of its phases.'

        object_name = 'output_receipt_restore_phase'
        phase: Literal['restore-key', 'copy-backup', 'restore-data', 'verify']
        note: StrictStr
    return ReceiptRestorePhaseAnswer


def _RestoreScriptVerifiedAnswer() -> type[Declared]:
    class RestoreScriptVerifiedAnswer(Declared):
        "What a restore script's verify phase read from the restored database; each engine states its own fields."

        object_name = 'output_restore_script_verified'
        open_mode: StrictStr = None
        database_name: StrictStr = None
        dbid: StrictStr = None
        object_count: Annotated[StrictInt, Field(ge=0)] | None = None
        fresh: StrictBool = None
        age_minutes: Annotated[StrictInt, Field(ge=0)] | None = None
        allowed_minutes: Annotated[StrictInt, Field(ge=0)] | None = None
        server_version: StrictStr = None
        database_count: Annotated[StrictInt, Field(ge=0)] | None = None
        relation_count: Annotated[StrictInt, Field(ge=0)] | None = None
        system_identifier: StrictStr = None
        checkpoint: StrictStr = None
    return RestoreScriptVerifiedAnswer


def _RestoreStepDoneAnswer() -> type[Declared]:
    class RestoreStepDoneAnswer(Declared):
        'One step a restore ran, and whether it worked.'

        object_name = 'output_restore_step_done'
        step: StrictStr
        ok: StrictBool
    return RestoreStepDoneAnswer


def _RestoreContinuedAnswer() -> type[Declared]:
    class RestoreContinuedAnswer(Declared):
        "A database a restore took up from this entry's own unfinished run (1.372)."

        object_name = 'output_restore_continued'
        database_name: StrictStr
        source_database: StrictStr
        complete: StrictBool
        from_run: Annotated[StrictInt, Field(ge=0)] | None
        after_file: StrictStr | None
        after: StrictStr | None
        skipped: Annotated[StrictInt, Field(ge=0)] = None
        left: Annotated[StrictInt, Field(ge=0)] = None
    return RestoreContinuedAnswer


def _RestoreLandedAnswer() -> type[Declared]:
    class RestoreLandedAnswer(Declared):
        'Where one restored database stopped, as the target recorded it, against what the plan asked (1.362).'

        object_name = 'output_restore_landed'
        database_name: StrictStr
        source_database: StrictStr
        state: StrictStr | None
        asked: StrictStr
        by_stopat: StrictBool
        chain_ends: StrictStr
        stop_at: StrictStr | None
        last_backup_finished: StrictStr | None
        last_backup_type: StrictStr | None
        restored_at: StrictStr | None
        verdict: StrictStr
    return RestoreLandedAnswer


def _RestorePlainDeletedAnswer() -> type[Declared]:
    class RestorePlainDeletedAnswer(Declared):
        'The staged copies a restore deleted once it worked (1.371) - decrypted or plain.'

        object_name = 'output_restore_plain_deleted'
        plain_files: Annotated[StrictInt, Field(ge=0)]
        deleted: Annotated[StrictInt, Field(ge=0)]
        already_gone: Annotated[StrictInt, Field(ge=0)]
        bytes_deleted: Annotated[StrictInt, Field(ge=0)]
        earlier_runs: Annotated[StrictInt, Field(ge=0)] = None
        not_deleted: list[Any] = None
        error: StrictStr = None
        recorded: Annotated[StrictInt, Field(ge=0)] = None
        record_error: StrictStr = None
    return RestorePlainDeletedAnswer


def _RestoreStagedFileAnswer() -> type[Declared]:
    class RestoreStagedFileAnswer(Declared):
        'One file a restore staged on its target, proven there.'

        object_name = 'output_restore_staged_file'
        path: StrictStr
        size_bytes: Annotated[StrictInt, Field(ge=0)]
        sha256: StrictStr
        key_id: Annotated[StrictInt, Field(ge=0)] = None
        already_staged: StrictBool = None
        decrypted_on: StrictStr = None
    return RestoreStagedFileAnswer


def _RestoreTransferredAnswer() -> type[Declared]:
    class RestoreTransferredAnswer(Declared):
        "What a restore onto another machine copied there and proved - from the source server, or decrypted from the repository's encrypted copies."

        object_name = 'output_restore_transferred'
        copied: Annotated[StrictInt, Field(ge=0)]
        bytes_copied: Annotated[StrictInt, Field(ge=0)]
        skipped: Annotated[StrictInt, Field(ge=0)]
        encrypted: StrictBool = None
        files: list[RestoreStagedFileAnswer] = None
        copy_mode: StrictStr = None
        restore_run_id: Annotated[StrictInt, Field(ge=0)] | None = None
        restore_from: StrictStr = None
        repository_server_id: StrictStr = None
        repository_dir: StrictStr = None
        space_check: dict[str, Any] | None = None
        opened_for_engine: StrictBool | None = None
        absent_at_source: list[StrictStr] = None
        folders_absent_at_source: list[StrictStr] = None
        removed_absent_at_source: Annotated[StrictInt, Field(ge=0)] = None
        written_after_the_plan: list[StrictStr] = None
        integrity: dict[str, Any] = None
        include: list[StrictStr] = None
        copy_selection: StrictStr = None
        chain_said: StrictStr = None
        chain_members: list[Any] = None
        pruned: Annotated[StrictInt, Field(ge=0)] = None
        retention_seconds: Annotated[StrictInt, Field(ge=0)] = None
    return RestoreTransferredAnswer


def _RestoreByIdAnswer() -> type[Declared]:
    class RestoreByIdAnswer(Declared):
        'What restore-by-id did: a restore run, or a copy only (2.2, 1.627). Its dry run answers another object.'

        object_name = 'output_restore_by_id'
        restore_id: StrictStr
        db_type: StrictStr
        copy_only: StrictBool = None
        dry_run: StrictBool = None
        steps: list[RestoreStepDoneAnswer]
        transferred: RestoreTransferredAnswer | None = None
        point_in_time: StrictStr | None = None
        warnings: list[StrictStr]
        plan: StrictStr = None
        verify: VerifyRestoreAnswer | None = None
        pruned: StagingPruneAnswer | None = None
        landed: list[RestoreLandedAnswer] = None
        restore_run_id: Annotated[StrictInt, Field(ge=0)] | None = None
        continued: list[RestoreContinuedAnswer] = None
        plain_deleted: RestorePlainDeletedAnswer | None = None
    return RestoreByIdAnswer


def _CatalogCorrectRowsAnswer() -> type[Declared]:
    class CatalogCorrectRowsAnswer(Declared):
        'The rows a correction changes, table by table.'

        object_name = 'output_catalog_correct_rows'
        backup_files: Annotated[StrictInt, Field(ge=0)] = None
        backup_file_checks: Annotated[StrictInt, Field(ge=0)] = None
        restore_run_files: Annotated[StrictInt, Field(ge=0)] = None
        restore_chain_files: Annotated[StrictInt, Field(ge=0)] = None
        copy_attempts: Annotated[StrictInt, Field(ge=0)] = None
    return CatalogCorrectRowsAnswer


def _CatalogCorrectAnswer() -> type[Declared]:
    class CatalogCorrectAnswer(Declared):
        'What catalog-correct wrote, or would write (2.1, G-25).'

        object_name = 'output_catalog_correct'
        file_id: Annotated[StrictInt, Field(ge=0)]
        file_name: StrictStr
        backup_id: StrictStr
        column: Literal['file_type']
        was: Literal['FULL', 'DIFF', 'LOG', 'FULL_BASE', 'INCR_BASE', 'MANIFEST', 'WAL', 'RMAN_L0', 'RMAN_L1', 'ARCHIVELOG', 'CONTROLFILE', 'SPFILE', 'EXP_DUMP', 'EXPDP_DUMP', 'CERT']
        value: Literal['FULL', 'DIFF', 'LOG', 'FULL_BASE', 'INCR_BASE', 'MANIFEST', 'WAL', 'RMAN_L0', 'RMAN_L1', 'ARCHIVELOG', 'CONTROLFILE', 'SPFILE', 'EXP_DUMP', 'EXPDP_DUMP', 'CERT']
        how: Literal['applied', 'recorded']
        applied: StrictBool
        rows: CatalogCorrectRowsAnswer
        correction_id: Annotated[StrictInt, Field(ge=0)] = None
    return CatalogCorrectAnswer


def _CatalogCorrectRunAnswer() -> type[Declared]:
    class CatalogCorrectRunAnswer(Declared):
        'What catalog-correct-run wrote, or would write, and what in the store proves it (2.5.0, 2.2.0.11 / 2.2.0.13).'

        object_name = 'output_catalog_correct_run'
        table: Literal['backup_runs', 'restore_runs']
        run_id: Annotated[StrictInt, Field(ge=0)]
        column: Literal['ended_at', 'phase']
        was: Annotated[StrictStr, NOT_BLANK]
        value: Annotated[StrictStr, NOT_BLANK]
        proof: Annotated[StrictStr, NOT_BLANK]
        applied: StrictBool
        tables_changed: Annotated[StrictStr, NOT_BLANK] = None
        correction_id: Annotated[StrictInt, Field(ge=0)] = None
    return CatalogCorrectRunAnswer


def _CatalogCorrectRunRequest() -> type[Declared]:
    class CatalogCorrectRunRequest(Declared):
        "One run row's column to correct where the store proves it, with who and why (backup_restore catalog-correct-run)."

        object_name = 'input_catalog_correct_run'
        table: Literal['backup_runs', 'restore_runs']
        run_id: Annotated[StrictInt, Field(ge=1)]
        column: Literal['ended_at', 'phase']
        value: Annotated[StrictStr, NOT_BLANK]
        reason: Annotated[StrictStr, NOT_BLANK]
        by: Annotated[StrictStr, NOT_BLANK]
        apply: StrictBool = None
    return CatalogCorrectRunRequest


def _CatalogSignExistingAnswer() -> type[Declared]:
    class CatalogSignExistingAnswer(Declared):
        'What the signing of the rows written before signed, signed as found and refused (backup_restore catalog-sign-existing, 2.4.0.1).'

        object_name = 'output_catalog_sign_existing'
        applied: StrictBool
        signing_run_id: Annotated[StrictInt, Field(ge=1)] | None
        dkid: Annotated[StrictStr, NOT_BLANK]
        snapshot: dict[str, Any]
        counts: dict[str, Any]
        refused_total: Annotated[StrictInt, Field(ge=0)]
        refused: list[SigningRefusalAnswer]
    return CatalogSignExistingAnswer


def _CatalogSignExistingRequest() -> type[Declared]:
    class CatalogSignExistingRequest(Declared):
        'The signing of the rows written before the catalog signed, asked once per node (backup_restore catalog-sign-existing, 2.4.0.1).'

        object_name = 'input_catalog_sign_existing'
        by: Annotated[StrictStr, NOT_BLANK]
        apply: StrictBool = None
    return CatalogSignExistingRequest


def _SigningRefusalAnswer() -> type[Declared]:
    class SigningRefusalAnswer(Declared):
        'One row the signing of the rows written before refused, and why (2.4.0.1).'

        object_name = 'output_signing_refusal'
        table: Annotated[StrictStr, NOT_BLANK]
        row_id: Annotated[StrictInt, Field(ge=1)]
        why: Annotated[StrictStr, NOT_BLANK]
    return SigningRefusalAnswer


def _ChainCoordinatesFailedAnswer() -> type[Declared]:
    class ChainCoordinatesFailedAnswer(Declared):
        'One catalogued file whose coordinates could not be written.'

        object_name = 'output_chain_coordinates_failed'
        file_id: Annotated[StrictInt, Field(ge=0)]
        why: StrictStr
    return ChainCoordinatesFailedAnswer


def _ChainCoordinatesFillAnswer() -> type[Declared]:
    class ChainCoordinatesFillAnswer(Declared):
        "Where each file of a run sits in its engine's log sequence, and when its backup began and ended, asked of the source and written where the row has none (2.1.0, 1.570; 2.5.0.3)."

        object_name = 'output_chain_coordinates_fill'
        asked: Annotated[StrictInt, Field(ge=0)]
        found: Annotated[StrictInt, Field(ge=0)]
        not_known: Annotated[StrictInt, Field(ge=0)]
        written: Annotated[StrictInt, Field(ge=0)]
        would_write: Annotated[StrictInt, Field(ge=0)]
        failed: list[ChainCoordinatesFailedAnswer]
        notes: list[StrictStr]
        times_found: Annotated[StrictInt, Field(ge=0)]
        times_not_known: Annotated[StrictInt, Field(ge=0)]
        times_written: Annotated[StrictInt, Field(ge=0)]
        times_would_write: Annotated[StrictInt, Field(ge=0)]
        times_kept: Annotated[StrictInt, Field(ge=0)]
        error: StrictStr = None
    return ChainCoordinatesFillAnswer


def _BackupAdoptedRunAnswer() -> type[Declared]:
    class BackupAdoptedRunAnswer(Declared):
        'One dead run of the entry, recorded as its own backup run with what it wrote (2.2, 1.609).'

        object_name = 'output_backup_adopted_run'
        job_run_id: Annotated[StrictInt, Field(ge=0)]
        job: StrictStr
        backup_run_id: Annotated[StrictInt, Field(ge=0)] | None
        files: Annotated[StrictInt, Field(ge=0)]
        names: list[StrictStr]
        chain_coordinates: ChainCoordinatesFillAnswer = None
    return BackupAdoptedRunAnswer


def _BackupAdoptAnswer() -> type[Declared]:
    class BackupAdoptAnswer(Declared):
        "What a backup run took in of its entry's runs that died before cataloguing what they wrote (2.2, 1.609)."

        object_name = 'output_backup_adopt'
        dead: Annotated[StrictInt, Field(ge=0)]
        adopted: list[BackupAdoptedRunAnswer]
        waiting: list[StrictStr]
        not_given: list[StrictStr]
        error: StrictStr = None
    return BackupAdoptAnswer


def _BackupCataloguedAnswer() -> type[Declared]:
    class BackupCataloguedAnswer(Declared):
        'What a backup run put in the catalog (0.34.0, 1.214).'

        object_name = 'output_backup_catalogued'
        backup_run_id: Annotated[StrictInt, Field(ge=0)]
        files: Annotated[StrictInt, Field(ge=0)]
        level: StrictStr | None
        verified: Annotated[StrictInt, Field(ge=0)]
        unverified: list[StrictStr]
        chain_coordinates: ChainCoordinatesFillAnswer = None
    return BackupCataloguedAnswer


def _BackupReceiptAnswer() -> type[Declared]:
    class BackupReceiptAnswer(Declared):
        "The whole of what a backup run's script said it wrote, kept when the catalog could not be written (2.5.0, item 2.2.0.5)."

        object_name = 'output_backup_receipt'
        job_run_id: Annotated[StrictInt, Field(ge=1)]
        backup_run_id: Annotated[StrictInt, Field(ge=1)] | None
        backup_id: Annotated[StrictStr, NOT_BLANK]
        server_id: Annotated[StrictStr, NOT_BLANK]
        level: Literal['full', 'diff', 'log']
        started_at: Annotated[StrictStr, NOT_BLANK]
        ended_at: Annotated[StrictStr, NOT_BLANK]
        status: Annotated[StrictStr, NOT_BLANK]
        error_text: StrictStr
        files: list[BackupFileAnswer]
    return BackupReceiptAnswer


def _UnrecordedRunAnswer() -> type[Declared]:
    class UnrecordedRunAnswer(Declared):
        'What became of a backup run the catalog holds no file of, when a later backup reached it (2.5.0, item 2.2.0.5).'

        object_name = 'output_unrecorded_run'
        outcome: Literal['recorded', 'waiting', 'abandoned']
        tier: Literal['', 'late_hash', 'receipt_match', '']
        age_seconds: Annotated[StrictInt, Field(ge=0)] | None
        files: Annotated[StrictInt, Field(ge=0)]
        why: Annotated[StrictStr, NOT_BLANK]
    return UnrecordedRunAnswer


def _FullBasesAnswer() -> type[Declared]:
    class FullBasesAnswer(Declared):
        'The full each database of a differential stands on, read before it runs (2.5.0, item 2.2.0.5).'

        object_name = 'output_full_bases'
        databases: list[FullBaseAnswer]
    return FullBasesAnswer


def _FullBaseAnswer() -> type[Declared]:
    class FullBaseAnswer(Declared):
        "Whether the full one database's next differential stands on is still held (2.5.0, item 2.2.0.5)."

        object_name = 'output_full_base'
        database: Annotated[StrictStr, NOT_BLANK]
        state: Literal['whole', 'lost', 'unsure']
        why: Annotated[StrictStr, NOT_BLANK]
    return FullBaseAnswer


def _RansomCheckAnswer() -> type[Declared]:
    class RansomCheckAnswer(Declared):
        'Whether a backup folder holds a ransomware marker (2.2, 1.615).'

        object_name = 'output_ransom_check'
        checked: StrictBool
        markers: list[StrictStr]
        error: StrictStr | None
    return RansomCheckAnswer


def _BackupScrubCountedAnswer() -> type[Declared]:
    class BackupScrubCountedAnswer(Declared):
        "A backup run's rolling scrub, counted (1.218): the lists are in output_backup_scrub."

        object_name = 'output_backup_scrub_counted'
        checked: Annotated[StrictInt, Field(ge=0)]
        match: Annotated[StrictInt, Field(ge=0)]
        mismatch_count: Annotated[StrictInt, Field(ge=0)]
        missing_count: Annotated[StrictInt, Field(ge=0)]
        pruned_count: Annotated[StrictInt, Field(ge=0)]
        unreadable_count: Annotated[StrictInt, Field(ge=0)]
        unhashed_count: Annotated[StrictInt, Field(ge=0)]
        hashed_late_count: Annotated[StrictInt, Field(ge=0)]
        discarded_count: Annotated[StrictInt, Field(ge=0)]
        damaged_count: Annotated[StrictInt, Field(ge=0)]
        error: StrictStr | None
    return BackupScrubCountedAnswer


def _ServerMetadataSummaryAnswer() -> type[Declared]:
    class ServerMetadataSummaryAnswer(Declared):
        'The few facts of an instance metadata export or replay a run keeps (1.5.0): the whole report is in its evidence file.'

        object_name = 'output_server_metadata_summary'
        ok: StrictBool
        status: StrictStr
        error: StrictStr = None
        blockers: list[StrictStr] = None
        evidence_file: StrictStr = None
        warnings: list[StrictStr] = None
        failures: list[StrictStr] = None
        replayed: list[StrictStr] = None
    return ServerMetadataSummaryAnswer


def _LockdownEngagedAnswer() -> type[Declared]:
    class LockdownEngagedAnswer(Declared):
        'The lockdown a run turned on (1.220).'

        object_name = 'output_lockdown_engaged'
        lockdown_id: Annotated[StrictInt, Field(ge=0)] | None
        already_on: StrictBool | None
    return LockdownEngagedAnswer


def _BackupRunMetadataAnswer() -> type[Declared]:
    class BackupRunMetadataAnswer(Declared):
        "What a backup run's job_runs row is closed with (its metadata_json)."

        object_name = 'output_backup_run_metadata'
        backup_id: StrictStr
        job: StrictStr
        server_id: StrictStr
        adopted: BackupAdoptAnswer = None
        exit_code: Annotated[StrictInt, Field(ge=0)] | None
        duration_ms: Annotated[StrictInt, Field(ge=0)]
        stdout_tail: StrictStr
        timeout_stop: BackupStopAnswer = None
        catalog: BackupCataloguedAnswer = None
        chain_broken: list[ChainGapAnswer] = None
        ransom_check: RansomCheckAnswer = None
        ransom_markers: list[StrictStr] = None
        size_anomalies: list[StrictStr] = None
        scrub: BackupScrubCountedAnswer = None
        server_metadata: ServerMetadataSummaryAnswer = None
        lockdown: LockdownEngagedAnswer = None
    return BackupRunMetadataAnswer


def _RestoreRunMetadataAnswer() -> type[Declared]:
    class RestoreRunMetadataAnswer(Declared):
        "What a script restore run's job_runs row starts and is closed with (its metadata_json)."

        object_name = 'output_restore_run_metadata'
        restore_id: StrictStr
        db_type: StrictStr
        server_id: StrictStr
        target_container: StrictStr | None
        source_id: StrictStr
        target_id: StrictStr | None
        target_host: StrictStr | None
        restore_mode: Literal['LATEST', 'POINT_IN_TIME']
        point_in_time_original: StrictStr = None
        point_in_time_utc: StrictStr = None
        action: Literal['restore', 'copy_only', '']
        exit_code: Annotated[StrictInt, Field(ge=0)] | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] = None
        status: Literal['done', 'error'] = None
        restored: StrictStr = None
        verified: StrictStr = None
        landed: StrictStr = None
        continued: StrictStr = None
        plain_deleted: StrictStr = None
        outcome: RestoreByIdAnswer | None = None
        warnings: list[StrictStr] = None
    return RestoreRunMetadataAnswer


def _RetentionWindowAnswer() -> type[Declared]:
    class RetentionWindowAnswer(Declared):
        "One file type's window in a recorded retention."

        object_name = 'output_retention_window'
        file_type: Literal['FULL', 'DIFF', 'LOG', 'FULL_BASE', 'INCR_BASE', 'MANIFEST', 'WAL', 'RMAN_L0', 'RMAN_L1', 'ARCHIVELOG', 'CONTROLFILE', 'SPFILE', 'EXP_DUMP', 'EXPDP_DUMP', 'CERT']
        seconds: Annotated[StrictInt, Field(ge=0)] | None
    return RetentionWindowAnswer


def _RetentionRecordAnswer() -> type[Declared]:
    class RetentionRecordAnswer(Declared):
        'The retention a backup run recorded of its entry (1.233): backup_runs.retention_json.'

        object_name = 'output_retention_record'
        default_seconds: Annotated[StrictInt, Field(ge=0)] | None
        uniform: StrictBool
        by_type: list[RetentionWindowAnswer]
    return RetentionRecordAnswer


def _RmanChainRecordAnswer() -> type[Declared]:
    class RmanChainRecordAnswer(Declared):
        'The RMAN chain an Oracle source named right after a backup run (0.40.0, 1.380): the pieces a restore from the repository copies by.'

        object_name = 'output_rman_chain_record'
        pieces: list[StrictStr]
        error: StrictStr | None
        clock_offset_minutes: Annotated[StrictInt, Field(ge=-1440)] | None
        recorded_at: StrictStr
    return RmanChainRecordAnswer


def _RmanChainAskedAnswer() -> type[Declared]:
    class RmanChainAskedAnswer(Declared):
        'What asking an Oracle source for its RMAN chain after a backup did (0.40.0, 1.380).'

        object_name = 'output_rman_chain_asked'
        piece_count: Annotated[StrictInt, Field(ge=0)]
        clock_offset_minutes: Annotated[StrictInt, Field(ge=-1440)] | None
        error: StrictStr | None
    return RmanChainAskedAnswer


def _RedoThreadAnswer() -> type[Declared]:
    class RedoThreadAnswer(Declared):
        'One redo thread as an Oracle source stated it right after a backup run (V$THREAD, 2.6.0.4).'

        object_name = 'output_redo_thread'
        thread: Annotated[StrictInt, Field(ge=1)]
        status: StrictStr
        enabled: StrictStr
        last_sequence: Annotated[StrictInt, Field(ge=0)] | None
        last_change: StrictStr | None
    return RedoThreadAnswer


def _RedoThreadsRecordAnswer() -> type[Declared]:
    class RedoThreadsRecordAnswer(Declared):
        "Each redo thread's state as an Oracle source stated it right after a backup run (2.6.0.4): a thread CLOSED then holds back no moment up to it."

        object_name = 'output_redo_threads_record'
        threads: list[RedoThreadAnswer]
        error: StrictStr | None
        recorded_at: StrictStr
    return RedoThreadsRecordAnswer


def _PlaintextSourceAnswer() -> type[Declared]:
    class PlaintextSourceAnswer(Declared):
        'The plaintext secret store a node may keep beside the encrypted one, as secret-set found it.'

        object_name = 'output_plaintext_source'
        path: StrictStr
        exists: StrictBool
        holds_ref: StrictBool = None
        warning: StrictStr = None
    return PlaintextSourceAnswer


def _ToolChoiceAnswer() -> type[Declared]:
    class ToolChoiceAnswer(Declared):
        'Which tool a step used and who decided it (lib.target_profile.ToolChoice).'

        object_name = 'output_tool_choice'
        tool: StrictStr
        chosen_by: Literal['request', 'config', 'rule', 'default']
        reason: StrictStr
    return ToolChoiceAnswer


def _BackupDatabaseAnswer() -> type[Declared]:
    class BackupDatabaseAnswer(Declared):
        'One backup run on a host.'

        object_name = 'output_backup_database'
        status: StrictStr | None = None
        exit_code: Annotated[StrictInt, Field(ge=0)] | None = None
        stdout: StrictStr | None = None
        stderr: StrictStr | None = None
        receipt: StrictBool = None
        error: StrictStr | None = None
        files: list[BackupFileAnswer] | None = None
        dry_run: StrictBool | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
        db_type: StrictStr | None = None
        label: StrictStr | None = None
        level: StrictStr | None = None
        script: StrictStr | None = None
        script_lines: Annotated[StrictInt, Field(ge=0)] | None = None
        host: StrictStr | None = None
        runtime: StrictStr | None = None
        container: StrictStr | None = None
        env_names: list[Any] | None = None
        timeout: Annotated[StrictInt, Field(ge=0)] | None = None
        timed_out: StrictBool | None = None
    return BackupDatabaseAnswer


def _CreateDbDockerAnswer() -> type[Declared]:
    class CreateDbDockerAnswer(Declared):
        'What create-db-docker built, for the caller to register.'

        object_name = 'output_create_db_docker'
        name: StrictStr | None = None
        engine: StrictStr | None = None
        version: StrictStr | None = None
        mode: StrictStr | None = None
        replicas: Annotated[StrictInt, Field(ge=0)] | None = None
        host_port: Annotated[StrictInt, Field(ge=0)] | None = None
        password_ref: StrictStr | None = None
        worker_host: StrictStr | None = None
        instance_dir: StrictStr | None = None
        compose_path: StrictStr | None = None
        backup_folder: StrictStr | None = None
        status: StrictStr | None = None
        healthy: StrictBool | None = None
        statuses: dict[str, Any] | None = None
        docker: dict[str, Any] | None = None
        dry_run: StrictBool | None = None
        plan_text: StrictStr | None = None
        summary: StrictStr | None = None
    return CreateDbDockerAnswer


def _MoveDbDockerAnswer() -> type[Declared]:
    class MoveDbDockerAnswer(Declared):
        'What move-db-docker moved, for the caller to repoint the registry.'

        object_name = 'output_move_db_docker'
        ok: StrictBool | None = None
        instance: dict[str, Any] | None = None
        engine: StrictStr | None = None
        source_host: StrictStr | None = None
        destination_host: StrictStr | None = None
        instance_dir: StrictStr | None = None
        compose_path: StrictStr | None = None
        statuses: dict[str, Any] | None = None
        bytes_transferred: Annotated[StrictInt, Field(ge=0)] | None = None
        artifacts: list[Any] | None = None
        source_stopped: StrictBool | None = None
        dry_run: StrictBool | None = None
        plan_text: StrictStr | None = None
        summary: StrictStr | None = None
    return MoveDbDockerAnswer


def _MetricBatchRequest() -> type[Declared]:
    class MetricBatchRequest(Declared):
        "One target's metric items, run one after another - the metrics app's execution."

        object_name = 'input_metric_batch'
        target: dict[str, Any] | None
        secrets: dict[str, Any] | None = None
        items: list[dict[str, Any]] | None
    return MetricBatchRequest


def _MetricBatchAnswer() -> type[Declared]:
    class MetricBatchAnswer(Declared):
        "What each metric item returned - rows, a script's streams, or its error."

        object_name = 'output_metric_batch'
        target_id: StrictStr | None = None
        items: list[dict[str, Any]] | None = None
    return MetricBatchAnswer


def _CheckCredentialsAnswer() -> type[Declared]:
    class CheckCredentialsAnswer(Declared):
        'How many targets were checked, and each one that does not resolve to a login.'

        object_name = 'output_check_credentials'
        checked: Annotated[StrictInt, Field(ge=0)] | None = None
        problems: list[StrictStr] | None = None
    return CheckCredentialsAnswer


def _RunSqlcmdAnswer() -> type[Declared]:
    class RunSqlcmdAnswer(Declared):
        'How one script ran.'

        object_name = 'output_run_sqlcmd'
        via: StrictStr | None = None
        exit_code: Annotated[StrictInt, Field(ge=0)] | None = None
        stdout: StrictStr | None = None
        stderr: StrictStr | None = None
        timed_out: StrictBool | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
    return RunSqlcmdAnswer


def _BackupChainRequest() -> type[Declared]:
    class BackupChainRequest(Declared):
        'REFUSED since 0.38.0 - the request backup-chain took; it is read and then refused (prepare-staging reads the chain).'

        object_name = 'input_backup_chain'
        db_type: StrictStr | None = None
        source: dict[str, Any] | None = None
        source_dir: StrictStr | None = None
        backup_dir: StrictStr | None = None
        container: StrictStr | None = None
        point_in_time: StrictStr | None = None
    return BackupChainRequest


def _CopyBackupDirRequest() -> type[Declared]:
    class CopyBackupDirRequest(Declared):
        'REFUSED since 0.38.0 - the request copy-backup-dir took; it is read and then refused (prepare-staging, copy-files, finish-staging).'

        object_name = 'input_copy_backup_dir'
        source: dict[str, Any] | None = None
        source_dir: StrictStr | None = None
        target: dict[str, Any] | None = None
        target_dir: StrictStr | None = None
        include: list[StrictStr] | None = None
        window_hours: Annotated[StrictFloat, Field(ge=0)] | None = None
        make_readable: StrictBool | None = None
        open_for_engine: StrictBool | None = None
        copy_mode: Literal['auto', 'tar', 'sftp', ''] | None = None
        space_check: RestoreSpaceCheck | None = None
        staging_marker: StrictStr | None = None
        replace: list[StrictStr] | None = None
        plan_only: StrictBool | None = None
    return CopyBackupDirRequest


def _CatalogCorrectRequest() -> type[Declared]:
    class CatalogCorrectRequest(Declared):
        "One catalogued file's type to correct, with who and why (backup_restore catalog-correct)."

        object_name = 'input_catalog_correct'
        file_id: Annotated[StrictInt, Field(ge=1)]
        column: Literal['file_type'] = None
        was: Literal['FULL', 'DIFF', 'LOG', 'FULL_BASE', 'INCR_BASE', 'MANIFEST', 'WAL', 'RMAN_L0', 'RMAN_L1', 'ARCHIVELOG', 'CONTROLFILE', 'SPFILE', 'EXP_DUMP', 'EXPDP_DUMP', 'CERT']
        value: Literal['FULL', 'DIFF', 'LOG', 'FULL_BASE', 'INCR_BASE', 'MANIFEST', 'WAL', 'RMAN_L0', 'RMAN_L1', 'ARCHIVELOG', 'CONTROLFILE', 'SPFILE', 'EXP_DUMP', 'EXPDP_DUMP', 'CERT']
        reason: Annotated[StrictStr, NOT_BLANK]
        by: Annotated[StrictStr, NOT_BLANK]
        apply: StrictBool = None
    return CatalogCorrectRequest


def _PrepareStagingRequest() -> type[Declared]:
    class PrepareStagingRequest(Declared):
        "A restore's staging folder to make ready for a backup directory's files, and the question of which still have to travel."

        object_name = 'input_prepare_staging'
        source: dict[str, Any] | None = None
        source_dir: StrictStr | None = None
        target: dict[str, Any] | None = None
        target_dir: StrictStr | None = None
        chain: StagingChainRequest | None = None
        include: list[StrictStr] | None = None
        window_hours: Annotated[StrictFloat, Field(ge=0)] | None = None
        make_readable: StrictBool | None = None
        space_check: RestoreSpaceCheck | None = None
        staging_marker: StrictStr | None = None
        replace: list[StrictStr] | None = None
        plan_only: StrictBool | None = None
        incoming: list[dict[str, Any]] | None = None
        dry_run: StrictBool | None = None
    return PrepareStagingRequest


def _StagingChainRequest() -> type[Declared]:
    class StagingChainRequest(Declared):
        "prepare-staging's chain: which source catalog to ask for the backup chain a restore needs (common.cli_backup_copy._chain)."

        object_name = 'input_staging_chain'
        db_type: Annotated[StrictStr, NOT_BLANK]
        backup_dir: StrictStr | None = None
        container: StrictStr | None = None
        oracle_home: StrictStr | None = None
        oracle_sid: StrictStr | None = None
        point_in_time: StrictStr | None = None
        databases: list[StrictStr] | None = None
    return StagingChainRequest


def _FinishStagingRequest() -> type[Declared]:
    class FinishStagingRequest(Declared):
        "The files that just travelled into a staging, to be given their source's times, and the folder to open for the engine."

        object_name = 'input_finish_staging'
        target: dict[str, Any] | None
        target_dir: StrictStr | None
        files: list[dict[str, Any]] | None = None
        open_for_engine: StrictBool | None = None
    return FinishStagingRequest


def _PrepareStagingAnswer() -> type[Declared]:
    class PrepareStagingAnswer(Declared):
        "Which files a restore's staging needs, which still have to travel, and what it holds that the source no longer has."

        object_name = 'output_prepare_staging'
        include: list[StrictStr] | None = None
        narrowed: StrictBool | None = None
        files: list[dict[str, Any]] | None = None
        pending: list[dict[str, Any]] | None = None
        skipped: Annotated[StrictInt, Field(ge=0)] | None = None
        absent_at_source: list[Any] | None = None
        folders_absent_at_source: list[Any] | None = None
        space_check: dict[str, Any] | None = None
        staging: StrictStr = None
        refused: StrictBool = None
        pending_bytes: Annotated[StrictInt, Field(ge=0)] = None
        dry_run: StrictBool = None
    return PrepareStagingAnswer


def _FinishStagingAnswer() -> type[Declared]:
    class FinishStagingAnswer(Declared):
        "How many staged files were given their source's time, and whether the folder was opened."

        object_name = 'output_finish_staging'
        timed: Annotated[StrictInt, Field(ge=0)] | None = None
        not_timed: list[dict[str, Any]] | None = None
        opened_for_engine: StrictBool | None = None
    return FinishStagingAnswer


def _PruneStagedBackupsRequest() -> type[Declared]:
    class PruneStagedBackupsRequest(Declared):
        "REFUSED since 0.38.0 - the request a restore's staging cleanup took; it is read and then refused (backup_restore cleans a staging itself, one verified delete per file)."

        object_name = 'input_prune_staged_backups'
        target: dict[str, Any] | None = None
        target_dir: StrictStr | None = None
        cleanup_retention: Annotated[StrictInt, Field(ge=0)] | None = None
        staging_marker: StrictStr | None = None
    return PruneStagedBackupsRequest


def _RefusedCommandAnswer() -> type[Declared]:
    class RefusedCommandAnswer(Declared):
        'Nothing: the command is refused since 0.38.0 and answers a failure naming what replaces it.'

        object_name = 'output_refused_command'
    return RefusedCommandAnswer


def _RegistrationAnswer() -> type[Declared]:
    class RegistrationAnswer(Declared):
        'A record written by a registrar, and what to run next.'

        object_name = 'output_registration'
        ok: StrictBool | None = None
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        host: StrictStr | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        password_ref: StrictStr | None = None
        password_stored_encrypted: StrictBool | None = None
        cmd_access_written: StrictBool | None = None
        method: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=0)] | None = None
        sql_id: Annotated[StrictInt, Field(ge=0)] | None = None
        sql_code: StrictStr | None = None
        target_no: Annotated[StrictInt, Field(ge=0)] | None = None
        script_type: StrictStr | None = None
        input_type: StrictStr | None = None
        script_path: StrictStr | None = None
        script_abs: StrictStr | None = None
        script_written: StrictStr | None = None
        database_name: StrictStr | None = None
        active: StrictBool | None = None
        manual_only: StrictBool | None = None
        repeat_interval: Annotated[StrictInt, Field(ge=0)] | None = None
        output: Output | None = None
        replaced: StrictBool | None = None
        files_written: list[Any] | None = None
        f_next: list[Any] | None = Field(default=None, alias='next')
        warnings: list[Any] | None = None
    return RegistrationAnswer


def _ConfigEditAnswer() -> type[Declared]:
    class ConfigEditAnswer(Declared):
        'A config record changed in place, field by field.'

        object_name = 'output_config_edit'
        ok: StrictBool | None = None
        app_code: StrictStr | None = None
        server_id: StrictStr | None = None
        scope: StrictStr | None = None
        enabled: StrictBool | None = None
        active: StrictBool | None = None
        metric_code: StrictStr | None = None
        metric_item: StrictStr | None = None
        severity_map: dict[str, Any] | None = None
        changed: StrictBool | None = None
        changes: list[Any] | None = None
        written: StrictBool | None = None
        file: StrictStr | None = None
        warnings: list[Any] | None = None
        message: StrictStr | None = None
        items: list[dict[str, Any]] | None = None
        collector_env: dict[str, Any] | None = None
    return ConfigEditAnswer


def _SecretSetAnswer() -> type[Declared]:
    class SecretSetAnswer(Declared):
        'One secret written into the encrypted store.'

        object_name = 'output_secret_set'
        ref: StrictStr | None = None
        store: StrictStr | None = None
        written: StrictBool | None = None
        plaintext_source: PlaintextSourceAnswer = None
    return SecretSetAnswer


def _SecretRemoveAnswer() -> type[Declared]:
    class SecretRemoveAnswer(Declared):
        'One secret removed from the encrypted store (and the plaintext source).'

        object_name = 'output_secret_remove'
        ref: StrictStr | None = None
        store: StrictStr | None = None
        removed: StrictBool | None = None
        plaintext_removed: StrictBool | None = None
    return SecretRemoveAnswer


def _SealSshKeyAnswer() -> type[Declared]:
    class SealSshKeyAnswer(Declared):
        'One SSH private key sealed: its public half and where its passphrase is (never the value).'

        object_name = 'output_seal_ssh_key'
        key_file: StrictStr | None = None
        passphrase_ref: StrictStr | None = None
        generated: StrictBool | None = None
        public_key: StrictStr | None = None
        fingerprint: StrictStr | None = None
        registry: StrictStr | None = None
        store: StrictStr | None = None
    return SealSshKeyAnswer


def _SealedFileAnswer() -> type[Declared]:
    class SealedFileAnswer(Declared):
        "What sealed-file did: the tree it made, or the file it sealed, opened or checked - paths, SHA-256 and size, never a file's content."

        object_name = 'output_sealed_file'
        action: StrictStr | None = None
        root: StrictStr | None = None
        manifest: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        identity_ref: StrictStr | None = None
        recipient: StrictStr | None = None
        recovery_recipients: list[StrictStr] | None = None
        path: StrictStr | None = None
        sealed_path: StrictStr | None = None
        sha256: StrictStr | None = None
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = None
        recipients: Annotated[StrictInt, Field(ge=1)] | None = None
        out: StrictStr | None = None
        tree: StrictStr | None = None
        files: Annotated[StrictInt, Field(ge=1)] | None = None
        kept_as_is: list[StrictStr] | None = None
        listing_sha256: StrictStr | None = None
        identity_reused: StrictBool | None = None
        sealed: Annotated[StrictInt, Field(ge=0)] | None = None
        already_sealed: Annotated[StrictInt, Field(ge=0)] | None = None
        left: Annotated[StrictInt, Field(ge=0)] | None = None
        proved: Annotated[StrictInt, Field(ge=0)] | None = None
        failed: list[StrictStr] | None = None
        failed_count: Annotated[StrictInt, Field(ge=0)] | None = None
    return SealedFileAnswer


def _EntryRemoveRequest() -> type[Declared]:
    class EntryRemoveRequest(Declared):
        'One record of a data/*.json list to remove, found by its fields; a plan unless apply.'

        object_name = 'input_entry_remove'
        data_dir: StrictStr | None = None
        file: StrictStr | None
        match: dict[str, Any] | None
        apply: StrictBool | None = None
    return EntryRemoveRequest


def _EntryRemoveAnswer() -> type[Declared]:
    class EntryRemoveAnswer(Declared):
        'One record removed - or the plan to - and nothing names it.'

        object_name = 'output_entry_remove'
        command: StrictStr | None = None
        file: StrictStr | None = None
        record: StrictStr | None = None
        pointers: list[Any] | None = None
        applied: StrictBool | None = None
        removed: StrictBool | None = None
        f_list: StrictStr | None = Field(default=None, alias='list')
    return EntryRemoveAnswer


def _CredentialRemoveRequest() -> type[Declared]:
    class CredentialRemoveRequest(Declared):
        'One login of users.json to remove, by its credential_name; a plan unless apply.'

        object_name = 'input_credential_remove'
        data_dir: StrictStr | None = None
        credential_name: StrictStr | None
        server_id: StrictStr | None = None
        apply: StrictBool | None = None
    return CredentialRemoveRequest


def _CredentialRemoveAnswer() -> type[Declared]:
    class CredentialRemoveAnswer(Declared):
        'One login removed - or the plan to - and its group with its last login.'

        object_name = 'output_credential_remove'
        command: StrictStr | None = None
        file: StrictStr | None = None
        record: StrictStr | None = None
        pointers: list[Any] | None = None
        applied: StrictBool | None = None
        removed: StrictBool | None = None
        section: StrictStr | None = None
        server_id: StrictStr | None = None
        group_goes: StrictBool | None = None
        group_removed: StrictBool | None = None
        password_ref: StrictStr | None = None
    return CredentialRemoveAnswer


def _InstanceRemoveRequest() -> type[Declared]:
    class InstanceRemoveRequest(Declared):
        "One server's record of db_instances.json to remove; a plan unless apply."

        object_name = 'input_instance_remove'
        data_dir: StrictStr | None = None
        server_id: StrictStr | None
        apply: StrictBool | None = None
    return InstanceRemoveRequest


def _InstanceRemoveAnswer() -> type[Declared]:
    class InstanceRemoveAnswer(Declared):
        "One server's record removed - or the plan to - and nothing names it."

        object_name = 'output_instance_remove'
        command: StrictStr | None = None
        file: StrictStr | None = None
        record: StrictStr | None = None
        pointers: list[Any] | None = None
        applied: StrictBool | None = None
        removed: StrictBool | None = None
        f_next: StrictStr | None = Field(default=None, alias='next')
    return InstanceRemoveAnswer


def _ReportServerRemoveRequest() -> type[Declared]:
    class ReportServerRemoveRequest(Declared):
        "One server to take off the report's canonical inventory; a plan unless apply."

        object_name = 'input_report_server_remove'
        data_dir: StrictStr | None = None
        server_id: StrictStr | None
        inventory: StrictStr | None = None
        apply: StrictBool | None = None
    return ReportServerRemoveRequest


def _ReportServerRemoveAnswer() -> type[Declared]:
    class ReportServerRemoveAnswer(Declared):
        "One server taken off the report's inventory - or the plan to."

        object_name = 'output_report_server_remove'
        command: StrictStr | None = None
        file: StrictStr | None = None
        record: StrictStr | None = None
        pointers: list[Any] | None = None
        applied: StrictBool | None = None
        removed: StrictBool | None = None
        f_list: StrictStr | None = Field(default=None, alias='list')
        servers_left: Annotated[StrictInt, Field(ge=0)] | None = None
    return ReportServerRemoveAnswer


def _AiKeyAnswer() -> type[Declared]:
    class AiKeyAnswer(Declared):
        "The AI assistant's key stored, and the assistant switched on."

        object_name = 'output_ai_key'
        ref: StrictStr | None = None
        written: StrictBool | None = None
        replaced: StrictBool | None = None
        enabled: StrictBool | None = None
        settings_file: StrictStr | None = None
        store: StrictStr | None = None
        f_next: StrictStr | None = Field(default=None, alias='next')
        warnings: list[StrictStr] | None = None
    return AiKeyAnswer


def _KeyRequestAnswer() -> type[Declared]:
    class KeyRequestAnswer(Declared):
        'The dbabrain key stored: where, whether it replaced one, and what it holds (never the key itself).'

        object_name = 'output_key_request'
        ref: StrictStr | None = None
        store: StrictStr | None = None
        replaced: StrictBool | None = None
        key: dict[str, Any] | None = None
        state: StrictStr | None = None
    return KeyRequestAnswer


def _KeyStatusAnswer() -> type[Declared]:
    class KeyStatusAnswer(Declared):
        "Where this node's dbabrain key stands, whether it may link the node, and dbabrain.dev's answer about the key."

        object_name = 'output_key_status'
        standing: dict[str, Any] | None = None
        online: dict[str, Any] | None = None
        features: dict[str, Any] | None = None
        how_to_get: StrictStr | None = None
    return KeyStatusAnswer


def _RunSqlAnswer() -> type[Declared]:
    class RunSqlAnswer(Declared):
        'What a statement returned, and what it ran against.'

        object_name = 'output_run_sql'
        ok: StrictBool | None = None
        server_id: StrictStr | None = None
        database_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        target_profile: dict[str, Any] | None = None
        tool: dict[str, Any] | None = None
        columns: list[Any] | None = None
        rows: list[Any] | None = None
        row_count: Annotated[StrictInt, Field(ge=0)] | None = None
        affected_rows: Annotated[StrictInt, Field(ge=0)] | None = None
        truncated: StrictBool | None = None
        result_sets: list[Any] | None = None
        result_sets_truncated: StrictBool | None = None
        committed: StrictBool | None = None
        warnings: list[Any] | None = None
        transport: StrictStr | None = None
        via: StrictStr | None = None
        login: StrictStr | None = None
        client: StrictStr | None = None
        db_version: StrictStr = None
    return RunSqlAnswer


def _RunCmdAnswer() -> type[Declared]:
    class RunCmdAnswer(Declared):
        'What one shell command printed on a host.'

        object_name = 'output_run_cmd'
        server_id: StrictStr | None = None
        host: StrictStr | None = None
        host_profile: dict[str, Any] | None = None
        shell: StrictStr | None = None
        shell_dialect: ToolChoiceAnswer | None = None
        method: StrictStr | None = None
        command: StrictStr | None = None
        exit_code: Annotated[StrictInt, Field(ge=0)] | None = None
        stdout: StrictStr | None = None
        stderr: StrictStr | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
        backend: Literal['pypsrp', 'powershell', 'impacket', ''] | None = None
    return RunCmdAnswer


def _TraceSessionAnswer() -> type[Declared]:
    class TraceSessionAnswer(Declared):
        'The sessions holding transactions open on one instance.'

        object_name = 'output_trace_session'
        ok: StrictBool | None = None
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        database_name: StrictStr | None = None
        transaction_count: Annotated[StrictInt, Field(ge=0)] | None = None
        session_count: Annotated[StrictInt, Field(ge=0)] | None = None
        sessions: list[Any] | None = None
    return TraceSessionAnswer


def _DbStatusAnswer() -> type[Declared]:
    class DbStatusAnswer(Declared):
        'Whether an instance, its databases or its schemas answer.'

        object_name = 'output_db_status'
        ok: StrictBool | None = None
        depth: StrictStr | None = None
        db_type: StrictStr | None = None
        server_id: StrictStr | None = None
        instance: dict[str, Any] | None = None
        items: list[Any] | None = None
        checked: Annotated[StrictInt, Field(ge=0)] | None = None
        failed: Annotated[StrictInt, Field(ge=0)] | None = None
    return DbStatusAnswer


def _ProbeHostAnswer() -> type[Declared]:
    class ProbeHostAnswer(Declared):
        'Which management ports a host answers on, and what that says it is.'

        object_name = 'output_probe_host'
        server_id: StrictStr | None = None
        host: StrictStr | None = None
        profile: dict[str, Any] | None = None
        verdict: StrictStr | None = None
        detail: StrictStr | None = None
        management_ports: list[Any] | None = None
        open_ports: list[Any] | None = None
        ports: list[Any] | None = None
    return ProbeHostAnswer


def _TargetListAnswer() -> type[Declared]:
    class TargetListAnswer(Declared):
        'Every target this node can address.'

        object_name = 'output_target_list'
        targets: list[Any] | None = None
    return TargetListAnswer


def _InventorySummaryAnswer() -> type[Declared]:
    class InventorySummaryAnswer(Declared):
        "The estate's inventory, summarised."

        object_name = 'output_inventory_summary'
        inventory: StrictStr = None
        file: StrictStr | None = None
    return InventorySummaryAnswer


def _SelfStatusAnswer() -> type[Declared]:
    class SelfStatusAnswer(Declared):
        'What this node is and what it runs.'

        object_name = 'output_self_status'
        listing: StrictStr | None = None
        version: StrictStr | None = None
        public_version: StrictStr | None = None
        python: StrictStr | None = None
        timezone: StrictStr | None = None
        utc_offset: StrictStr | None = None
        tz_abbreviation: StrictStr | None = None
        distribution: dict[str, Any] | None = None
        runtime: StrictStr | None = None
        os: StrictStr | None = None
        tool_root: StrictStr | None = None
        node_role: StrictStr | None = None
        store: SelfStatusStoreAnswer | None = None
        host: dict[str, Any] | None = None
        web: dict[str, Any] | None = None
        apps: dict[str, Any] | None = None
        cpu: dict[str, Any] | None = None
        memory: dict[str, Any] | None = None
        disk: dict[str, Any] | None = None
        uptime: dict[str, Any] | None = None
        dbabrain_uptime: dict[str, Any] | None = None
        pid: Annotated[StrictInt, Field(ge=0)] | None = None
    return SelfStatusAnswer


def _SelfStatusStoreAnswer() -> type[Declared]:
    class SelfStatusStoreAnswer(Declared):
        'Which runtime store this node is declared on - named, never connected to, never a password (self-status).'

        object_name = 'output_self_status_store'
        backend: Literal['sqlite', 'postgresql']
        host: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
        database: StrictStr | None = None
        f_schema: StrictStr | None = Field(default=None, alias='schema')
        username: StrictStr | None = None
        path: StrictStr | None = None
    return SelfStatusStoreAnswer


def _SecretCheckAnswer() -> type[Declared]:
    class SecretCheckAnswer(Declared):
        'Secret refs proved by using them.'

        object_name = 'output_secret_check'
        ok: StrictBool | None = None
        selected: Annotated[StrictInt, Field(ge=0)] | None = None
        summary: dict[str, Any] | None = None
        results: list[Any] | None = None
        stored: Annotated[StrictInt, Field(ge=0)] = None
        stranded: list[StrictStr] = None
    return SecretCheckAnswer


def _IdentifierScanAnswer() -> type[Declared]:
    class IdentifierScanAnswer(Declared):
        'Where estate identifiers or secret literals appear in a tree.'

        object_name = 'output_identifier_scan'
        root: StrictStr | None = None
        paths: list[Any] | None = None
        identifiers_searched: Annotated[StrictInt, Field(ge=0)] | None = None
        spellings_searched: Annotated[StrictInt, Field(ge=0)] | None = None
        files_scanned: Annotated[StrictInt, Field(ge=0)] | None = None
        files_with_findings: Annotated[StrictInt, Field(ge=0)] | None = None
        hits: Annotated[StrictInt, Field(ge=0)] | None = None
        certain: Annotated[StrictInt, Field(ge=0)] = None
        likely: Annotated[StrictInt, Field(ge=0)] = None
        review: Annotated[StrictInt, Field(ge=0)] = None
        review_only_files: list[Any] | None = None
        unrecognised_addresses: dict[str, Any] = None
        allowed: Annotated[StrictInt, Field(ge=0)] = None
        files: list[Any] | None = None
        refused: StrictBool | None = None
        secrets_searched: Annotated[StrictInt, Field(ge=0)] | None = None
        findings: list[Any] | None = None
        store: StrictStr | None = None
    return IdentifierScanAnswer


def _ExampleLiftAnswer() -> type[Declared]:
    class ExampleLiftAnswer(Declared):
        'A config file copied into an example, with the estate taken out.'

        object_name = 'output_example_lift'
        source: StrictStr | None = None
        destination: StrictStr | None = None
        records: Annotated[StrictInt, Field(ge=0)] | None = None
        referenced_files: Annotated[StrictInt, Field(ge=0)] = None
        blanked: Annotated[StrictInt, Field(ge=0)] = None
        identifier_hits: Annotated[StrictInt, Field(ge=0)] | None = None
        terms: list[Any] | None = None
        written: StrictBool | None = None
        message: StrictStr | None = None
    return ExampleLiftAnswer


def _ShowcaseAnswer() -> type[Declared]:
    class ShowcaseAnswer(Declared):
        'The published pages rebuilt with every estate name replaced.'

        object_name = 'output_showcase'
        source: StrictStr | None = None
        output: StrictStr | None = None
        pages: Annotated[StrictInt, Field(ge=0)] = None
        files: list[Any] | None = None
        terms: Annotated[StrictInt, Field(ge=0)] = None
        days_covered: list[StrictStr] = None
        kept_node_naming: list[StrictStr] = None
        left_as_ordinary_words: list[Any] | None = None
        unmapped_kinds: list[Any] | None = None
        allowed: list[Any] | None = None
        verified: StrictBool | None = None
        findings: list[Any] | None = None
    return ShowcaseAnswer


def _CompareDatabasesAnswer() -> type[Declared]:
    class CompareDatabasesAnswer(Declared):
        'Two databases side by side: rows per table, and the tables only one side has.'

        object_name = 'output_compare_databases'
        engine: StrictStr | None = None
        source: dict[str, Any] | None = None
        destination: dict[str, Any] | None = None
        exact: StrictBool | None = None
        rows_from: StrictStr | None = None
        tables: list[Any] | None = None
        only_in_source: list[Any] | None = None
        only_in_destination: list[Any] | None = None
        same_count: Annotated[StrictInt, Field(ge=0)] | None = None
        differing_count: Annotated[StrictInt, Field(ge=0)] | None = None
    return CompareDatabasesAnswer


def _CopySchemaAnswer() -> type[Declared]:
    class CopySchemaAnswer(Declared):
        'A schema copied from one database into another, or the plan to.'

        object_name = 'output_copy_schema'
        mode: StrictStr | None = None
        plan: dict[str, Any] | None = None
        destination: StrictStr | None = None
        applied: dict[str, Any] | None = None
        verification: dict[str, Any] | None = None
        message: StrictStr | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
    return CopySchemaAnswer


def _AuthorizeRequest() -> type[Declared]:
    class AuthorizeRequest(Declared):
        'A confirmation asked for on its own, for a caller that does the work itself.'

        object_name = 'input_authorize'
        operation: StrictStr | None
        target_id: StrictStr | None = None
        target_label: StrictStr | None = None
        effects: list[Any] | None = None
        confirm: StrictBool | Literal['yes'] | None = None
        confirm_target: StrictStr | None = None
        assume_yes: StrictBool | None = None
        authorized_by: dict[str, Any] | None = None
        reason: StrictStr | None = None
        rules: dict[str, Any] | None = None
    return AuthorizeRequest


def _AskRequest() -> type[Declared]:
    class AskRequest(Declared):
        'One question for the controlling terminal, and the answers it takes.'

        object_name = 'input_ask'
        prompt: StrictStr | None
        choices: list[Any] | None = None
        tries: Annotated[StrictInt, Field(ge=1)] | None = None
        deadline_seconds: Annotated[StrictFloat, Field(ge=0)] | None = None
        answer: StrictStr | None = None
    return AskRequest


def _HostOperationRequest() -> type[Declared]:
    class HostOperationRequest(Declared):
        'A gated action on a host: facts, a service, a restart, its OS updates.'

        object_name = 'input_host_operation'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        access: dict[str, Any] | None = None
        platform: StrictStr | None = None
        action: StrictStr | None = None
        services: list[Any] | None = None
        wait: StrictBool | None = None
        window: dict[str, Any] | None = None
        ignore_window: StrictBool | None = None
        overrides: list[Any] | None = None
        evidence: StrictStr | None = None
        sudo: StrictBool | None = None
        dry_run: StrictBool | None = None
        confirm: StrictBool | Literal['yes'] | None = None
        assume_yes: StrictBool | None = None
        authorized_by: dict[str, Any] | None = None
        reason: StrictStr | None = None
        policy: dict[str, Any] | None = None
        rules: dict[str, Any] | None = None
        operation: StrictStr | None = None
        restart: StrictBool | None = None
        confirm_target: StrictStr | None = None
    return HostOperationRequest


def _SqlserverEmergencyRequest() -> type[Declared]:
    class SqlserverEmergencyRequest(Declared):
        'A break-glass action: shrink a SQL Server log, kill a session (SQL Server, PostgreSQL, Oracle, MySQL), start or disable a job.'

        object_name = 'input_sqlserver_emergency'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        sql_access: dict[str, Any] | None = None
        database_name: StrictStr | None = None
        size_mb: Annotated[StrictFloat, Field(ge=0)] | None = None
        session_id: Annotated[StrictInt, Field(ge=1)] | None = None
        spid: Annotated[StrictInt, Field(ge=0)] | None = None
        report_rollback: StrictBool | None = None
        job_name: StrictStr | None = None
        override: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        dry_run: StrictBool | None = None
        confirm: StrictBool | Literal['yes'] | None = None
        assume_yes: StrictBool | None = None
        authorized_by: dict[str, Any] | None = None
        reason: StrictStr | None = None
        connection: dict[str, Any] | None = None
        rules: dict[str, Any] | None = None
        confirm_target: StrictStr | None = None
    return SqlserverEmergencyRequest


def _SqlserverPatchRequest() -> type[Declared]:
    class SqlserverPatchRequest(Declared):
        'A cumulative update checked, applied or verified on one instance.'

        object_name = 'input_sqlserver_patch'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        credential_name: StrictStr | None = None
        instance_name: StrictStr | None = None
        kb: StrictStr | None = None
        installer: StrictStr | None = None
        installer_sha256: StrictStr | None = None
        skip_hash: StrictBool | None = None
        expected_build: StrictStr | None = None
        registry_key: StrictStr | None = None
        setup_account: StrictStr | None = None
        window: dict[str, Any] | None = None
        ignore_window: StrictBool | None = None
        dry_run: StrictBool | None = None
        confirm: StrictBool | Literal['yes'] | None = None
        assume_yes: StrictBool | None = None
        authorized_by: dict[str, Any] | None = None
        reason: StrictStr | None = None
        connection: dict[str, Any] | None = None
        access: dict[str, Any] | None = None
        policy: dict[str, Any] | None = None
        rules: dict[str, Any] | None = None
        confirm_target: StrictStr | None = None
    return SqlserverPatchRequest


def _SqlserverInstanceRequest() -> type[Declared]:
    class SqlserverInstanceRequest(Declared):
        "An instance's server-level metadata exported, replayed or verified."

        object_name = 'input_sqlserver_instance'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        credential_name: StrictStr | None = None
        output_dir: StrictStr | None = None
        bundle_dir: StrictStr | None = None
        include: list[Any] | None = None
        phase: StrictStr | None = None
        overrides: dict[str, Any] | None = None
        secret_prefix: StrictStr | None = None
        on_missing_secret: StrictStr | None = None
        on_unsupported: StrictStr | None = None
        dry_run: StrictBool | None = None
        confirm: StrictBool | Literal['yes'] | None = None
        assume_yes: StrictBool | None = None
        authorized_by: dict[str, Any] | None = None
        reason: StrictStr | None = None
        connection: dict[str, Any] | None = None
        policy: dict[str, Any] | None = None
        secrets: dict[str, Any] | None = None
        rules: dict[str, Any] | None = None
        confirm_target: StrictStr | None = None
    return SqlserverInstanceRequest


def _FileTransferRequest() -> type[Declared]:
    class FileTransferRequest(Declared):
        "A file fetched, sent, packed or relayed over the host's own access."

        object_name = 'input_file_transfer'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        access: dict[str, Any] | None = None
        remote_path: StrictStr | None = None
        local_path: StrictStr | None = None
        overwrite: StrictBool | None = None
        make_dirs: StrictBool | None = None
        files: list[Any] | None = None
        folder: StrictStr | None = None
        include: list[Any] | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        archive_path: StrictStr | None = None
        checksum_files: StrictBool | None = None
        source: dict[str, Any] | None = None
        destination: dict[str, Any] | None = None
    return FileTransferRequest


def _BackupPackRequest() -> type[Declared]:
    class BackupPackRequest(Declared):
        'A backup folder packed, or one file pulled or pushed, with checksums.'

        object_name = 'input_backup_pack'
        host: dict[str, Any] | None = None
        folder: StrictStr | None = None
        files: list[Any] | None = None
        archive_path: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        remote_path: StrictStr | None = None
        local_path: StrictStr | None = None
        sha256: StrictStr | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
    return BackupPackRequest


def _BuildDigestRequest() -> type[Declared]:
    class BuildDigestRequest(Declared):
        'Which tree to measure as a build; {} measures the package the command runs from.'

        object_name = 'input_build_digest'
        package_dir: Annotated[StrictStr, NOT_BLANK] | None = None
        with_files: StrictBool | None = None
    return BuildDigestRequest


def _FileChecksumRequest() -> type[Declared]:
    class FileChecksumRequest(Declared):
        'Files hashed on the host that holds them.'

        object_name = 'input_file_checksum'
        paths: list[StrictStr] | None = None
        algorithm: StrictStr | None = None
        host: dict[str, Any] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)]
        folder: StrictStr | None = None
        include: list[StrictStr] | None = None
        container: StrictStr | None = None
        max_files: Annotated[StrictInt, Field(ge=1)] | None = None
    return FileChecksumRequest


def _CopyFilesRequest() -> type[Declared]:
    class CopyFilesRequest(Declared):
        'Named files copied from one host to another, removing nothing - a repository copy.'

        object_name = 'input_copy_files'
        files: list[dict[str, Any]] | None = None
        overwrite: StrictBool
        source: dict[str, Any] | None = None
        source_share: dict[str, Any] | None = None
        target: dict[str, Any] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)]
        stall_seconds: Annotated[StrictInt, Field(ge=10)]
        transfer: Literal['cat', 'sftp']
        encrypt: dict[str, Any] | None = None
    return CopyFilesRequest


def _BackupStopRequest() -> type[Declared]:
    class BackupStopRequest(Declared):
        'One running backup to stop on its host: its process tree first, then its sessions.'

        object_name = 'input_backup_stop'
        run_tag: StrictStr | None
        db_type: StrictStr | None
        host: dict[str, Any] | None = None
        env: dict[str, Any] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10, le=3600)]
    return BackupStopRequest


def _BackupFilesRequest() -> type[Declared]:
    class BackupFilesRequest(Declared):
        'Which backup files a directory holds, or which a retention rule would remove.'

        object_name = 'input_backup_files'
        db_type: StrictStr | None
        host: dict[str, Any] | None = None
        target: dict[str, Any] | None = None
        path: StrictStr | None
        database_name: StrictStr | None = None
        kinds: list[Any] | None = None
        latest: StrictBool | None = None
        after: StrictStr | None = None
        before: StrictStr | None = None
        mode: StrictStr | None = None
        cleanup_retention: Annotated[StrictInt, Field(ge=0)] | None = None
        delete: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        wal_segments: StrictBool | None = None
    return BackupFilesRequest


def _FileDeleteRequest() -> type[Declared]:
    class FileDeleteRequest(Declared):
        'ONE stray file to delete by force, inside a named folder (delete-files is refused).'

        object_name = 'input_file_delete'
        host: dict[str, Any] | None = None
        path: StrictStr | None = None
        paths: list[Any] | None = None
        must_be_under: StrictStr | None
        force: StrictBool | None = None
        dry_run: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
    return FileDeleteRequest


def _FolderDeleteEmptyRequest() -> type[Declared]:
    class FolderDeleteEmptyRequest(Declared):
        'ONE folder deleted only when it holds nothing at all - hidden entries count (0.37.0).'

        object_name = 'input_folder_delete_empty'
        host: dict[str, Any] | None = None
        path: Annotated[StrictStr, NOT_BLANK]
        must_be_under: Annotated[StrictStr, NOT_BLANK]
        dry_run: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
    return FolderDeleteEmptyRequest


def _FoldersDeleteEmptyRequest() -> type[Declared]:
    class FoldersDeleteEmptyRequest(Declared):
        'A list of empty folders, each deleted as delete-empty-folder deletes one, in the order given (deepest first); the first not deleted stops the list (0.37.0).'

        object_name = 'input_folders_delete_empty'
        host: dict[str, Any] | None = None
        folders: list[Any]
        dry_run: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
    return FoldersDeleteEmptyRequest


def _ReadFileRequest() -> type[Declared]:
    class ReadFileRequest(Declared):
        'ONE small file read on its host, its bytes proven by size and sha256 (0.37.0).'

        object_name = 'input_read_file'
        host: dict[str, Any] | None = None
        path: Annotated[StrictStr, NOT_BLANK]
        max_bytes: Annotated[StrictInt, Field(ge=1)] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10)] | None = None
    return ReadFileRequest


def _FileEncryptRequest() -> type[Declared]:
    class FileEncryptRequest(Declared):
        "ONE file encrypted with age where it lies on the repository, for a key's public half only (0.37.0)."

        object_name = 'input_file_encrypt'
        host: dict[str, Any] | None
        path: Annotated[StrictStr, NOT_BLANK]
        file_name: Annotated[StrictStr, NOT_BLANK]
        size_bytes: Annotated[StrictInt, Field(ge=0)]
        sha256: Annotated[StrictStr, NOT_BLANK]
        must_be_under: Annotated[StrictStr, NOT_BLANK]
        recipients: list[StrictStr]
        key_id: Annotated[StrictInt, Field(ge=1)]
        key_expires_at: Annotated[StrictStr, NOT_BLANK]
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
    return FileEncryptRequest


def _FileVerifyEncryptedRequest() -> type[Declared]:
    class FileVerifyEncryptedRequest(Declared):
        "ONE .age file streamed back and decrypted on the way, held to the plain file's facts (0.37.0)."

        object_name = 'input_file_verify_encrypted'
        host: dict[str, Any] | None
        path: Annotated[StrictStr, NOT_BLANK]
        size_bytes: Annotated[StrictInt, Field(ge=0)]
        sha256: Annotated[StrictStr, NOT_BLANK]
        plain_size_bytes: Annotated[StrictInt, Field(ge=0)]
        plain_sha256: Annotated[StrictStr, NOT_BLANK]
        identity: Annotated[StrictStr, NOT_BLANK]
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
        transfer: Literal['cat', 'sftp']
    return FileVerifyEncryptedRequest


def _FileFetchDecryptedRequest() -> type[Declared]:
    class FileFetchDecryptedRequest(Declared):
        'ONE .age file back from the repository to a restore target, decrypted and proven on the way (0.37.0).'

        object_name = 'input_file_fetch_decrypted'
        source: dict[str, Any] | None
        path: Annotated[StrictStr, NOT_BLANK]
        size_bytes: Annotated[StrictInt, Field(ge=0)]
        sha256: Annotated[StrictStr, NOT_BLANK]
        target: dict[str, Any] | None
        target_path: Annotated[StrictStr, NOT_BLANK]
        file_name: Annotated[StrictStr, NOT_BLANK]
        plain_size_bytes: Annotated[StrictInt, Field(ge=0)]
        plain_sha256: Annotated[StrictStr, NOT_BLANK]
        identity: Annotated[StrictStr, NOT_BLANK]
        transfer: Literal['cat', 'sftp']
        overwrite: StrictBool
        stall_seconds: Annotated[StrictInt, Field(ge=10)]
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
    return FileFetchDecryptedRequest


def _FileDecryptOnHostRequest() -> type[Declared]:
    class FileDecryptOnHostRequest(Declared):
        'ONE .age file decrypted where it lies, on the same host - the identity on stdin, both fact sets held (0.37.0).'

        object_name = 'input_file_decrypt_on_host'
        host: dict[str, Any]
        path: Annotated[StrictStr, NOT_BLANK]
        size_bytes: Annotated[StrictInt, Field(ge=0)]
        sha256: Annotated[StrictStr, NOT_BLANK]
        target_path: Annotated[StrictStr, NOT_BLANK]
        file_name: Annotated[StrictStr, NOT_BLANK]
        plain_size_bytes: Annotated[StrictInt, Field(ge=0)]
        plain_sha256: Annotated[StrictStr, NOT_BLANK]
        identity: Annotated[StrictStr, NOT_BLANK]
        overwrite: StrictBool
        must_be_under: Annotated[StrictStr, NOT_BLANK]
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
    return FileDecryptOnHostRequest


def _FileDeleteVerifiedRequest() -> type[Declared]:
    class FileDeleteVerifiedRequest(Declared):
        'ONE file deleted only when its name, path, bytes and sha256 are all true on the host (0.37.0).'

        object_name = 'input_file_delete_verified'
        host: dict[str, Any] | None = None
        path: Annotated[StrictStr, NOT_BLANK]
        file_name: Annotated[StrictStr, NOT_BLANK]
        size_bytes: Annotated[StrictInt, Field(ge=0)]
        sha256: Annotated[StrictStr, NOT_BLANK]
        must_be_under: Annotated[StrictStr, NOT_BLANK]
        dry_run: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
    return FileDeleteVerifiedRequest


def _FilesDeleteVerifiedRequest() -> type[Declared]:
    class FilesDeleteVerifiedRequest(Declared):
        'A list of files, each deleted as delete-verified-file deletes one - its own facts, its own script, over one connection; the first not deleted stops the list (0.37.0).'

        object_name = 'input_files_delete_verified'
        host: dict[str, Any] | None = None
        files: list[Any]
        dry_run: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
    return FilesDeleteVerifiedRequest


def _CatalogRequest() -> type[Declared]:
    class CatalogRequest(Declared):
        "One instance's databases, schemas or jobs listed."

        object_name = 'input_catalog'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        credential_name: StrictStr | None = None
        sql_access: dict[str, Any] | None = None
        secrets: dict[str, Any] | None = None
        database_name: StrictStr | None = None
        include_system: StrictBool | None = None
        enabled_only: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        key: StrictStr | None = None
        key_base64: StrictStr | None = None
        connection: dict[str, Any] | None = None
    return CatalogRequest


def _TableLoadRequest() -> type[Declared]:
    class TableLoadRequest(Declared):
        'A spreadsheet or CSV loaded into a new table.'

        object_name = 'input_table_load'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        credential_name: StrictStr | None = None
        sql_access: dict[str, Any] | None = None
        database_name: StrictStr | None = None
        f_schema: StrictStr | None = Field(default=None, alias='schema')
        table_name: StrictStr | None = None
        file_path: StrictStr | None = None
        file_base64: StrictStr | None = None
        delimiter: StrictStr | None = None
        if_exists: StrictStr | None = None
        load_rows: StrictBool | None = None
        max_rows: Annotated[StrictInt, Field(ge=0)] | None = None
        text_length: Annotated[StrictInt, Field(ge=0)] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        connection: dict[str, Any] | None = None
    return TableLoadRequest


def _DescribeObjectRequest() -> type[Declared]:
    class DescribeObjectRequest(Declared):
        'Which object, or which field of it, to describe.'

        object_name = 'input_describe_object'
        f_object: StrictStr | None = Field(default=None, alias='object')
        field: StrictStr | None = None
    return DescribeObjectRequest


def _DueCheckRequest() -> type[Declared]:
    class DueCheckRequest(Declared):
        'A schedule and its last run, asked whether it is due.'

        object_name = 'input_due_check'
        time_window: dict[str, Any] | None = None
        row: dict[str, Any] | None = None
        last_run: StrictStr | None = None
        last_status: StrictStr | None = None
        now: StrictStr | None = None
        local_now: StrictStr | None = None
        retry_default: Annotated[StrictInt, Field(ge=0)] | None = None
        timeout_default: Annotated[StrictInt, Field(ge=0)] | None = None
        default_repeat: Annotated[StrictInt, Field(ge=0)] | None = None
    return DueCheckRequest


def _ConfigCheckRequest() -> type[Declared]:
    class ConfigCheckRequest(Declared):
        'Which data/ folder to check - against the reference, or for logins that resolve.'

        object_name = 'input_config_check'
        data_dir: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
    return ConfigCheckRequest


def _ConfigMigrationRequest() -> type[Declared]:
    class ConfigMigrationRequest(Declared):
        "Which folder to move to this version's shapes, and whether to write."

        object_name = 'input_config_migration'
        data_dir: StrictStr | None = None
        dry_run: StrictBool | None = None
        file: StrictStr | None = None
        steps: list[Any] | None = None
    return ConfigMigrationRequest


def _RestoreStepRequest() -> type[Declared]:
    class RestoreStepRequest(Declared):
        'One restore step on one engine.'

        object_name = 'input_restore_step'
        db_type: StrictStr | None
        target: dict[str, Any] | None = None
        sqlcmd: dict[str, Any] | None = None
        backup_path: StrictStr | None = None
        backup_paths: list[Any] | None = None
        database_name: StrictStr | None = None
        move: dict[str, Any] | None = None
        move_files: dict[str, Any] | None = None
        relocate: dict[str, Any] | None = None
        replace: StrictBool | None = None
        overwrite_existing: StrictBool = None
        stats: Annotated[StrictInt, Field(ge=0)] | None = None
        with_recovery: StrictBool | None = None
        stopat: StrictStr | None = None
        host: dict[str, Any] | None = None
        backup_location: StrictStr | None = None
        encryption_password: StrictStr | None = None
        mode: StrictStr | None = None
        oracle_sid: StrictStr | None = None
        oracle_home: StrictStr | None = None
        bin_dir: StrictStr | None = None
        data_dir: StrictStr | None = None
        run_as: StrictStr | None = None
        staging_dir: StrictStr | None = None
        wal_dir: StrictStr | None = None
        dry_run: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        recovery_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        port: Annotated[StrictInt, Field(ge=0)] | None = None
        pdb: StrictStr | None = None
        schemas: list[Any] | None = None
        into: list[Any] | None = None
        nls_lang: StrictStr | None = None
        imp_params: list[Any] | None = None
        default_tablespace: StrictStr | None = None
        length_semantics: StrictStr | None = None
    return RestoreStepRequest


def _RemoteTargetRequest() -> type[Declared]:
    class RemoteTargetRequest(Declared):
        'A host a restore step reaches, given inline.'

        object_name = 'input_remote_target'
        host: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=0)] | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        key_file: StrictStr | None = None
        runtime: StrictStr | None = None
        container: StrictStr | None = None
        sudo: StrictBool | None = None
    return RemoteTargetRequest


def _RestoreKeyRequest() -> type[Declared]:
    class RestoreKeyRequest(Declared):
        'A backup-encryption certificate to import (SQL Server) or a TDE keystore to place and open (Oracle).'

        object_name = 'input_restore_key'
        target: dict[str, Any] | None = None
        sqlcmd: dict[str, Any] | None = None
        certificate_name: StrictStr | None = None
        cer_path: StrictStr | None = None
        pvk_path: StrictStr | None = None
        password: StrictStr | None = None
        dry_run: StrictBool | None = None
        db_type: StrictStr | None = None
        host: dict[str, Any] | None = None
        oracle_sid: StrictStr | None = None
        keystore_dir: StrictStr | None = None
        keystore_password: StrictStr | None = None
        wallet_root: StrictStr | None = None
        restart: StrictBool | None = None
        auto_login: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
    return RestoreKeyRequest


def _RestoreMetadataRequest() -> type[Declared]:
    class RestoreMetadataRequest(Declared):
        'Server-level metadata files to replay after a restore.'

        object_name = 'input_restore_metadata'
        target: dict[str, Any] | None = None
        host: dict[str, Any] | None = None
        files: list[Any] | None = None
        dry_run: StrictBool | None = None
    return RestoreMetadataRequest


def _VerifyRestoreRequest() -> type[Declared]:
    class VerifyRestoreRequest(Declared):
        'Which restored databases to ask about, and where.'

        object_name = 'input_verify_restore'
        db_type: StrictStr | None
        target: dict[str, Any] | None = None
        host: dict[str, Any] | None = None
        port: Annotated[StrictInt, Field(ge=0)] | None = None
        username: StrictStr | None = None
        database_names: list[Any] | None = None
        database_name: StrictStr | None = None
        oracle_sid: StrictStr | None = None
        oracle_home: StrictStr | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        consistency: StrictBool | None = None
        consistency_timeout_seconds: Annotated[StrictInt, Field(ge=60, le=86400)] | None = None
        consistency_jobs: Annotated[StrictInt, Field(ge=1, le=16)] | None = None
    return VerifyRestoreRequest


def _BackupDatabaseRequest() -> type[Declared]:
    class BackupDatabaseRequest(Declared):
        'One backup run on a host.'

        object_name = 'input_backup_database'
        db_type: StrictStr | None
        host: dict[str, Any] | None = None
        label: StrictStr | None = None
        level: StrictStr | None = None
        script: StrictStr | None = None
        script_path: StrictStr | None = None
        env: dict[str, Any] | None = None
        server_metadata: dict[str, Any] | None = None
        timeout: Annotated[StrictInt, Field(ge=0)] | None = None
        hash_timeout_seconds: Annotated[StrictInt, Field(ge=10, le=86400)]
        dry_run: StrictBool | None = None
    return BackupDatabaseRequest


def _CreateDbDockerRequest() -> type[Declared]:
    class CreateDbDockerRequest(Declared):
        'One lab database Docker instance to build.'

        object_name = 'input_create_db_docker'
        name: StrictStr | None
        engine: StrictStr | None
        version: StrictStr | None
        mode: StrictStr | None = None
        replicas: Annotated[StrictInt, Field(ge=0)] | None = None
        host_port: Annotated[StrictInt, Field(ge=0)] | None = None
        password_ref: StrictStr | None = None
        password: StrictStr | None = None
        backup_mount: StrictStr | None = None
        network_subnet: StrictStr | None = None
        data_host_dir: Annotated[StrictStr, NOT_BLANK] | None = None
        run_as: Annotated[StrictStr, NOT_BLANK] | None = None
        timezone: Annotated[StrictStr, NOT_BLANK] | None = None
        containers_dir: StrictStr | None
        worker_host: StrictStr | None = None
        remote: dict[str, Any] | None = None
        install_docker: StrictBool | None = None
        sudo_password: StrictStr | None = None
        health_timeout: Annotated[StrictInt, Field(ge=0)] | None = None
        force: StrictBool | None = None
        dry_run: StrictBool | None = None
    return CreateDbDockerRequest


def _MoveDbDockerRequest() -> type[Declared]:
    class MoveDbDockerRequest(Declared):
        'One lab database Docker instance to move, data included.'

        object_name = 'input_move_db_docker'
        name: StrictStr | None
        engine: StrictStr | None
        source: dict[str, Any] | None
        destination: dict[str, Any] | None
        containers_dir: StrictStr | None
        dest_containers_dir: StrictStr | None = None
        stage_dir: StrictStr | None = None
        include_volumes: StrictBool | None = None
        commit_container: StrictBool | None = None
        stop_source: StrictBool | None = None
        keep_stage: StrictBool | None = None
        force: StrictBool | None = None
        health_timeout: Annotated[StrictInt, Field(ge=0)] | None = None
        dry_run: StrictBool | None = None
    return MoveDbDockerRequest


def _RunSqlcmdRequest() -> type[Declared]:
    class RunSqlcmdRequest(Declared):
        'One script, the engine whose client runs it, and where to run it.'

        object_name = 'input_run_sqlcmd'
        sql: StrictStr | None
        instance: StrictStr | None = None
        sqlcmd_path: StrictStr | None = None
        container: StrictStr | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        login_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        query_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        via: StrictStr | None = None
        host: dict[str, Any] | None = None
        db_type: StrictStr | None = None
        database_name: StrictStr | None = None
        client_path: StrictStr | None = None
        role: StrictStr | None = None
    return RunSqlcmdRequest


def _SmbRequest() -> type[Declared]:
    class SmbRequest(Declared):
        'A Windows share and the login to it - what to list, fetch, delete, or store the login for.'

        object_name = 'input_smb'
        host: StrictStr | None = None
        share: StrictStr | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        domain: StrictStr | None = None
        backend: StrictStr | None = None
        min_protocol: StrictStr | None = None
        io_timeout_seconds: Annotated[StrictInt, Field(ge=5, le=3600)] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        path: StrictStr | None = None
        recurse: StrictBool | None = None
        suffixes: list[Any] | None = None
        remote_path: StrictStr | None = None
        local_path: StrictStr | None = None
        paths: list[Any] | None = None
        force: StrictBool | None = None
        target: StrictStr | None = None
    return SmbRequest


def _SmbListAnswer() -> type[Declared]:
    class SmbListAnswer(Declared):
        'The files under one folder of a share.'

        object_name = 'output_smb_list'
        backend: StrictStr | None = None
        host: StrictStr | None = None
        share: StrictStr | None = None
        path: StrictStr | None = None
        files: list[Any] | None = None
        count: Annotated[StrictInt, Field(ge=0)] | None = None
    return SmbListAnswer


def _SmbGetAnswer() -> type[Declared]:
    class SmbGetAnswer(Declared):
        'One file fetched from a share.'

        object_name = 'output_smb_get'
        backend: StrictStr | None = None
        remote_path: StrictStr | None = None
        local_path: StrictStr | None = None
        f_bytes: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, alias='bytes')
        exit_code: Annotated[StrictInt, Field(ge=0)] | None = None
        detail: StrictStr | None = None
    return SmbGetAnswer


def _SmbDeleteAnswer() -> type[Declared]:
    class SmbDeleteAnswer(Declared):
        'Named files deleted on a share.'

        object_name = 'output_smb_delete'
        backend: StrictStr | None = None
        host: StrictStr | None = None
        share: StrictStr | None = None
        results: list[Any] | None = None
        deleted: Annotated[StrictInt, Field(ge=0)] | None = None
        failed: Annotated[StrictInt, Field(ge=0)] | None = None
    return SmbDeleteAnswer


def _SmbCredentialAnswer() -> type[Declared]:
    class SmbCredentialAnswer(Declared):
        'A share login stored for Windows.'

        object_name = 'output_smb_credential'
        registered: StrictBool | None = None
        target: StrictStr | None = None
        reason: StrictStr | None = None
    return SmbCredentialAnswer


def _InstanceAddRequest() -> type[Declared]:
    class InstanceAddRequest(MODELS['db_instance']):  # type: ignore[misc]
        'An instance to register, with its login.'

        object_name = 'input_instance_add'
        server_id: StrictStr | None
        db_type: StrictStr | None
        ip: StrictStr | None
        site: Annotated[StrictStr, NOT_BLANK]
        environment: Annotated[StrictStr, NOT_BLANK]
        port: Annotated[StrictInt, Field(ge=0)] | None = None
        service_name: StrictStr | None = None
        database_name: StrictStr | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        password_ref: StrictStr | None = None
        credential_name: StrictStr | None = None
        role: StrictStr | None = None
        replace: StrictBool | None = None
        active: StrictBool | None = None
        keep_default: StrictBool | None = None
        instance_name: StrictStr | None = None
        sid: StrictStr | None = None
        major_version: Annotated[StrictInt, Field(ge=1)] | None = None
        server_name: StrictStr | None = None
        os: StrictStr | None = None
        platform: Literal['windows', 'linux', ''] | None = None
        owner: StrictStr | None = None
        oracle_home: StrictStr | None = None
        pg_bin_dir: StrictStr | None = None
        pg_data_dir: StrictStr | None = None
        container_name: StrictStr | None = None
        note: StrictStr | None = None
    return InstanceAddRequest


def _RemoteCredentialAddRequest() -> type[Declared]:
    class RemoteCredentialAddRequest(Declared):
        'An OS login to register, and the cmd_access that names it.'

        object_name = 'input_remote_credential_add'
        server_id: StrictStr | None
        host: StrictStr | None = None
        server_description: StrictStr | None = None
        username: StrictStr | None
        password: StrictStr | None = None
        password_ref: StrictStr | None = None
        auth_type: StrictStr | None = None
        key_file: StrictStr | None = None
        credential_name: StrictStr | None = None
        role: StrictStr | None = None
        account_owner: StrictStr | None = None
        note: StrictStr | None = None
        method: StrictStr | None = None
        platform: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=0)] | None = None
        shell: StrictStr | None = None
        ssl: StrictBool | None = None
        enabled: StrictBool | None = None
        replace: StrictBool | None = None
    return RemoteCredentialAddRequest


def _SqlCommandAddRequest() -> type[Declared]:
    class SqlCommandAddRequest(Declared):
        "A SQL task's WHAT: its name and its script."

        object_name = 'input_sql_command_add'
        display_name: StrictStr | None
        db_type: StrictStr | None
        sql_id: Annotated[StrictInt, Field(ge=0)] | None = None
        sql_code: StrictStr | None = None
        script_type: StrictStr | None = None
        script_path: StrictStr | None = None
        script_paths: list[Any] | None = None
        final_script_paths: list[Any] | None = None
        sql_text: StrictStr | None = None
        version_from: StrictStr | None = None
        version_to: StrictStr | None = None
        parameters: list[Any] | None = None
        autocommit: StrictBool | None = None
        progress_per_file: StrictBool | None = None
        input_type: StrictStr | None = None
        f_input: dict[str, Any] | None = Field(default=None, alias='input')
        active: StrictBool | None = None
        note: StrictStr | None = None
        replace: StrictBool | None = None
    return SqlCommandAddRequest


def _SqlTargetAddRequest() -> type[Declared]:
    class SqlTargetAddRequest(Declared):
        "A SQL task's WHERE and WHEN."

        object_name = 'input_sql_target_add'
        sql_id: Annotated[StrictInt, Field(ge=0)] | None
        server_id: StrictStr | None
        target_no: Annotated[StrictInt, Field(ge=0)] | None = None
        instance_name: StrictStr | None = None
        service_name: StrictStr | None = None
        database_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        sql_access: dict[str, Any] | None = None
        time_window: dict[str, Any] | None = None
        manual_only: StrictBool | None = None
        notify: dict[str, Any] | None = None
        logging_on_run: StrictBool | None = None
        alert_on_error: StrictBool | None = None
        logging_chat: StrictStr | None = None
        logging_chat_id: StrictStr | None = None
        error_chat: StrictStr | None = None
        error_chat_id: StrictStr | None = None
        output: dict[str, Any] | None = None
        output_chat: StrictStr | None = None
        output_chat_id: StrictStr | None = None
        output_max_rows: Annotated[StrictInt, Field(ge=0)] | None = None
        active: StrictBool | None = None
        note: StrictStr | None = None
        replace: StrictBool | None = None
    return SqlTargetAddRequest


def _AddSqlRequest() -> type[Declared]:
    class AddSqlRequest(Declared):
        'A single-script SQL task and its target in one call (the older add-sql).'

        object_name = 'input_add_sql'
        db_type: StrictStr | None
        server_id: StrictStr | None
        display_name: StrictStr | None
        sql_text: StrictStr | None = None
        sql_file: StrictStr | None = None
        instance_name: StrictStr | None = None
        service_name: StrictStr | None = None
        database_name: StrictStr | None = None
        credential_name: StrictStr | None = None
        from_day: Annotated[StrictInt, Field(ge=0)] | None = None
        to_day: Annotated[StrictInt, Field(ge=0)] | None = None
        from_hour: Annotated[StrictInt, Field(ge=0)] | None = None
        to_hour: Annotated[StrictInt, Field(ge=0)] | None = None
        repeat_interval: Annotated[StrictInt, Field(ge=0)] | None = None
        timeout: Annotated[StrictInt, Field(ge=0)] | None = None
        inactive: StrictBool | None = None
        manual_only: StrictBool | None = None
        output: StrictStr | None = None
        output_chat: StrictStr | None = None
        notify_chat: StrictStr | None = None
        logging_chat: StrictStr | None = None
        error_chat: StrictStr | None = None
        logging_chat_id: StrictStr | None = None
        error_chat_id: StrictStr | None = None
        logging_on_run: StrictBool | None = None
        alert_on_error: StrictBool | None = None
        data_dir: StrictStr | None = None
    return AddSqlRequest


def _MetricToggleRequest() -> type[Declared]:
    class MetricToggleRequest(Declared):
        'A metric, a collector type or all of them switched on or off for one instance.'

        object_name = 'input_metric_toggle'
        server_id: StrictStr | None
        scope: StrictStr | None
        state: StrictStr | None
        reason: StrictStr | None = None
        data_dir: StrictStr | None = None
    return MetricToggleRequest


def _MetricSeverityRequest() -> type[Declared]:
    class MetricSeverityRequest(Declared):
        "How one metric's statuses are remapped for one instance - or a list of such remaps, written together."

        object_name = 'input_metric_severity'
        server_id: StrictStr | None = None
        metric_code: StrictStr | None = None
        metric_item: StrictStr | None = None
        severity_map: dict[str, Any] | None = None
        note: StrictStr | None = None
        items: list[dict[str, Any]] | None = None
        data_dir: StrictStr | None = None
    return MetricSeverityRequest


def _InstanceActiveRequest() -> type[Declared]:
    class InstanceActiveRequest(Declared):
        'One instance switched on or off for every app - its active flag.'

        object_name = 'input_instance_active'
        server_id: Annotated[StrictStr, NOT_BLANK]
        active: StrictBool
        data_dir: StrictStr | None = None
    return InstanceActiveRequest


def _MetricEnvRequest() -> type[Declared]:
    class MetricEnvRequest(Declared):
        'The inputs a collector script reads from one instance, set or removed.'

        object_name = 'input_metric_env'
        server_id: Annotated[StrictStr, NOT_BLANK]
        env: dict[str, Any]
        metric_code: StrictStr | None = None
        data_dir: StrictStr | None = None
    return MetricEnvRequest


def _AppCommandSetRequest() -> type[Declared]:
    class AppCommandSetRequest(Declared):
        "An app command's schedule or state, changed field by field."

        object_name = 'input_app_command_set'
        app_code: StrictStr | None
        active: StrictBool | None = None
        node_role: StrictStr | None = None
        run_mode: StrictStr | None = None
        max_parallel: Annotated[StrictInt, Field(ge=0)] | None = None
        time_window: dict[str, Any] | None = None
        sort_order: Annotated[StrictInt, Field(ge=0)] | None = None
        display_name: StrictStr | None = None
        note: StrictStr | None = None
        data_dir: StrictStr | None = None
    return AppCommandSetRequest


def _SecretSetRequest() -> type[Declared]:
    class SecretSetRequest(Declared):
        'One secret to encrypt into the store. Stdin only: never on a command line.'

        object_name = 'input_secret_set'
        ref: StrictStr | None
        value: StrictStr | None
        overwrite: StrictBool | None = None
        also_plaintext: StrictBool | None = None
    return SecretSetRequest


def _SecretRemoveRequest() -> type[Declared]:
    class SecretRemoveRequest(Declared):
        'One secret to remove, named by its ref and proven by its value. Stdin only.'

        object_name = 'input_secret_remove'
        ref: StrictStr | None
        value: StrictStr | None
    return SecretRemoveRequest


def _SealSshKeyRequest() -> type[Declared]:
    class SealSshKeyRequest(Declared):
        'One SSH private key to seal (or generate and seal) by its full path, and the ref for its passphrase.'

        object_name = 'input_seal_ssh_key'
        key_file: StrictStr | None
        passphrase_ref: StrictStr | None
        generate: StrictBool | None = None
        comment: StrictStr | None = None
        also_plaintext: StrictBool | None = None
    return SealSshKeyRequest


def _SealedFileRequest() -> type[Declared]:
    class SealedFileRequest(Declared):
        "One action on a tool root's sealed tree: make it, seal a file, open one, or check one."

        object_name = 'input_sealed_file'
        action: Literal['init', 'seal', 'seal-tree', 'seal-in-place', 'open', 'check']
        root: Annotated[StrictStr, NOT_BLANK]
        path: StrictStr | None = None
        source: StrictStr | None = None
        out: StrictStr | None = None
        identity_ref: StrictStr | None = None
        recovery_recipients: list[StrictStr] | None = None
        max_bytes: Annotated[StrictInt, Field(ge=1)] | None = None
    return SealedFileRequest


def _AiKeyRequest() -> type[Declared]:
    class AiKeyRequest(Declared):
        "The AI assistant's API key. Stdin only (or the prompt): never on a command line."

        object_name = 'input_ai_key'
        value: Annotated[StrictStr, NOT_BLANK]
        ref: StrictStr | None = None
        overwrite: StrictBool | None = None
    return AiKeyRequest


def _KeyRequestRequest() -> type[Declared]:
    class KeyRequestRequest(Declared):
        'Get this node a dbabrain key from dbabrain.dev: an email sign-in, the key into the encrypted store.'

        object_name = 'input_key_request'
        node: StrictStr | None = None
        server: Annotated[StrictStr, NOT_BLANK]
        wait: StrictBool | None = None
    return KeyRequestRequest


def _KeyStatusRequest() -> type[Declared]:
    class KeyStatusRequest(Declared):
        "This node's dbabrain key read offline, and dbabrain.dev's answer about it."

        object_name = 'input_key_status'
        online: StrictBool | None = None
    return KeyStatusRequest


def _RunSqlRequest() -> type[Declared]:
    class RunSqlRequest(Declared):
        'A statement to run on one target, and how.'

        object_name = 'input_run_sql'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        sql_text: StrictStr | None = None
        sql_file: StrictStr | None = None
        database_name: StrictStr | None = None
        sql_access: dict[str, Any] | None = None
        secrets: dict[str, Any] | None = None
        connection: dict[str, Any] | None = None
        profile: dict[str, Any] | None = None
        driver: StrictStr | None = None
        oracle_client_mode: StrictStr | None = None
        params: list[Any] | None = None
        define: dict[str, Any] | None = None
        defines: dict[str, Any] | None = None
        prelude: Annotated[StrictStr, NOT_BLANK] | None = None
        named_params: dict[str, Any] | None = None
        autocommit: StrictBool | None = None
        commit: StrictBool | None = None
        capture: Literal['first', 'all'] | None = None
        max_rows: Annotated[StrictInt, Field(ge=0)] | None = None
        max_result_sets: Annotated[StrictInt, Field(ge=0)] | None = None
        connect_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        output_path: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        access: dict[str, Any] | None = None
    return RunSqlRequest


def _RunCmdRequest() -> type[Declared]:
    class RunCmdRequest(Declared):
        'One shell command on a host.'

        object_name = 'input_run_cmd'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        access: dict[str, Any] | None = None
        platform: StrictStr | None = None
        profile: dict[str, Any] | None = None
        command: StrictStr | None = None
        script: StrictStr | None = None
        stdin: StrictStr | None = None
        sudo: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        confirm: StrictBool | Literal['yes'] | None = None
        assume_yes: StrictBool | None = None
        authorized_by: dict[str, Any] | None = None
        reason: StrictStr | None = None
        confirm_target: StrictStr | None = None
    return RunCmdRequest


def _TraceSessionRequest() -> type[Declared]:
    class TraceSessionRequest(Declared):
        'Which sessions to trace on one instance.'

        object_name = 'input_trace_session'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        session_id: Annotated[StrictInt, Field(ge=0)] | None = None
        blocking_only: StrictBool | None = None
        min_tran_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        key: StrictStr | None = None
        key_base64: StrictStr | None = None
        connection: dict[str, Any] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
        database_name: StrictStr | None = None
    return TraceSessionRequest


def _DbStatusRequest() -> type[Declared]:
    class DbStatusRequest(Declared):
        'How deep to check an instance.'

        object_name = 'input_db_status'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        depth: StrictStr | None = None
        database_name: StrictStr | None = None
        database_names: list[Any] | None = None
        connection: dict[str, Any] | None = None
    return DbStatusRequest


def _ProbeHostRequest() -> type[Declared]:
    class ProbeHostRequest(Declared):
        'A host to probe for its management ports.'

        object_name = 'input_probe_host'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        host: StrictStr | None = None
        ports: list[Any] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
    return ProbeHostRequest


def _ListingRequest() -> type[Declared]:
    class ListingRequest(Declared):
        'A listing that takes nothing but its format.'

        object_name = 'input_listing'
        f_format: StrictStr | None = Field(default=None, alias='format')
    return ListingRequest


def _SelfStatusRequest() -> type[Declared]:
    class SelfStatusRequest(Declared):
        'What this installation is - and, stated by the caller, when each app last ran.'

        object_name = 'input_self_status'
        f_format: StrictStr | None = Field(default=None, alias='format')
        last_runs: dict[str, Any] | None = None
        store_error: StrictStr | None = None
    return SelfStatusRequest


def _InventorySummaryRequest() -> type[Declared]:
    class InventorySummaryRequest(Declared):
        'The inventory to summarise.'

        object_name = 'input_inventory_summary'
        inventory: StrictStr | None = None
        overlay: StrictStr | None = None
        app_commands: StrictStr | None = None
        date: StrictStr | None = None
        output_dir: StrictStr | None = None
    return InventorySummaryRequest


def _CheckSecretRequest() -> type[Declared]:
    class CheckSecretRequest(Declared):
        'Which secret refs to prove by using them.'

        object_name = 'input_check_secret'
        refs: list[Any] | None = None
        match: StrictStr | None = None
        allow_name_host: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
    return CheckSecretRequest


def _RotatePasswordRequest() -> type[Declared]:
    class RotatePasswordRequest(Declared):
        'Which secret refs to rotate, and how.'

        object_name = 'input_rotate_password'
        refs: list[Any] | None = None
        match: StrictStr | None = None
        allow_name_host: StrictBool | None = None
        host_overrides: dict[str, Any] | None = None
        password_length: Annotated[StrictInt, Field(ge=0)] | None = None
        passwords: dict[str, Any] | None = None
        plaintext_store: StrictStr | None = None
        dry_run: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
    return RotatePasswordRequest


def _IdentifierScanRequest() -> type[Declared]:
    class IdentifierScanRequest(Declared):
        "A tree to scan for this estate's identifiers."

        object_name = 'input_identifier_scan'
        root: StrictStr | None = None
        paths: list[Any] | None = None
        allow: list[Any] | None = None
        extensions: list[Any] | None = None
        extra_terms: list[Any] | None = None
        from_inventory: StrictBool | None = None
        max_examples: Annotated[StrictInt, Field(ge=0)] | None = None
    return IdentifierScanRequest


def _SecretLiteralsRequest() -> type[Declared]:
    class SecretLiteralsRequest(Declared):
        'A tree to scan for secret values.'

        object_name = 'input_secret_literals'
        root: StrictStr | None = None
        paths: list[Any] | None = None
        store: StrictStr | None = None
    return SecretLiteralsRequest


def _ExampleLiftRequest() -> type[Declared]:
    class ExampleLiftRequest(Declared):
        'A config file to copy into an example.'

        object_name = 'input_example_lift'
        source: StrictStr | None
        destination: StrictStr | None = None
        blank_keys: list[Any] | None = None
        write: StrictBool | None = None
    return ExampleLiftRequest


def _ShowcaseRequest() -> type[Declared]:
    class ShowcaseRequest(Declared):
        'Where the published pages are, and where the showcase goes.'

        object_name = 'input_showcase'
        source: StrictStr | None = None
        output: StrictStr | None = None
        pattern: StrictStr | None = None
        stamp: StrictBool | None = None
        allow: list[Any] | None = None
        extra_terms: dict[str, Any] | None = None
        force: StrictBool | None = None
        verify: StrictBool | None = None
        notes: Any = Field(default=None)
    return ShowcaseRequest


def _CompareDatabasesRequest() -> type[Declared]:
    class CompareDatabasesRequest(Declared):
        'Two databases to compare side by side, read only.'

        object_name = 'input_compare_databases'
        source: dict[str, Any] | None = None
        destination: dict[str, Any] | None = None
        tables: list[Any] | None = None
        exact: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
    return CompareDatabasesRequest


def _CopySchemaRequest() -> type[Declared]:
    class CopySchemaRequest(Declared):
        'A schema to copy from one database into another.'

        object_name = 'input_copy_schema'
        source: dict[str, Any] | None = None
        destination: dict[str, Any] | None = None
        mode: StrictStr | None = None
        tables: list[Any] | None = None
        include_tables: list[Any] | None = None
        exclude_tables: list[Any] | None = None
        modules: list[Any] | None = None
        include_modules: list[Any] | None = None
        exclude_modules: list[Any] | None = None
        with_data: StrictBool | None = None
        batch_size: Annotated[StrictInt, Field(ge=0)] | None = None
        create_schema: StrictBool | None = None
        skip_nonempty_tables: StrictBool | None = None
        map_filegroups: dict[str, Any] | None = None
        partition_boundaries: StrictBool | None = None
        module_passes: Annotated[StrictInt, Field(ge=0)] | None = None
        phases: list[Any] | None = None
        plan: dict[str, Any] | None = None
        verify: StrictBool | None = None
        report_unsupported: StrictBool | None = None
        assert_dest_instance: StrictStr | None = None
        lock_name: StrictStr | None = None
        lock_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        f_schema: StrictStr | None = Field(default=None, alias='schema')
        database_name: StrictStr | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        key: StrictStr | None = None
        key_base64: StrictStr | None = None
    return CopySchemaRequest


def _WebhostSettings() -> type[Declared]:
    class WebhostSettings(Declared):
        "The web console's own settings: where it is mounted, its sessions, its lockout, its levels."

        object_name = 'webhost_settings'
        mount: StrictStr | None = None
        cookie_name: StrictStr | None = None
        session_days: Annotated[StrictInt, Field(ge=1)] = None
        cookie_secure: StrictBool = None
        cookie_samesite: Literal['Strict', 'Lax', 'None', ''] | None = None
        max_failed_logins: Annotated[StrictInt, Field(ge=1)] = None
        lockout_minutes: Annotated[StrictInt, Field(ge=0)] = None
        max_failed_logins_per_ip: Annotated[StrictInt, Field(ge=0)] = None
        min_level_view: Annotated[StrictInt, Field(ge=0, le=100)] = None
        min_level_edit: Annotated[StrictInt, Field(ge=0, le=100)] = None
        min_level_run: Annotated[StrictInt, Field(ge=0, le=100)] = None
        min_level_admin: Annotated[StrictInt, Field(ge=0, le=100)] = None
    return WebhostSettings


def _MonitorUser() -> type[Declared]:
    class MonitorUser(Declared):
        'A login to a monitoring tool (Grafana and the like), kept by ref.'

        object_name = 'monitor_user'
        name: StrictStr
        f_type: StrictStr | None = Field(default=None, alias='type')
        company_code: StrictStr | None = None
        description: StrictStr | None = None
        link: StrictStr | None = None
        login_name: StrictStr | None = None
        authentication_info_ref: StrictStr | None = None
        note: StrictStr | None = None
    return MonitorUser


def _MetricStoreReads() -> type[Declared]:
    class MetricStoreReads(Declared):
        "Which earlier results of dbabrain's own store a metric's collector is handed: a metric's results (2.1.0) or the backups the catalog holds (2.2.0)."

        object_name = 'metric_store_reads'
        source: Literal['metric_results', 'backup_catalog']
        metric_code: Annotated[StrictStr, NOT_BLANK] | None
        target: Literal['same', 'same_server']
        items: list[StrictStr] | None
        f_fields: list[StrictStr] = Field(alias='fields')
        reads: Annotated[StrictInt, Field(ge=1)]
        max_age_seconds: Annotated[StrictInt, Field(ge=1)]
        statuses: list[StrictStr]
    return MetricStoreReads


def _MetricGrader() -> type[Declared]:
    class MetricGrader(Declared):
        'The file that grades a metric on this node after its collector answered, and what it is handed (2.1.0).'

        object_name = 'metric_grader'
        file: Annotated[StrictStr, NOT_BLANK]
        node_reads: Annotated[list[Literal['window', 'reference', 'display_zone']], UNIQUE]
        reference_timeout_seconds: Annotated[StrictFloat, Field(ge=0)] | None
    return MetricGrader


def _MetricCollection() -> type[Declared]:
    class MetricCollection(Declared):
        'How a collection pass walks the estate.'

        object_name = 'metric_collection'
        max_parallel_servers: Annotated[StrictInt, Field(ge=1)] = None
        store_reads_max_reads: Annotated[StrictInt, Field(ge=1)] | None = None
        note: StrictStr | None = None
    return MetricCollection


def _ReportsConfig() -> type[Declared]:
    class ReportsConfig(Declared):
        'Where the published reports live, and which ones are produced.'

        object_name = 'reports_config'
        report_base_url: StrictStr | None = None
        inventory_exclude_ip_prefixes: list[StrictStr] | None = None
        restart_notice_hours: Annotated[StrictFloat, Field(ge=0, le=720)] | None = None
        backup_exempt_databases: dict[str, Any] | None = None
        repository_capacity: dict[str, Any] | None = None
        reports: list[dict[str, Any]]
        health_areas: list[dict[str, Any]] | None = None
        page_rules: dict[str, Any] | None = None
        page_texts: dict[str, Any] | None = None
        notes: Any = Field(default=None)
    return ReportsConfig


def _BackupRestoreConfig() -> type[Declared]:
    class BackupRestoreConfig(Declared):
        "The backup and restore file's own block: the entries, and the copy defaults they share."

        object_name = 'backup_restore_config'
        copy_file_patterns: list[StrictStr] | None = None
        copy_recent_hours: Annotated[StrictInt, Field(ge=1)] = None
        copy_selection: Literal['chain', 'window'] = None
        backups: list[dict[str, Any]] | None = None
        restores: list[dict[str, Any]] | None = None
    return BackupRestoreConfig


def _MaintenancePolicy() -> type[Declared]:
    class MaintenancePolicy(Declared):
        'Host maintenance: the defaults, what each one means, and per-server exceptions.'

        object_name = 'maintenance_policy'
        defaults: MaintenanceSettings
        field_notes: dict[str, Any] | None = None
        servers: dict[str, Any] | None = None
    return MaintenancePolicy


def _ReferenceEntry() -> type[Declared]:
    class ReferenceEntry(Declared):
        'One entry of this reference: what it describes, where that lives, and its fields.'

        object_name = 'reference_entry'
        f_object: Annotated[StrictStr, NOT_BLANK] = Field(alias='object')
        kind: Literal['field', 'object', 'input', 'output']
        required: StrictBool
        one_line: Annotated[StrictStr, NOT_BLANK]
        parsed_in: Annotated[StrictStr, NOT_BLANK]
        shared_entry_point: StrictStr | None = None
        used_in: list[dict[str, Any]]
        legacy_fields: dict[str, Any] | None = None
        field_count: Annotated[StrictInt, Field(ge=0)]
        required_field_count: Annotated[StrictInt, Field(ge=0)]
        f_fields: list[dict[str, Any]] = Field(alias='fields')
        not_a_field: dict[str, Any] | None = None
        kind_note: StrictStr | None = None
        whole_record: StrictBool | None = None
        whole_record_note: StrictStr | None = None
        document_keys: list[StrictStr] | None = None
        document_keys_note: StrictStr | None = None
        produced_in: list[StrictStr] | None = None
        commands: list[StrictStr] | None = None
        command_lines: dict[str, Any] | None = None
        parsers: list[StrictStr] | None = None
        required_by_key: StrictStr | None = None
        required_by_spellings: dict[str, Any] | None = None
        required_by_terms: dict[str, Any] | None = None
        required_by_skip_when: dict[str, Any] | None = None
        required_by_note: StrictStr | None = None
        extends: Annotated[StrictStr, NOT_BLANK] | None = None
        extends_note: StrictStr | None = None
    return ReferenceEntry


def _ReferenceField() -> type[Declared]:
    class ReferenceField(Declared):
        'One field of a reference entry: its name, type, default and the constraint enforced.'

        object_name = 'reference_field'
        field: Annotated[StrictStr, NOT_BLANK]
        f_type: Annotated[StrictStr, NOT_BLANK] = Field(alias='type')
        required: StrictBool
        default: Annotated[StrictStr, NOT_BLANK]
        range_text: Annotated[StrictStr, NOT_BLANK]
        constraint: ReferenceConstraint
        measured_against: Annotated[StrictStr, NOT_BLANK]
        rule: Annotated[StrictStr, NOT_BLANK] | None = None
        purpose: Annotated[StrictStr, NOT_BLANK]
        required_by: dict[str, Any] | None = None
        names_server: Literal['server_id', 'endpoint', 'machine'] | None = None
        upgrade_writes: Annotated[StrictInt, Field(ge=0)] = None
    return ReferenceField


def _ReferenceSite() -> type[Declared]:
    class ReferenceSite(Declared):
        "One place a reference entry's records live: a data/ file and a path in it."

        object_name = 'reference_site'
        file: StrictStr
        path: StrictStr
        note: Annotated[StrictStr, NOT_BLANK] | None = None
        inherited_from: Annotated[StrictStr, NOT_BLANK] | None = None
        packaged: Annotated[StrictStr, NOT_BLANK] | None = None
    return ReferenceSite


def _ReferenceConstraint() -> type[Declared]:
    class ReferenceConstraint(Declared):
        "What check_value enforces on one field's value."

        object_name = 'reference_constraint'
        kind: Literal['string', 'integer', 'number', 'boolean', 'array', 'object']
        nullable: StrictBool | None = None
        f_min: Annotated[StrictInt, Field(ge=-2147483648, le=2147483647)] | None = Field(default=None, alias='min')
        f_max: Annotated[StrictInt, Field(ge=-2147483648, le=2147483647)] | None = Field(default=None, alias='max')
        allow_empty: StrictBool | None = None
        enum: list[Any] | None = None
        case_insensitive: StrictBool | None = None
        open_enum: StrictBool | None = None
        open_enum_reason: Annotated[StrictStr, NOT_BLANK] | None = None
        required_when: dict[str, Any] | None = None
        item_kind: Literal['string', 'integer', 'number', 'boolean', 'object'] | None = None
        item_object: Annotated[StrictStr, NOT_BLANK] | None = None
        item_enum: list[Any] | None = None
        unique_items: StrictBool | None = None
        f_object: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, alias='object')
        f_checked_by: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, alias='checked_by')
        free_form: StrictBool | None = None
        also_accepts: list[StrictStr] | None = None
        also_accepts_reason: Annotated[StrictStr, NOT_BLANK] | None = None
        object_checked_by: Annotated[StrictStr, NOT_BLANK] | None = None
        forbidden_in_config: StrictBool | None = None
        forbidden_reason: Annotated[StrictStr, NOT_BLANK] | None = None
        satisfied_by: list[StrictStr] | None = None
        special_values: dict[str, Any] | None = None
        enum_names: dict[str, Any] | None = None
        legacy_for: Annotated[StrictStr, NOT_BLANK] | None = None
        min_length: Annotated[StrictInt, Field(ge=0)] | None = None
        f_map_of: StrictBool | None = Field(default=None, alias='map_of')
        map_document_keys: list[StrictStr] | None = None
    return ReferenceConstraint


def _AiAssistSettings() -> type[Declared]:
    class AiAssistSettings(Declared):
        "The AI assistant in Telegram (0.34.0) and in the report pages' corner box (2.1): its chats, model, limits, tools and prices."

        object_name = 'ai_assist_settings'
        enabled: StrictBool
        assistant_name: Annotated[StrictStr, NOT_BLANK]
        api_key_ref: StrictStr
        provider: Literal['anthropic', 'dbabrain']
        telegram_chat: StrictStr | list[StrictStr]
        private_chat_enabled: StrictBool
        model: StrictStr
        effort: Literal['low', 'medium', 'high', 'xhigh', 'max']
        require_mention: StrictBool
        reply_to_assistant_is_mention: StrictBool
        tools_mode: Literal['off', 'read_only']
        budget_usd_month: Annotated[StrictFloat, Field(ge=0)] | None
        budget_usd_day: Annotated[StrictFloat, Field(ge=0)] | None
        tokens_month: Annotated[StrictInt, Field(ge=0)] | None
        tokens_day: Annotated[StrictInt, Field(ge=0)] | None
        requests_day: Annotated[StrictInt, Field(ge=0)] | None
        cooldown_seconds: Annotated[StrictInt, Field(ge=0)]
        rate_window_seconds: Annotated[StrictInt, Field(ge=1)]
        rate_window_max_requests: Annotated[StrictInt, Field(ge=1)]
        duplicate_window_seconds: Annotated[StrictInt, Field(ge=0)]
        max_tokens_question: Annotated[StrictInt, Field(ge=4000)]
        max_cost_usd_question: Annotated[StrictFloat, Field(ge=0)]
        max_tool_calls_question: Annotated[StrictInt, Field(ge=0)]
        max_turns_question: Annotated[StrictInt, Field(ge=1)]
        max_output_tokens_turn: Annotated[StrictInt, Field(ge=1024, le=128000)]
        min_tokens_turn: Annotated[StrictInt, Field(ge=256)]
        conversation_idle_seconds: Annotated[StrictInt, Field(ge=60)]
        max_history_questions: Annotated[StrictInt, Field(ge=1)]
        api_timeout_seconds: Annotated[StrictInt, Field(ge=10)]
        api_max_retries: Annotated[StrictInt, Field(ge=0)]
        run_budget_seconds: Annotated[StrictInt, Field(ge=30)]
        stale_running_seconds: Annotated[StrictInt, Field(ge=60)]
        max_message_age_seconds: Annotated[StrictInt, Field(ge=10)]
        questions_per_run: Annotated[StrictInt, Field(ge=1)]
        ack_message: StrictBool
        show_cost_footer: StrictBool
        reply_chunk_chars: Annotated[StrictInt, Field(ge=500, le=4000)]
        attachments_enabled: StrictBool
        attachment_max_bytes: Annotated[StrictInt, Field(ge=1)]
        http_proxy: StrictStr
        reply_language: StrictStr
        system_prompt_extra: StrictStr
        tool_result_max_chars: Annotated[StrictInt, Field(ge=1000)]
        tool_kept_output_chars: Annotated[StrictInt, Field(ge=1000)]
        mcp_read_tools_enabled: StrictBool
        store_admin_level: Annotated[StrictInt, Field(ge=1)]
        web_min_level: Annotated[StrictInt, Field(ge=1, le=100)] | None
        web_answer_wait_seconds: Annotated[StrictInt, Field(ge=10, le=3600)]
        web_user_budget_usd_month: Annotated[StrictFloat, Field(ge=0)] | None
        web_feedback_per_hour: Annotated[StrictInt, Field(ge=1)]
        prices: list[Any]
        users: list[Any]
    return AiAssistSettings


def _AiAssistPrice() -> type[Declared]:
    class AiAssistPrice(Declared):
        "What one model's tokens cost, so every question is priced and held to its limits."

        object_name = 'ai_assist_price'
        model: Annotated[StrictStr, NOT_BLANK]
        f_input: Annotated[StrictFloat, Field(ge=0)] = Field(alias='input')
        output: Annotated[StrictFloat, Field(ge=0)]
        cache_write: Annotated[StrictFloat, Field(ge=0)]
        cache_read: Annotated[StrictFloat, Field(ge=0)]
        long_prompt_from: Annotated[StrictInt, Field(ge=1)] | None
        long_input: Annotated[StrictFloat, Field(ge=0)] | None
        long_output: Annotated[StrictFloat, Field(ge=0)] | None
    return AiAssistPrice


def _AiAssistUser() -> type[Declared]:
    class AiAssistUser(Declared):
        "One Telegram user switched on for the assistant, and that user's limits. Off unless listed with active true."

        object_name = 'ai_assist_user'
        telegram_user_id: Annotated[StrictStr, NOT_BLANK]
        name: StrictStr
        active: StrictBool
        budget_usd_month: Annotated[StrictFloat, Field(ge=0)] | None
        budget_usd_day: Annotated[StrictFloat, Field(ge=0)] | None
        tokens_month: Annotated[StrictInt, Field(ge=0)] | None
        tokens_day: Annotated[StrictInt, Field(ge=0)] | None
        requests_day: Annotated[StrictInt, Field(ge=0)] | None
    return AiAssistUser


def _McpToolsSettings() -> type[Declared]:
    class McpToolsSettings(Declared):
        "The MCP server for Claude (0.38.0): whether it offers tools, which set, which are off, its caps - and how a relayed call's user is proved (2.3)."

        object_name = 'mcp_tools_settings'
        enabled: StrictBool
        log_calls: StrictBool
        max_chars: Annotated[StrictInt, Field(ge=1000)]
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
        store_query_max_rows: Annotated[StrictInt, Field(ge=1)]
        store_query_timeout_seconds: Annotated[StrictInt, Field(ge=1)]
        store_blocked_tables: list[StrictStr]
        store_open_tables: list[StoreTableGroup]
        store_rows_held_back: list[StoreHeldRows]
        disabled_tools: list[StrictStr]
        tool_set: Literal['by-object', 'grouped']
        security_level: Literal['account', 'signed']
        tunnel_key_seconds: Annotated[StrictInt, Field(ge=1)]
        invite_seconds: Annotated[StrictInt, Field(ge=1)]
        certificate_warn_days: Annotated[StrictInt, Field(ge=1)]
        pass_clock_slack_seconds: Annotated[StrictInt, Field(ge=0)]
        redirect_hosts: list[StrictStr]
        redirect_host_required: StrictBool
        local_user_id: Annotated[StrictStr, NOT_BLANK] | None
    return McpToolsSettings


def _StoreTableGroup() -> type[Declared]:
    class StoreTableGroup(Declared):
        'A named group of store tables a reader below the admin level reads.'

        object_name = 'store_table_group'
        group: Annotated[StrictStr, NOT_BLANK]
        tables: Annotated[list[StrictStr], UNIQUE]
    return StoreTableGroup


def _StoreHeldRows() -> type[Declared]:
    class StoreHeldRows(Declared):
        'Rows of an open store table answered to the admin only: those whose column starts with a prefix.'

        object_name = 'store_held_rows'
        table: Annotated[StrictStr, NOT_BLANK]
        column: Annotated[StrictStr, NOT_BLANK]
        prefix: Annotated[StrictStr, NOT_BLANK]
    return StoreHeldRows


def _McpUsersSettings() -> type[Declared]:
    class McpUsersSettings(Declared):
        "The users of this node's MCP relay and their roles, as one set: each user, the email tied to them (or none yet), their level, roles and grants, and the apps they may use."

        object_name = 'mcp_users_settings'
        roles: list[McpRole]
        users: list[McpUser]
    return McpUsersSettings


def _McpRole() -> type[Declared]:
    class McpRole(Declared):
        'A named set of grants, taken by users.'

        object_name = 'mcp_role'
        role_id: Annotated[StrictStr, NOT_BLANK]
        grants: list[McpGrant]
        note: Annotated[StrictStr, NOT_BLANK]
    return McpRole


def _McpUser() -> type[Declared]:
    class McpUser(Declared):
        'One person who may call through the relay, tied to the one email the tunnel proves.'

        object_name = 'mcp_user'
        user_id: Annotated[StrictStr, NOT_BLANK]
        account: Annotated[StrictStr, NOT_BLANK] | None
        active: StrictBool
        level: Annotated[StrictInt, Field(ge=0)]
        roles: Annotated[list[StrictStr], UNIQUE]
        grants: list[McpGrant]
        allowed_apps: Annotated[list[StrictStr], UNIQUE]
        tunnel_key_seconds: Annotated[StrictInt, Field(ge=1)] | None
        added_by: Annotated[StrictStr, NOT_BLANK]
        note: Annotated[StrictStr, NOT_BLANK]
    return McpUser


def _McpGrant() -> type[Declared]:
    class McpGrant(Declared):
        'Tools on servers: the servers named by a selector, the tools by name.'

        object_name = 'mcp_grant'
        servers: McpServerSelector
        tools: Annotated[list[StrictStr], UNIQUE]
    return McpGrant


def _McpServerSelector() -> type[Declared]:
    class McpServerSelector(Declared):
        'Servers by the fields every inventory record states: a record is reached when it has one of the listed values of each field stated.'

        object_name = 'mcp_server_selector'
        server_id: Annotated[list[StrictStr], UNIQUE] | None = None
        db_type: Annotated[list[StrictStr], UNIQUE] | None = None
        platform: Annotated[list[StrictStr], UNIQUE] | None = None
        environment: Annotated[list[StrictStr], UNIQUE] | None = None
    return McpServerSelector


def _McpRestoreEntryCommand() -> type[Declared]:
    class McpRestoreEntryCommand(Declared):
        "The command line a restore over MCP starts: backup_restore's restore-workflow for one entry."

        object_name = 'mcp_restore_entry_command'
        note: StrictStr
        command_argv: list[StrictStr]
        conditional_args: list[McpRestoreConditionalArgs]
    return McpRestoreEntryCommand


def _McpRestoreConditionalArgs() -> type[Declared]:
    class McpRestoreConditionalArgs(Declared):
        'One part of the restore command line, added when its parameter is stated.'

        object_name = 'mcp_restore_conditional_args'
        parameter: Literal['point_in_time', 'dry_run']
        argv: list[StrictStr]
    return McpRestoreConditionalArgs


def _InitRequest() -> type[Declared]:
    class InitRequest(Declared):
        'Create a tool root: the directory, the app name, and whether to overwrite.'

        object_name = 'input_init'
        root: StrictStr | None = None
        app_name: StrictStr | None = None
        force: StrictBool | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
    return InitRequest


def _InitAnswer() -> type[Declared]:
    class InitAnswer(Declared):
        'What init wrote, what it kept, and what to do next.'

        object_name = 'output_init'
        root: StrictStr | None = None
        written: list[Any] | None = None
        kept: list[Any] | None = None
        guide_saved_copy: StrictStr | None = None
        next_steps: StrictStr | None = None
        config_upgrade: dict[str, Any] | None = None
    return InitAnswer


def _GuideRequest() -> type[Declared]:
    class GuideRequest(Declared):
        'The operating guide, printed or written as AGENTS.md.'

        object_name = 'input_guide'
        write: StrictBool | None = None
        root: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
    return GuideRequest


def _GuideAnswer() -> type[Declared]:
    class GuideAnswer(Declared):
        "The guide's text, or what writing it did."

        object_name = 'output_guide'
        guide: StrictStr | None = None
        outcome: StrictStr | None = None
        path: StrictStr | None = None
        saved_copy: StrictStr | None = None
    return GuideAnswer


def _EncryptSecretRequest() -> type[Declared]:
    class EncryptSecretRequest(Declared):
        'The plaintext secret source and the encrypted store to write; never the passphrase.'

        object_name = 'input_encrypt_secret'
        source: StrictStr | None = None
        dest: StrictStr | None = None
        force: StrictBool | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
    return EncryptSecretRequest


def _EncryptSecretAnswer() -> type[Declared]:
    class EncryptSecretAnswer(Declared):
        'How many secrets were encrypted, and where.'

        object_name = 'output_encrypt_secret'
        count: Annotated[StrictInt, Field(ge=0)] | None = None
        source: StrictStr | None = None
        dest: StrictStr | None = None
    return EncryptSecretAnswer


def _ExportDataRequest() -> type[Declared]:
    class ExportDataRequest(Declared):
        'Which tool root to carry, into which bundle file, with or without secrets and assets.'

        object_name = 'input_export_data'
        bundle: StrictStr | None = None
        root: StrictStr | None = None
        include_secrets: StrictBool | None = None
        include_assets: StrictBool | None = None
        force: StrictBool | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
    return ExportDataRequest


def _ExportDataAnswer() -> type[Declared]:
    class ExportDataAnswer(Declared):
        'What the bundle carries, and what it could not.'

        object_name = 'output_export_data'
        bundle: StrictStr | None = None
        files_by_role: dict[str, Any] | None = None
        missing_at_source: list[Any] | None = None
        includes_secret_store: StrictBool | None = None
        warnings: list[Any] | None = None
    return ExportDataAnswer


def _ImportDataRequest() -> type[Declared]:
    class ImportDataRequest(Declared):
        'Which bundle to apply to which tool root, as a plan or for real.'

        object_name = 'input_import_data'
        bundle: StrictStr | None = None
        root: StrictStr | None = None
        plan_only: StrictBool | None = None
        force: StrictBool | None = None
        include_secrets: StrictBool | None = None
        include_assets: StrictBool | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
    return ImportDataRequest


def _ImportDataAnswer() -> type[Declared]:
    class ImportDataAnswer(Declared):
        'What the import wrote, or would write.'

        object_name = 'output_import_data'
        plan_only: StrictBool | None = None
        root: StrictStr | None = None
        plan: list[Any] | None = None
        counts: dict[str, Any] | None = None
        created: list[Any] | None = None
        replaced: list[Any] | None = None
        unchanged: list[Any] | None = None
        missing_at_source: list[Any] | None = None
        secret_store_imported: StrictBool | None = None
        node_role_needed: StrictStr | None = None
        config_upgrade: dict[str, Any] | None = None
    return ImportDataAnswer


def _FlowStepsSeed() -> type[Declared]:
    class FlowStepsSeed(Declared):
        'The packaged step lists of every backup and restore kind, loaded into the backup catalog when the store holds an older revision (2.5.0, item 2.2.0.5).'

        object_name = 'flow_steps_seed'
        revision: Annotated[StrictInt, Field(ge=1)]
        note: Annotated[StrictStr, NOT_BLANK]
        steps: list[FlowStep]
        kinds: list[FlowKind]
    return FlowStepsSeed


def _FlowStep() -> type[Declared]:
    class FlowStep(Declared):
        'One step of a backup or a restore: its code, name, function, whether it can be recovered and how, and the config fields that switch it off.'

        object_name = 'flow_step'
        code: Annotated[StrictStr, NOT_BLANK]
        name: Annotated[StrictStr, NOT_BLANK]
        step_function: Literal['plan', 'backup_process_started', 'backup_recover_full', 'backup_recover_diff', 'backup_recover_log', 'backup_started', 'backup_done', 'copy_started', 'copy_done', 'encrypt_started', 'encrypt_done', 'backup_plain_files_cleared', 'repository_upkeep', 'backup_process_done', 'restore_process_started', 'restore_copy', 'restore_metadata_before', 'restore_encryption_key', 'restore_full', 'restore_diff', 'restore_log', 'restore_chain', 'restore_import', 'restore_check', 'restore_metadata_after', 'restore_plain_files_cleared', 'restore_process_done']
        recoverable: Literal['yes', 'no', 'by_correction']
        recovered_by: Literal['rerun_restore_id', 'later_backup', 'correction', 'none']
        why_not_recoverable: StrictStr
        off_by: list[StrictStr]
    return FlowStep


def _FlowKind() -> type[Declared]:
    class FlowKind(Declared):
        'One kind of backup or restore: the fields that match an entry to it and its numbered list of steps.'

        object_name = 'flow_kind'
        code: Annotated[StrictStr, NOT_BLANK]
        app: Literal['backup', 'restore']
        engine: Annotated[StrictStr, NOT_BLANK] | None
        level: Literal['full', 'diff', 'log'] | None
        description: Annotated[StrictStr, NOT_BLANK]
        match: list[FlowKindMatch]
        steps: list[FlowKindStep]
    return FlowKind


def _FlowKindMatch() -> type[Declared]:
    class FlowKindMatch(Declared):
        'One field an entry must hold to be of a kind.'

        object_name = 'flow_kind_match'
        field: Annotated[StrictStr, NOT_BLANK]
        value: Annotated[StrictStr, NOT_BLANK]
    return FlowKindMatch


def _FlowKindStep() -> type[Declared]:
    class FlowKindStep(Declared):
        'One step of a kind, at its number.'

        object_name = 'flow_kind_step'
        number: Annotated[StrictInt, Field(ge=0)]
        step: Annotated[StrictStr, NOT_BLANK]
    return FlowKindStep


def _RunStep() -> type[Declared]:
    class RunStep(Declared):
        "One step of one backup or restore run, as the backup catalog's run_steps row records it (2.5.0, item 2.2.0.5)."

        object_name = 'run_step'
        number: Annotated[StrictInt, Field(ge=0)]
        step: Annotated[StrictStr, NOT_BLANK]
        name: Annotated[StrictStr, NOT_BLANK]
        state: Literal['planned', 'running', 'done', 'failed', 'off', 'recovered', 'abandoned']
        recoverable: Literal['yes', 'no', 'by_correction']
    return RunStep


def _FlowStepsRequest() -> type[Declared]:
    class FlowStepsRequest(Declared):
        'What db.cli flow-steps does: list, show, set or retire a step list of the store (2.5.0, item 2.2.0.5).'

        object_name = 'input_flow_steps'
        operation: Literal['list', 'show', 'set', 'retire']
        kind: Annotated[StrictStr, NOT_BLANK] = None
        step: Annotated[StrictStr, NOT_BLANK] = None
        flow_step: FlowStep = None
        flow_kind: FlowKind = None
        new: StrictBool = None
        reason: Annotated[StrictStr, NOT_BLANK] = None
        by: Annotated[StrictStr, NOT_BLANK] = None
        apply: StrictBool = None
    return FlowStepsRequest


def _FlowStepsAnswer() -> type[Declared]:
    class FlowStepsAnswer(Declared):
        'What db.cli flow-steps read, wrote or would write (2.5.0, item 2.2.0.5).'

        object_name = 'output_flow_steps'
        operation: Literal['list', 'show', 'set', 'retire']
        applied: StrictBool
        kinds: list[FlowKind]
        steps: list[FlowStep]
        changes: list[StrictStr]
    return FlowStepsAnswer


def _StepPlanAnswer() -> type[Declared]:
    class StepPlanAnswer(Declared):
        "What one step function's plan form answers at step 0: planned on its facts, off by the entry's config, or refused by name (2.5.0, item 2.2.0.5)."

        object_name = 'output_step_plan'
        step_function: Literal['plan', 'backup_process_started', 'backup_recover_full', 'backup_recover_diff', 'backup_recover_log', 'backup_started', 'backup_done', 'copy_started', 'copy_done', 'encrypt_started', 'encrypt_done', 'backup_plain_files_cleared', 'repository_upkeep', 'backup_process_done', 'restore_process_started', 'restore_copy', 'restore_metadata_before', 'restore_encryption_key', 'restore_full', 'restore_diff', 'restore_log', 'restore_chain', 'restore_import', 'restore_check', 'restore_metadata_after', 'restore_plain_files_cleared', 'restore_process_done']
        state: Literal['planned', 'off', 'refused']
        off_field: Annotated[StrictStr, NOT_BLANK] | None
        off_value: Annotated[StrictStr, NOT_BLANK] | None
        reason: Annotated[StrictStr, NOT_BLANK] | None
        facts: StepPlanFactsAnswer
    return StepPlanAnswer


def _StepPlanFactsAnswer() -> type[Declared]:
    class StepPlanFactsAnswer(Declared):
        "The facts a step's plan names what it acts on by (2.5.0, item 2.2.0.5)."

        object_name = 'output_step_plan_facts'
        kind: Annotated[StrictStr, NOT_BLANK] = None
        steps: Annotated[StrictInt, Field(ge=1)] = None
        backup_id: Annotated[StrictStr, NOT_BLANK] = None
        restore_id: Annotated[StrictStr, NOT_BLANK] = None
        server_id: Annotated[StrictStr, NOT_BLANK] = None
        job: Annotated[StrictStr, NOT_BLANK] = None
        level: Literal['full', 'diff', 'log'] = None
        script: Annotated[StrictStr, NOT_BLANK] = None
        databases: list[StrictStr] = None
        repository: Annotated[StrictStr, NOT_BLANK] = None
        repository_folder: StrictStr = None
        encrypt: StrictBool = None
        delete_source: StrictBool = None
        repository_check: StrictBool = None
        target: Annotated[StrictStr, NOT_BLANK] = None
        copies: StrictBool = None
        from_repository: StrictBool = None
        copy_only: StrictBool = None
        point_in_time: Annotated[StrictStr, NOT_BLANK] | None = None
        file_types: StrictStr = None
        files: list[StrictStr] = None
        phase: Literal['pre-database', 'post-database'] = None
        in_physical_backup: StrictBool = None
        replays: Annotated[StrictStr, NOT_BLANK] = None
        certificate: Annotated[StrictStr, NOT_BLANK] | None = None
        consistency: StrictBool = None
        open_steps: Annotated[StrictInt, Field(ge=0)] = None
    return StepPlanFactsAnswer


def _RunStepAnswer() -> type[Declared]:
    class RunStepAnswer(Declared):
        'What one step of a restore answers once it ran: its row of run_steps done, and what it did (2.5.0, item 2.2.0.5).'

        object_name = 'output_run_step'
        number: Annotated[StrictInt, Field(ge=0)]
        step: Annotated[StrictStr, NOT_BLANK]
        name: Annotated[StrictStr, NOT_BLANK]
        state: Literal['done']
        facts: dict[str, Any]
    return RunStepAnswer


#: object name -> (class name, its factory, the objects its fields refer to).
_FACTORIES: dict[str, tuple[str, Callable[[], type[Declared]], tuple[str, ...]]] = {
    'time_window': ('TimeWindow', _TimeWindow, ()),
    'notify': ('Notify', _Notify, ('notify_rule',)),
    'notify_rule': ('NotifyRule', _NotifyRule, ()),
    'output': ('Output', _Output, ()),
    'cmd_access': ('CmdAccess', _CmdAccess, ()),
    'sql_access': ('SqlAccess', _SqlAccess, ()),
    'cleanup_retention': ('CleanupRetention', _CleanupRetention, ()),
    'app_command': ('AppCommand', _AppCommand, ('time_window',)),
    'backup_entry': ('BackupEntry', _BackupEntry, ()),
    'backup_job': ('BackupJob', _BackupJob, ('time_window', 'cleanup_retention', 'notify')),
    'restore_entry': ('RestoreEntry', _RestoreEntry, ('time_window', 'cleanup_retention', 'notify', 'restore_space_check', 'integrity')),
    'integrity': ('Integrity', _Integrity, ()),
    'sql_command': ('SqlCommand', _SqlCommand, ()),
    'sql_target': ('SqlTarget', _SqlTarget, ('time_window', 'notify', 'output', 'sql_access')),
    'db_instance': ('DbInstance', _DbInstance, ('cmd_access', 'sql_access')),
    'dbabrain_node': ('DbabrainNode', _DbabrainNode, ()),
    'telegram_support_command': ('TelegramSupportCommand', _TelegramSupportCommand, ()),
    'telegram_cli_execute': ('TelegramCliExecute', _TelegramCliExecute, ()),
    'metric_definition': ('MetricDefinition', _MetricDefinition, ('time_window', 'metric_store_reads', 'metric_grader')),
    'metric_variant': ('MetricVariant', _MetricVariant, ()),
    'database_credential_group': ('DatabaseCredentialGroup', _DatabaseCredentialGroup, ()),
    'database_credential': ('DatabaseCredential', _DatabaseCredential, ()),
    'remote_credential_group': ('RemoteCredentialGroup', _RemoteCredentialGroup, ()),
    'remote_credential': ('RemoteCredential', _RemoteCredential, ()),
    'telegram_group': ('TelegramGroup', _TelegramGroup, ()),
    'telegram_user': ('TelegramUser', _TelegramUser, ()),
    'report_entry': ('ReportEntry', _ReportEntry, ('time_window',)),
    'webhost_app': ('WebhostApp', _WebhostApp, ()),
    'restore_space_check': ('RestoreSpaceCheck', _RestoreSpaceCheck, ()),
    'docker_db_connection': ('DockerDbConnection', _DockerDbConnection, ()),
    'store_config': ('StoreConfig', _StoreConfig, ('store_sqlite', 'store_postgresql', 'store_certificate_vault')),
    'store_sqlite': ('StoreSqlite', _StoreSqlite, ()),
    'store_postgresql': ('StorePostgresql', _StorePostgresql, ()),
    'store_certificate_vault': ('StoreCertificateVault', _StoreCertificateVault, ()),
    'telegram_settings': ('TelegramSettings', _TelegramSettings, ()),
    'telegram_bot': ('TelegramBot', _TelegramBot, ()),
    'backup_policy': ('BackupPolicy', _BackupPolicy, ()),
    'backup_policy_override': ('BackupPolicyOverride', _BackupPolicyOverride, ('backup_type_rule',)),
    'backup_type_rule': ('BackupTypeRule', _BackupTypeRule, ()),
    'capacity_defaults': ('CapacityDefaults', _CapacityDefaults, ()),
    'capacity_override': ('CapacityOverride', _CapacityOverride, ()),
    'restore_drill_defaults': ('RestoreDrillDefaults', _RestoreDrillDefaults, ()),
    'restore_drill_override': ('RestoreDrillOverride', _RestoreDrillOverride, ()),
    'maintenance_settings': ('MaintenanceSettings', _MaintenanceSettings, ()),
    'emergency_level': ('EmergencyLevel', _EmergencyLevel, ()),
    'emergency_operation': ('EmergencyOperation', _EmergencyOperation, ()),
    'importance_scale': ('ImportanceScale', _ImportanceScale, ()),
    'importance_override': ('ImportanceOverride', _ImportanceOverride, ()),
    'network_range': ('NetworkRange', _NetworkRange, ()),
    'ops_status_request': ('OpsStatusRequest', _OpsStatusRequest, ()),
    'sla_policy': ('SlaPolicy', _SlaPolicy, ()),
    'sla_notification': ('SlaNotification', _SlaNotification, ()),
    'sla_tier': ('SlaTier', _SlaTier, ()),
    'sla_tier_assignment': ('SlaTierAssignment', _SlaTierAssignment, ()),
    'sqlserver_instance_policy': ('SqlserverInstancePolicy', _SqlserverInstancePolicy, ('sqlserver_artifact_rule',)),
    'sqlserver_artifact_rule': ('SqlserverArtifactRule', _SqlserverArtifactRule, ()),
    'sre_config': ('SreConfig', _SreConfig, ('sre_settings',)),
    'sre_settings': ('SreSettings', _SreSettings, ()),
    'cli_response': ('CliResponse', _CliResponse, ()),
    'output_gate_report': ('GateReportAnswer', _GateReportAnswer, ()),
    'output_ask': ('AskAnswer', _AskAnswer, ()),
    'output_gate': ('GateAnswer', _GateAnswer, ()),
    'output_file_copy': ('FileCopyAnswer', _FileCopyAnswer, ()),
    'output_file_pack': ('FilePackAnswer', _FilePackAnswer, ()),
    'output_file_relay': ('FileRelayAnswer', _FileRelayAnswer, ()),
    'output_backup_pack': ('BackupPackAnswer', _BackupPackAnswer, ()),
    'output_file_pull_push': ('FilePullPushAnswer', _FilePullPushAnswer, ()),
    'output_build_digest': ('BuildDigestAnswer', _BuildDigestAnswer, ()),
    'output_file_checksum': ('FileChecksumAnswer', _FileChecksumAnswer, ('output_hashed_file',)),
    'output_copy_files': ('CopyFilesAnswer', _CopyFilesAnswer, ('output_copied_file',)),
    'output_backup_stop': ('BackupStopAnswer', _BackupStopAnswer, ('output_backup_stop_session',)),
    'output_backup_file_list': ('BackupFileListAnswer', _BackupFileListAnswer, ('output_backup_file_listing',)),
    'output_backup_file': ('BackupFileAnswer', _BackupFileAnswer, ()),
    'output_backup_prune': ('BackupPruneAnswer', _BackupPruneAnswer, ('output_judged_backup_file', 'output_verified_cleanup')),
    'output_file_delete': ('FileDeleteAnswer', _FileDeleteAnswer, ()),
    'output_folder_delete_empty': ('FolderDeleteEmptyAnswer', _FolderDeleteEmptyAnswer, ()),
    'output_folders_delete_empty': ('FoldersDeleteEmptyAnswer', _FoldersDeleteEmptyAnswer, ()),
    'output_read_file': ('ReadFileAnswer', _ReadFileAnswer, ()),
    'input_list_files': ('ListFilesRequest', _ListFilesRequest, ()),
    'output_list_files': ('ListFilesAnswer', _ListFilesAnswer, ('output_listed_file',)),
    'output_file_encrypt': ('FileEncryptAnswer', _FileEncryptAnswer, ()),
    'output_file_verify_encrypted': ('FileVerifyEncryptedAnswer', _FileVerifyEncryptedAnswer, ()),
    'output_file_fetch_decrypted': ('FileFetchDecryptedAnswer', _FileFetchDecryptedAnswer, ()),
    'output_file_decrypt_on_host': ('FileDecryptOnHostAnswer', _FileDecryptOnHostAnswer, ()),
    'output_file_delete_verified': ('FileDeleteVerifiedAnswer', _FileDeleteVerifiedAnswer, ()),
    'output_files_delete_verified': ('FilesDeleteVerifiedAnswer', _FilesDeleteVerifiedAnswer, ()),
    'output_database_list': ('DatabaseListAnswer', _DatabaseListAnswer, ()),
    'output_schema_list': ('SchemaListAnswer', _SchemaListAnswer, ()),
    'input_db_inspect': ('DbInspectRequest', _DbInspectRequest, ()),
    'output_table_info': ('TableInfoAnswer', _TableInfoAnswer, ()),
    'output_object_source': ('ObjectSourceAnswer', _ObjectSourceAnswer, ()),
    'output_db_activity': ('DbActivityAnswer', _DbActivityAnswer, ()),
    'output_query_plan': ('QueryPlanAnswer', _QueryPlanAnswer, ()),
    'output_job_list': ('JobListAnswer', _JobListAnswer, ()),
    'output_table_load': ('TableLoadAnswer', _TableLoadAnswer, ()),
    'output_describe_object': ('DescribeObjectAnswer', _DescribeObjectAnswer, ()),
    'output_due_check': ('DueCheckAnswer', _DueCheckAnswer, ()),
    'output_check_objects': ('CheckObjectsAnswer', _CheckObjectsAnswer, ()),
    'output_check_references': ('CheckReferencesAnswer', _CheckReferencesAnswer, ()),
    'output_config_migration': ('ConfigMigrationAnswer', _ConfigMigrationAnswer, ()),
    'output_postgresql_recovery': ('PostgresqlRecoveryAnswer', _PostgresqlRecoveryAnswer, ()),
    'output_container_state': ('ContainerStateAnswer', _ContainerStateAnswer, ()),
    'output_oracle_instance_state': ('OracleInstanceStateAnswer', _OracleInstanceStateAnswer, ()),
    'output_oracle_database_state': ('OracleDatabaseStateAnswer', _OracleDatabaseStateAnswer, ()),
    'output_oracle_newest_log_scn': ('OracleNewestLogScnAnswer', _OracleNewestLogScnAnswer, ()),
    'output_restore_step': ('RestoreStepAnswer', _RestoreStepAnswer, ('output_restore_step_run', 'output_postgresql_recovery', 'output_target_held')),
    'output_restore_key': ('RestoreKeyAnswer', _RestoreKeyAnswer, ()),
    'output_restore_metadata': ('RestoreMetadataAnswer', _RestoreMetadataAnswer, ()),
    'output_verify_restore': ('VerifyRestoreAnswer', _VerifyRestoreAnswer, ('output_verified_database',)),
    'output_backup_file_listing': ('BackupFileListingAnswer', _BackupFileListingAnswer, ()),
    'output_backup_stop_session': ('BackupStopSessionAnswer', _BackupStopSessionAnswer, ()),
    'output_copied_file': ('CopiedFileAnswer', _CopiedFileAnswer, ()),
    'output_hashed_file': ('HashedFileAnswer', _HashedFileAnswer, ()),
    'output_listed_file': ('ListedFileAnswer', _ListedFileAnswer, ()),
    'output_restored_to': ('RestoredToAnswer', _RestoredToAnswer, ()),
    'output_oracle_state': ('OracleStateAnswer', _OracleStateAnswer, ('output_oracle_instance_state', 'output_oracle_database_state')),
    'output_verified_database': ('VerifiedDatabaseAnswer', _VerifiedDatabaseAnswer, ('output_restored_to', 'output_postgresql_recovery', 'output_oracle_state')),
    'output_restore_step_run': ('RestoreStepRunAnswer', _RestoreStepRunAnswer, ('output_oracle_state',)),
    'output_target_held': ('TargetHeldAnswer', _TargetHeldAnswer, ()),
    'output_cleanup_kept': ('CleanupKeptAnswer', _CleanupKeptAnswer, ()),
    'output_cleanup_not_deleted': ('CleanupNotDeletedAnswer', _CleanupNotDeletedAnswer, ()),
    'output_staging_prune': ('StagingPruneAnswer', _StagingPruneAnswer, ('output_cleanup_kept', 'output_cleanup_not_deleted')),
    'output_cleanup_forced': ('CleanupForcedAnswer', _CleanupForcedAnswer, ()),
    'output_verified_cleanup': ('VerifiedCleanupAnswer', _VerifiedCleanupAnswer, ('output_cleanup_not_deleted', 'output_cleanup_kept', 'output_cleanup_forced')),
    'output_judged_backup_file': ('JudgedBackupFileAnswer', _JudgedBackupFileAnswer, ()),
    'output_prune_backups_job': ('PruneBackupsJobAnswer', _PruneBackupsJobAnswer, ('output_cleanup_kept', 'output_cleanup_forced', 'output_cleanup_not_deleted')),
    'output_prune_backups': ('PruneBackupsAnswer', _PruneBackupsAnswer, ('output_prune_backups_job',)),
    'output_scrub_file': ('ScrubFileAnswer', _ScrubFileAnswer, ()),
    'output_scrub_skipped': ('ScrubSkippedAnswer', _ScrubSkippedAnswer, ()),
    'output_scrub_pruned': ('ScrubPrunedAnswer', _ScrubPrunedAnswer, ()),
    'output_scrub_unhashed': ('ScrubUnhashedAnswer', _ScrubUnhashedAnswer, ()),
    'output_scrub_hashed_late': ('ScrubHashedLateAnswer', _ScrubHashedLateAnswer, ()),
    'output_scrub_discarded': ('ScrubDiscardedAnswer', _ScrubDiscardedAnswer, ()),
    'output_scrub_damaged': ('ScrubDamagedAnswer', _ScrubDamagedAnswer, ('output_scrub_file', 'output_chain_gap')),
    'output_chain_gap': ('ChainGapAnswer', _ChainGapAnswer, ()),
    'output_backup_scrub': ('BackupScrubAnswer', _BackupScrubAnswer, ('output_scrub_file', 'output_scrub_skipped', 'output_scrub_pruned', 'output_scrub_damaged', 'output_scrub_unhashed', 'output_scrub_hashed_late', 'output_scrub_discarded')),
    'output_late_checksum': ('LateChecksumAnswer', _LateChecksumAnswer, ()),
    'output_repository_counts': ('RepositoryCountsAnswer', _RepositoryCountsAnswer, ()),
    'output_repository_check': ('RepositoryCheckAnswer', _RepositoryCheckAnswer, ('output_repository_counts',)),
    'output_refused_backup_entry': ('RefusedBackupEntryAnswer', _RefusedBackupEntryAnswer, ()),
    'output_refused_entry_said': ('RefusedEntrySaidAnswer', _RefusedEntrySaidAnswer, ()),
    'output_refused_restore_entry': ('RefusedRestoreEntryAnswer', _RefusedRestoreEntryAnswer, ()),
    'output_refused_restore_said': ('RefusedRestoreSaidAnswer', _RefusedRestoreSaidAnswer, ()),
    'output_check_entries': ('CheckEntriesAnswer', _CheckEntriesAnswer, ('output_refused_backup_entry', 'output_refused_restore_entry')),
    'output_receipt_chain': ('ReceiptChainAnswer', _ReceiptChainAnswer, ()),
    'output_receipt_backup_file': ('ReceiptBackupFileAnswer', _ReceiptBackupFileAnswer, ('output_receipt_chain',)),
    'output_script_result': ('ScriptResultAnswer', _ScriptResultAnswer, ('output_restore_script_verified',)),
    'output_script_line': ('ScriptLineAnswer', _ScriptLineAnswer, ('output_receipt_backup_file', 'output_receipt_stop_step', 'output_receipt_restore_phase', 'output_script_result')),
    'output_receipt_stop_step': ('ReceiptStopStepAnswer', _ReceiptStopStepAnswer, ()),
    'output_receipt_restore_phase': ('ReceiptRestorePhaseAnswer', _ReceiptRestorePhaseAnswer, ()),
    'output_restore_script_verified': ('RestoreScriptVerifiedAnswer', _RestoreScriptVerifiedAnswer, ()),
    'output_restore_step_done': ('RestoreStepDoneAnswer', _RestoreStepDoneAnswer, ()),
    'output_restore_continued': ('RestoreContinuedAnswer', _RestoreContinuedAnswer, ()),
    'output_restore_landed': ('RestoreLandedAnswer', _RestoreLandedAnswer, ()),
    'output_restore_plain_deleted': ('RestorePlainDeletedAnswer', _RestorePlainDeletedAnswer, ()),
    'output_restore_staged_file': ('RestoreStagedFileAnswer', _RestoreStagedFileAnswer, ()),
    'output_restore_transferred': ('RestoreTransferredAnswer', _RestoreTransferredAnswer, ('output_restore_staged_file',)),
    'output_restore_by_id': ('RestoreByIdAnswer', _RestoreByIdAnswer, ('output_restore_step_done', 'output_restore_transferred', 'output_verify_restore', 'output_staging_prune', 'output_restore_landed', 'output_restore_continued', 'output_restore_plain_deleted')),
    'output_catalog_correct_rows': ('CatalogCorrectRowsAnswer', _CatalogCorrectRowsAnswer, ()),
    'output_catalog_correct': ('CatalogCorrectAnswer', _CatalogCorrectAnswer, ('output_catalog_correct_rows',)),
    'output_catalog_correct_run': ('CatalogCorrectRunAnswer', _CatalogCorrectRunAnswer, ()),
    'input_catalog_correct_run': ('CatalogCorrectRunRequest', _CatalogCorrectRunRequest, ()),
    'output_catalog_sign_existing': ('CatalogSignExistingAnswer', _CatalogSignExistingAnswer, ('output_signing_refusal',)),
    'input_catalog_sign_existing': ('CatalogSignExistingRequest', _CatalogSignExistingRequest, ()),
    'output_signing_refusal': ('SigningRefusalAnswer', _SigningRefusalAnswer, ()),
    'output_chain_coordinates_failed': ('ChainCoordinatesFailedAnswer', _ChainCoordinatesFailedAnswer, ()),
    'output_chain_coordinates_fill': ('ChainCoordinatesFillAnswer', _ChainCoordinatesFillAnswer, ('output_chain_coordinates_failed',)),
    'output_backup_adopted_run': ('BackupAdoptedRunAnswer', _BackupAdoptedRunAnswer, ('output_chain_coordinates_fill',)),
    'output_backup_adopt': ('BackupAdoptAnswer', _BackupAdoptAnswer, ('output_backup_adopted_run',)),
    'output_backup_catalogued': ('BackupCataloguedAnswer', _BackupCataloguedAnswer, ('output_chain_coordinates_fill',)),
    'output_backup_receipt': ('BackupReceiptAnswer', _BackupReceiptAnswer, ('output_backup_file',)),
    'output_unrecorded_run': ('UnrecordedRunAnswer', _UnrecordedRunAnswer, ()),
    'output_full_bases': ('FullBasesAnswer', _FullBasesAnswer, ('output_full_base',)),
    'output_full_base': ('FullBaseAnswer', _FullBaseAnswer, ()),
    'output_ransom_check': ('RansomCheckAnswer', _RansomCheckAnswer, ()),
    'output_backup_scrub_counted': ('BackupScrubCountedAnswer', _BackupScrubCountedAnswer, ()),
    'output_server_metadata_summary': ('ServerMetadataSummaryAnswer', _ServerMetadataSummaryAnswer, ()),
    'output_lockdown_engaged': ('LockdownEngagedAnswer', _LockdownEngagedAnswer, ()),
    'output_backup_run_metadata': ('BackupRunMetadataAnswer', _BackupRunMetadataAnswer, ('output_backup_adopt', 'output_backup_stop', 'output_backup_catalogued', 'output_chain_gap', 'output_ransom_check', 'output_backup_scrub_counted', 'output_server_metadata_summary', 'output_lockdown_engaged')),
    'output_restore_run_metadata': ('RestoreRunMetadataAnswer', _RestoreRunMetadataAnswer, ('output_restore_by_id',)),
    'output_retention_window': ('RetentionWindowAnswer', _RetentionWindowAnswer, ()),
    'output_retention_record': ('RetentionRecordAnswer', _RetentionRecordAnswer, ('output_retention_window',)),
    'output_rman_chain_record': ('RmanChainRecordAnswer', _RmanChainRecordAnswer, ()),
    'output_rman_chain_asked': ('RmanChainAskedAnswer', _RmanChainAskedAnswer, ()),
    'output_redo_thread': ('RedoThreadAnswer', _RedoThreadAnswer, ()),
    'output_redo_threads_record': ('RedoThreadsRecordAnswer', _RedoThreadsRecordAnswer, ('output_redo_thread',)),
    'output_plaintext_source': ('PlaintextSourceAnswer', _PlaintextSourceAnswer, ()),
    'output_tool_choice': ('ToolChoiceAnswer', _ToolChoiceAnswer, ()),
    'output_backup_database': ('BackupDatabaseAnswer', _BackupDatabaseAnswer, ('output_backup_file',)),
    'output_create_db_docker': ('CreateDbDockerAnswer', _CreateDbDockerAnswer, ()),
    'output_move_db_docker': ('MoveDbDockerAnswer', _MoveDbDockerAnswer, ()),
    'input_metric_batch': ('MetricBatchRequest', _MetricBatchRequest, ()),
    'output_metric_batch': ('MetricBatchAnswer', _MetricBatchAnswer, ()),
    'output_check_credentials': ('CheckCredentialsAnswer', _CheckCredentialsAnswer, ()),
    'output_run_sqlcmd': ('RunSqlcmdAnswer', _RunSqlcmdAnswer, ()),
    'input_backup_chain': ('BackupChainRequest', _BackupChainRequest, ()),
    'input_copy_backup_dir': ('CopyBackupDirRequest', _CopyBackupDirRequest, ('restore_space_check',)),
    'input_catalog_correct': ('CatalogCorrectRequest', _CatalogCorrectRequest, ()),
    'input_prepare_staging': ('PrepareStagingRequest', _PrepareStagingRequest, ('input_staging_chain', 'restore_space_check')),
    'input_staging_chain': ('StagingChainRequest', _StagingChainRequest, ()),
    'input_finish_staging': ('FinishStagingRequest', _FinishStagingRequest, ()),
    'output_prepare_staging': ('PrepareStagingAnswer', _PrepareStagingAnswer, ()),
    'output_finish_staging': ('FinishStagingAnswer', _FinishStagingAnswer, ()),
    'input_prune_staged_backups': ('PruneStagedBackupsRequest', _PruneStagedBackupsRequest, ()),
    'output_refused_command': ('RefusedCommandAnswer', _RefusedCommandAnswer, ()),
    'output_registration': ('RegistrationAnswer', _RegistrationAnswer, ('output',)),
    'output_config_edit': ('ConfigEditAnswer', _ConfigEditAnswer, ()),
    'output_secret_set': ('SecretSetAnswer', _SecretSetAnswer, ('output_plaintext_source',)),
    'output_secret_remove': ('SecretRemoveAnswer', _SecretRemoveAnswer, ()),
    'output_seal_ssh_key': ('SealSshKeyAnswer', _SealSshKeyAnswer, ()),
    'output_sealed_file': ('SealedFileAnswer', _SealedFileAnswer, ()),
    'input_entry_remove': ('EntryRemoveRequest', _EntryRemoveRequest, ()),
    'output_entry_remove': ('EntryRemoveAnswer', _EntryRemoveAnswer, ()),
    'input_credential_remove': ('CredentialRemoveRequest', _CredentialRemoveRequest, ()),
    'output_credential_remove': ('CredentialRemoveAnswer', _CredentialRemoveAnswer, ()),
    'input_instance_remove': ('InstanceRemoveRequest', _InstanceRemoveRequest, ()),
    'output_instance_remove': ('InstanceRemoveAnswer', _InstanceRemoveAnswer, ()),
    'input_report_server_remove': ('ReportServerRemoveRequest', _ReportServerRemoveRequest, ()),
    'output_report_server_remove': ('ReportServerRemoveAnswer', _ReportServerRemoveAnswer, ()),
    'output_ai_key': ('AiKeyAnswer', _AiKeyAnswer, ()),
    'output_key_request': ('KeyRequestAnswer', _KeyRequestAnswer, ()),
    'output_key_status': ('KeyStatusAnswer', _KeyStatusAnswer, ()),
    'output_run_sql': ('RunSqlAnswer', _RunSqlAnswer, ()),
    'output_run_cmd': ('RunCmdAnswer', _RunCmdAnswer, ('output_tool_choice',)),
    'output_trace_session': ('TraceSessionAnswer', _TraceSessionAnswer, ()),
    'output_db_status': ('DbStatusAnswer', _DbStatusAnswer, ()),
    'output_probe_host': ('ProbeHostAnswer', _ProbeHostAnswer, ()),
    'output_target_list': ('TargetListAnswer', _TargetListAnswer, ()),
    'output_inventory_summary': ('InventorySummaryAnswer', _InventorySummaryAnswer, ()),
    'output_self_status': ('SelfStatusAnswer', _SelfStatusAnswer, ('output_self_status_store',)),
    'output_self_status_store': ('SelfStatusStoreAnswer', _SelfStatusStoreAnswer, ()),
    'output_secret_check': ('SecretCheckAnswer', _SecretCheckAnswer, ()),
    'output_identifier_scan': ('IdentifierScanAnswer', _IdentifierScanAnswer, ()),
    'output_example_lift': ('ExampleLiftAnswer', _ExampleLiftAnswer, ()),
    'output_showcase': ('ShowcaseAnswer', _ShowcaseAnswer, ()),
    'output_compare_databases': ('CompareDatabasesAnswer', _CompareDatabasesAnswer, ()),
    'output_copy_schema': ('CopySchemaAnswer', _CopySchemaAnswer, ()),
    'input_authorize': ('AuthorizeRequest', _AuthorizeRequest, ()),
    'input_ask': ('AskRequest', _AskRequest, ()),
    'input_host_operation': ('HostOperationRequest', _HostOperationRequest, ()),
    'input_sqlserver_emergency': ('SqlserverEmergencyRequest', _SqlserverEmergencyRequest, ()),
    'input_sqlserver_patch': ('SqlserverPatchRequest', _SqlserverPatchRequest, ()),
    'input_sqlserver_instance': ('SqlserverInstanceRequest', _SqlserverInstanceRequest, ()),
    'input_file_transfer': ('FileTransferRequest', _FileTransferRequest, ()),
    'input_backup_pack': ('BackupPackRequest', _BackupPackRequest, ()),
    'input_build_digest': ('BuildDigestRequest', _BuildDigestRequest, ()),
    'input_file_checksum': ('FileChecksumRequest', _FileChecksumRequest, ()),
    'input_copy_files': ('CopyFilesRequest', _CopyFilesRequest, ()),
    'input_backup_stop': ('BackupStopRequest', _BackupStopRequest, ()),
    'input_backup_files': ('BackupFilesRequest', _BackupFilesRequest, ()),
    'input_file_delete': ('FileDeleteRequest', _FileDeleteRequest, ()),
    'input_folder_delete_empty': ('FolderDeleteEmptyRequest', _FolderDeleteEmptyRequest, ()),
    'input_folders_delete_empty': ('FoldersDeleteEmptyRequest', _FoldersDeleteEmptyRequest, ()),
    'input_read_file': ('ReadFileRequest', _ReadFileRequest, ()),
    'input_file_encrypt': ('FileEncryptRequest', _FileEncryptRequest, ()),
    'input_file_verify_encrypted': ('FileVerifyEncryptedRequest', _FileVerifyEncryptedRequest, ()),
    'input_file_fetch_decrypted': ('FileFetchDecryptedRequest', _FileFetchDecryptedRequest, ()),
    'input_file_decrypt_on_host': ('FileDecryptOnHostRequest', _FileDecryptOnHostRequest, ()),
    'input_file_delete_verified': ('FileDeleteVerifiedRequest', _FileDeleteVerifiedRequest, ()),
    'input_files_delete_verified': ('FilesDeleteVerifiedRequest', _FilesDeleteVerifiedRequest, ()),
    'input_catalog': ('CatalogRequest', _CatalogRequest, ()),
    'input_table_load': ('TableLoadRequest', _TableLoadRequest, ()),
    'input_describe_object': ('DescribeObjectRequest', _DescribeObjectRequest, ()),
    'input_due_check': ('DueCheckRequest', _DueCheckRequest, ()),
    'input_config_check': ('ConfigCheckRequest', _ConfigCheckRequest, ()),
    'input_config_migration': ('ConfigMigrationRequest', _ConfigMigrationRequest, ()),
    'input_restore_step': ('RestoreStepRequest', _RestoreStepRequest, ()),
    'input_remote_target': ('RemoteTargetRequest', _RemoteTargetRequest, ()),
    'input_restore_key': ('RestoreKeyRequest', _RestoreKeyRequest, ()),
    'input_restore_metadata': ('RestoreMetadataRequest', _RestoreMetadataRequest, ()),
    'input_verify_restore': ('VerifyRestoreRequest', _VerifyRestoreRequest, ()),
    'input_backup_database': ('BackupDatabaseRequest', _BackupDatabaseRequest, ()),
    'input_create_db_docker': ('CreateDbDockerRequest', _CreateDbDockerRequest, ()),
    'input_move_db_docker': ('MoveDbDockerRequest', _MoveDbDockerRequest, ()),
    'input_run_sqlcmd': ('RunSqlcmdRequest', _RunSqlcmdRequest, ()),
    'input_smb': ('SmbRequest', _SmbRequest, ()),
    'output_smb_list': ('SmbListAnswer', _SmbListAnswer, ()),
    'output_smb_get': ('SmbGetAnswer', _SmbGetAnswer, ()),
    'output_smb_delete': ('SmbDeleteAnswer', _SmbDeleteAnswer, ()),
    'output_smb_credential': ('SmbCredentialAnswer', _SmbCredentialAnswer, ()),
    'input_instance_add': ('InstanceAddRequest', _InstanceAddRequest, ()),
    'input_remote_credential_add': ('RemoteCredentialAddRequest', _RemoteCredentialAddRequest, ()),
    'input_sql_command_add': ('SqlCommandAddRequest', _SqlCommandAddRequest, ()),
    'input_sql_target_add': ('SqlTargetAddRequest', _SqlTargetAddRequest, ()),
    'input_add_sql': ('AddSqlRequest', _AddSqlRequest, ()),
    'input_metric_toggle': ('MetricToggleRequest', _MetricToggleRequest, ()),
    'input_metric_severity': ('MetricSeverityRequest', _MetricSeverityRequest, ()),
    'input_instance_active': ('InstanceActiveRequest', _InstanceActiveRequest, ()),
    'input_metric_env': ('MetricEnvRequest', _MetricEnvRequest, ()),
    'input_app_command_set': ('AppCommandSetRequest', _AppCommandSetRequest, ()),
    'input_secret_set': ('SecretSetRequest', _SecretSetRequest, ()),
    'input_secret_remove': ('SecretRemoveRequest', _SecretRemoveRequest, ()),
    'input_seal_ssh_key': ('SealSshKeyRequest', _SealSshKeyRequest, ()),
    'input_sealed_file': ('SealedFileRequest', _SealedFileRequest, ()),
    'input_ai_key': ('AiKeyRequest', _AiKeyRequest, ()),
    'input_key_request': ('KeyRequestRequest', _KeyRequestRequest, ()),
    'input_key_status': ('KeyStatusRequest', _KeyStatusRequest, ()),
    'input_run_sql': ('RunSqlRequest', _RunSqlRequest, ()),
    'input_run_cmd': ('RunCmdRequest', _RunCmdRequest, ()),
    'input_trace_session': ('TraceSessionRequest', _TraceSessionRequest, ()),
    'input_db_status': ('DbStatusRequest', _DbStatusRequest, ()),
    'input_probe_host': ('ProbeHostRequest', _ProbeHostRequest, ()),
    'input_listing': ('ListingRequest', _ListingRequest, ()),
    'input_self_status': ('SelfStatusRequest', _SelfStatusRequest, ()),
    'input_inventory_summary': ('InventorySummaryRequest', _InventorySummaryRequest, ()),
    'input_check_secret': ('CheckSecretRequest', _CheckSecretRequest, ()),
    'input_rotate_password': ('RotatePasswordRequest', _RotatePasswordRequest, ()),
    'input_identifier_scan': ('IdentifierScanRequest', _IdentifierScanRequest, ()),
    'input_secret_literals': ('SecretLiteralsRequest', _SecretLiteralsRequest, ()),
    'input_example_lift': ('ExampleLiftRequest', _ExampleLiftRequest, ()),
    'input_showcase': ('ShowcaseRequest', _ShowcaseRequest, ()),
    'input_compare_databases': ('CompareDatabasesRequest', _CompareDatabasesRequest, ()),
    'input_copy_schema': ('CopySchemaRequest', _CopySchemaRequest, ()),
    'webhost_settings': ('WebhostSettings', _WebhostSettings, ()),
    'monitor_user': ('MonitorUser', _MonitorUser, ()),
    'metric_store_reads': ('MetricStoreReads', _MetricStoreReads, ()),
    'metric_grader': ('MetricGrader', _MetricGrader, ()),
    'metric_collection': ('MetricCollection', _MetricCollection, ()),
    'reports_config': ('ReportsConfig', _ReportsConfig, ()),
    'backup_restore_config': ('BackupRestoreConfig', _BackupRestoreConfig, ()),
    'maintenance_policy': ('MaintenancePolicy', _MaintenancePolicy, ('maintenance_settings',)),
    'reference_entry': ('ReferenceEntry', _ReferenceEntry, ()),
    'reference_field': ('ReferenceField', _ReferenceField, ('reference_constraint',)),
    'reference_site': ('ReferenceSite', _ReferenceSite, ()),
    'reference_constraint': ('ReferenceConstraint', _ReferenceConstraint, ()),
    'ai_assist_settings': ('AiAssistSettings', _AiAssistSettings, ()),
    'ai_assist_price': ('AiAssistPrice', _AiAssistPrice, ()),
    'ai_assist_user': ('AiAssistUser', _AiAssistUser, ()),
    'mcp_tools_settings': ('McpToolsSettings', _McpToolsSettings, ('store_table_group', 'store_held_rows')),
    'store_table_group': ('StoreTableGroup', _StoreTableGroup, ()),
    'store_held_rows': ('StoreHeldRows', _StoreHeldRows, ()),
    'mcp_users_settings': ('McpUsersSettings', _McpUsersSettings, ('mcp_role', 'mcp_user')),
    'mcp_role': ('McpRole', _McpRole, ('mcp_grant',)),
    'mcp_user': ('McpUser', _McpUser, ('mcp_grant',)),
    'mcp_grant': ('McpGrant', _McpGrant, ('mcp_server_selector',)),
    'mcp_server_selector': ('McpServerSelector', _McpServerSelector, ()),
    'mcp_restore_entry_command': ('McpRestoreEntryCommand', _McpRestoreEntryCommand, ('mcp_restore_conditional_args',)),
    'mcp_restore_conditional_args': ('McpRestoreConditionalArgs', _McpRestoreConditionalArgs, ()),
    'input_init': ('InitRequest', _InitRequest, ()),
    'output_init': ('InitAnswer', _InitAnswer, ()),
    'input_guide': ('GuideRequest', _GuideRequest, ()),
    'output_guide': ('GuideAnswer', _GuideAnswer, ()),
    'input_encrypt_secret': ('EncryptSecretRequest', _EncryptSecretRequest, ()),
    'output_encrypt_secret': ('EncryptSecretAnswer', _EncryptSecretAnswer, ()),
    'input_export_data': ('ExportDataRequest', _ExportDataRequest, ()),
    'output_export_data': ('ExportDataAnswer', _ExportDataAnswer, ()),
    'input_import_data': ('ImportDataRequest', _ImportDataRequest, ()),
    'output_import_data': ('ImportDataAnswer', _ImportDataAnswer, ()),
    'flow_steps_seed': ('FlowStepsSeed', _FlowStepsSeed, ('flow_step', 'flow_kind')),
    'flow_step': ('FlowStep', _FlowStep, ()),
    'flow_kind': ('FlowKind', _FlowKind, ('flow_kind_match', 'flow_kind_step')),
    'flow_kind_match': ('FlowKindMatch', _FlowKindMatch, ()),
    'flow_kind_step': ('FlowKindStep', _FlowKindStep, ()),
    'run_step': ('RunStep', _RunStep, ()),
    'input_flow_steps': ('FlowStepsRequest', _FlowStepsRequest, ('flow_step', 'flow_kind')),
    'output_flow_steps': ('FlowStepsAnswer', _FlowStepsAnswer, ('flow_kind', 'flow_step')),
    'output_step_plan': ('StepPlanAnswer', _StepPlanAnswer, ('output_step_plan_facts',)),
    'output_step_plan_facts': ('StepPlanFactsAnswer', _StepPlanFactsAnswer, ()),
    'output_run_step': ('RunStepAnswer', _RunStepAnswer, ()),
}

#: A command's request object and its answer object - what ``common.cli`` holds each call to.
COMMAND_REQUESTS: dict[str, str] = {
    'add-sql': 'input_add_sql',
    'ai-key': 'input_ai_key',
    'app-command-set': 'input_app_command_set',
    'ask': 'input_ask',
    'authorize': 'input_authorize',
    'backup-chain': 'input_backup_chain',
    'backup-database': 'input_backup_database',
    'backup-stop': 'input_backup_stop',
    'build-digest': 'input_build_digest',
    'build-showcase': 'input_showcase',
    'check-credentials': 'input_config_check',
    'check-identifiers': 'input_identifier_scan',
    'check-objects': 'input_config_check',
    'check-references': 'input_config_check',
    'check-secret': 'input_check_secret',
    'check-secret-literals': 'input_secret_literals',
    'compare-databases': 'input_compare_databases',
    'copy-backup-dir': 'input_copy_backup_dir',
    'copy-files': 'input_copy_files',
    'copy-schema': 'input_copy_schema',
    'create-db-docker': 'input_create_db_docker',
    'create-table-from-xlsx': 'input_table_load',
    'credential-remove': 'input_credential_remove',
    'db-activity': 'input_db_inspect',
    'db-status': 'input_db_status',
    'decrypt-on-host': 'input_file_decrypt_on_host',
    'delete-empty-folder': 'input_folder_delete_empty',
    'delete-empty-folders': 'input_folders_delete_empty',
    'delete-file': 'input_file_delete',
    'delete-files': 'input_file_delete',
    'delete-verified-file': 'input_file_delete_verified',
    'delete-verified-files': 'input_files_delete_verified',
    'describe-object': 'input_describe_object',
    'disable-job': 'input_sqlserver_emergency',
    'due-check': 'input_due_check',
    'encrypt-file': 'input_file_encrypt',
    'encrypt-secret': 'input_encrypt_secret',
    'entry-remove': 'input_entry_remove',
    'export-data': 'input_export_data',
    'fetch-decrypted-file': 'input_file_fetch_decrypted',
    'fetch-file': 'input_file_transfer',
    'file-checksum': 'input_file_checksum',
    'finish-staging': 'input_finish_staging',
    'guide': 'input_guide',
    'host-facts': 'input_host_operation',
    'host-restart': 'input_host_operation',
    'host-service': 'input_host_operation',
    'host-updates': 'input_host_operation',
    'import-data': 'input_import_data',
    'init': 'input_init',
    'instance-active': 'input_instance_active',
    'instance-add': 'input_instance_add',
    'instance-remove': 'input_instance_remove',
    'inventory-summary': 'input_inventory_summary',
    'key-renew': 'input_key_request',
    'key-request': 'input_key_request',
    'key-status': 'input_key_status',
    'kill-spid': 'input_sqlserver_emergency',
    'lift-example': 'input_example_lift',
    'list-backup-files': 'input_backup_files',
    'list-databases': 'input_catalog',
    'list-files': 'input_list_files',
    'list-jobs': 'input_catalog',
    'list-schemas': 'input_catalog',
    'list-targets': 'input_listing',
    'metric-batch': 'input_metric_batch',
    'metric-env': 'input_metric_env',
    'metric-severity': 'input_metric_severity',
    'metric-toggle': 'input_metric_toggle',
    'move-db-docker': 'input_move_db_docker',
    'object-source': 'input_db_inspect',
    'pack-backup': 'input_backup_pack',
    'pack-files': 'input_file_transfer',
    'prepare-staging': 'input_prepare_staging',
    'probe-host': 'input_probe_host',
    'prune-backup-files': 'input_backup_files',
    'prune-staged-backups': 'input_prune_staged_backups',
    'pull-file': 'input_backup_pack',
    'push-file': 'input_backup_pack',
    'query-plan': 'input_db_inspect',
    'read-file': 'input_read_file',
    'relay-file': 'input_file_transfer',
    'remote-credential-add': 'input_remote_credential_add',
    'report-server-remove': 'input_report_server_remove',
    'restore-diff': 'input_restore_step',
    'restore-full': 'input_restore_step',
    'restore-key': 'input_restore_key',
    'restore-log': 'input_restore_step',
    'restore-metadata': 'input_restore_metadata',
    'rotate-password': 'input_rotate_password',
    'run-cmd': 'input_run_cmd',
    'run-sql': 'input_run_sql',
    'run-sqlcmd': 'input_run_sqlcmd',
    'seal-ssh-key': 'input_seal_ssh_key',
    'sealed-file': 'input_sealed_file',
    'secret-remove': 'input_secret_remove',
    'secret-set': 'input_secret_set',
    'self-status': 'input_self_status',
    'send-file': 'input_file_transfer',
    'shrink-log': 'input_sqlserver_emergency',
    'smb-credential': 'input_smb',
    'smb-delete': 'input_smb',
    'smb-get': 'input_smb',
    'smb-list': 'input_smb',
    'sql-command-add': 'input_sql_command_add',
    'sql-target-add': 'input_sql_target_add',
    'sqlserver-apply-cu': 'input_sqlserver_patch',
    'sqlserver-export-instance': 'input_sqlserver_instance',
    'sqlserver-precheck': 'input_sqlserver_patch',
    'sqlserver-replay-instance': 'input_sqlserver_instance',
    'sqlserver-verify-build': 'input_sqlserver_patch',
    'sqlserver-verify-instance': 'input_sqlserver_instance',
    'standardize-field-names': 'input_config_migration',
    'start-job': 'input_sqlserver_emergency',
    'table-info': 'input_db_inspect',
    'trace-session': 'input_trace_session',
    'upgrade-config': 'input_config_migration',
    'verify-encrypted-file': 'input_file_verify_encrypted',
    'verify-restore': 'input_verify_restore',
}
COMMAND_ANSWERS: dict[str, str] = {
    'add-sql': 'output_registration',
    'ai-key': 'output_ai_key',
    'app-command-set': 'output_config_edit',
    'ask': 'output_ask',
    'authorize': 'output_gate_report',
    'backup-chain': 'output_refused_command',
    'backup-database': 'output_backup_database',
    'backup-stop': 'output_backup_stop',
    'build-digest': 'output_build_digest',
    'build-showcase': 'output_showcase',
    'check-credentials': 'output_check_credentials',
    'check-identifiers': 'output_identifier_scan',
    'check-objects': 'output_check_objects',
    'check-references': 'output_check_references',
    'check-secret': 'output_secret_check',
    'check-secret-literals': 'output_identifier_scan',
    'compare-databases': 'output_compare_databases',
    'copy-backup-dir': 'output_refused_command',
    'copy-files': 'output_copy_files',
    'copy-schema': 'output_copy_schema',
    'create-db-docker': 'output_create_db_docker',
    'create-table-from-xlsx': 'output_table_load',
    'credential-remove': 'output_credential_remove',
    'db-activity': 'output_db_activity',
    'db-status': 'output_db_status',
    'decrypt-on-host': 'output_file_decrypt_on_host',
    'delete-empty-folder': 'output_folder_delete_empty',
    'delete-empty-folders': 'output_folders_delete_empty',
    'delete-file': 'output_file_delete',
    'delete-files': 'output_refused_command',
    'delete-verified-file': 'output_file_delete_verified',
    'delete-verified-files': 'output_files_delete_verified',
    'describe-object': 'output_describe_object',
    'disable-job': 'output_gate_report',
    'due-check': 'output_due_check',
    'encrypt-file': 'output_file_encrypt',
    'encrypt-secret': 'output_encrypt_secret',
    'entry-remove': 'output_entry_remove',
    'export-data': 'output_export_data',
    'fetch-decrypted-file': 'output_file_fetch_decrypted',
    'fetch-file': 'output_file_copy',
    'file-checksum': 'output_file_checksum',
    'finish-staging': 'output_finish_staging',
    'guide': 'output_guide',
    'host-facts': 'output_gate_report',
    'host-restart': 'output_gate_report',
    'host-service': 'output_gate_report',
    'host-updates': 'output_gate_report',
    'import-data': 'output_import_data',
    'init': 'output_init',
    'instance-active': 'output_config_edit',
    'instance-add': 'output_registration',
    'instance-remove': 'output_instance_remove',
    'inventory-summary': 'output_inventory_summary',
    'key-renew': 'output_key_request',
    'key-request': 'output_key_request',
    'key-status': 'output_key_status',
    'kill-spid': 'output_gate_report',
    'lift-example': 'output_example_lift',
    'list-backup-files': 'output_backup_file_list',
    'list-databases': 'output_database_list',
    'list-files': 'output_list_files',
    'list-jobs': 'output_job_list',
    'list-schemas': 'output_schema_list',
    'list-targets': 'output_target_list',
    'metric-batch': 'output_metric_batch',
    'metric-env': 'output_config_edit',
    'metric-severity': 'output_config_edit',
    'metric-toggle': 'output_config_edit',
    'move-db-docker': 'output_move_db_docker',
    'object-source': 'output_object_source',
    'pack-backup': 'output_backup_pack',
    'pack-files': 'output_file_pack',
    'prepare-staging': 'output_prepare_staging',
    'probe-host': 'output_probe_host',
    'prune-backup-files': 'output_backup_prune',
    'prune-staged-backups': 'output_refused_command',
    'pull-file': 'output_file_pull_push',
    'push-file': 'output_file_pull_push',
    'query-plan': 'output_query_plan',
    'read-file': 'output_read_file',
    'relay-file': 'output_file_relay',
    'remote-credential-add': 'output_registration',
    'report-server-remove': 'output_report_server_remove',
    'restore-diff': 'output_restore_step',
    'restore-full': 'output_restore_step',
    'restore-key': 'output_restore_key',
    'restore-log': 'output_restore_step',
    'restore-metadata': 'output_restore_metadata',
    'rotate-password': 'output_secret_check',
    'run-cmd': 'output_run_cmd',
    'run-sql': 'output_run_sql',
    'run-sqlcmd': 'output_run_sqlcmd',
    'seal-ssh-key': 'output_seal_ssh_key',
    'sealed-file': 'output_sealed_file',
    'secret-remove': 'output_secret_remove',
    'secret-set': 'output_secret_set',
    'self-status': 'output_self_status',
    'send-file': 'output_file_copy',
    'shrink-log': 'output_gate_report',
    'smb-credential': 'output_smb_credential',
    'smb-delete': 'output_smb_delete',
    'smb-get': 'output_smb_get',
    'smb-list': 'output_smb_list',
    'sql-command-add': 'output_registration',
    'sql-target-add': 'output_registration',
    'sqlserver-apply-cu': 'output_gate_report',
    'sqlserver-export-instance': 'output_gate_report',
    'sqlserver-precheck': 'output_gate_report',
    'sqlserver-replay-instance': 'output_gate_report',
    'sqlserver-verify-build': 'output_gate_report',
    'sqlserver-verify-instance': 'output_gate_report',
    'standardize-field-names': 'output_config_migration',
    'start-job': 'output_gate_report',
    'table-info': 'output_table_info',
    'trace-session': 'output_trace_session',
    'upgrade-config': 'output_config_migration',
    'verify-encrypted-file': 'output_file_verify_encrypted',
    'verify-restore': 'output_verify_restore',
}

MODELS: Mapping[str, type[Declared]] = Models(_FACTORIES, globals())
