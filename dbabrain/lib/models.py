# A field names the model of its child object, which is built later by its own factory: the name is found in this
# module's namespace when the class builds (model_rules.Models), never at import - so it is undefined to a linter.
# ruff: noqa: F821
"""Every shared object as a strict pydantic model - GENERATED, do not edit.

Rendered from ``shared_config_objects.json`` by ``dbabrain.lib.request_types.render_models`` and held to it by
``tests/lib/test_the_models_are_the_reference_rendered.py``. Change the reference, then write this file again with
``python -m dbabrain.control.cli request-types --write``. What the models share - strict, closed, failing by
name, and the readings they deliberately leave out - is ``dbabrain.lib.model_rules``.

``MODELS`` maps each object's name in the reference to its class, built the first time it is asked for;
``COMMAND_REQUESTS`` / ``COMMAND_ANSWERS`` name each ``common.cli`` command's request and answer objects, and
``MCP_REQUESTS`` / ``MCP_ANSWERS`` each MCP tool's own, where the reference declares one (``mcp_tools``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Annotated, Any, ClassVar, Literal

from pydantic import Field, JsonValue, StrictBool, StrictFloat, StrictInt, StrictStr

from dbabrain.lib.model_rules import NOT_BLANK, UNIQUE, Declared, Models, checked_by, map_of



def _TimeWindow() -> type[Declared]:
    class TimeWindow(Declared):
        'When something may run, how often, and how long it may take.'

        object_name = 'time_window'
        from_year: Annotated[StrictInt, Field(ge=1970, le=9999)] | None = Field(default=None, description='First calendar year the schedule is allowed in.')
        to_year: Annotated[StrictInt, Field(ge=1970, le=9999)] | None = Field(default=None, description='Last calendar year. Retires a one-off without deleting the record that explains it.')
        from_month: Annotated[StrictInt, Field(ge=1, le=12)] | None = Field(default=None, description='First month of the year the schedule is allowed in.')
        to_month: Annotated[StrictInt, Field(ge=1, le=12)] | None = Field(default=None, description='Last month. from 11 to 2 is the winter.')
        from_day: Annotated[StrictInt, Field(ge=1, le=31)] | None = Field(default=None, description="First day OF THE MONTH. There is no weekday dimension: 'weekends only' cannot be said here.")
        to_day: Annotated[StrictInt, Field(ge=1, le=31)] | None = Field(default=None, description='Last day of the month.')
        from_hour: Annotated[StrictInt, Field(ge=0, le=23)] | None = Field(default=None, description="First hour of the day. The field the estate actually schedules by, and the one whose meaning moves with the node's timezone.")
        to_hour: Annotated[StrictInt, Field(ge=0, le=23)] | None = Field(default=None, description="Last hour. 23 is the idiom for 'all day'; 0 means midnight alone, which is how a schedule fires once a day by accident.")
        from_minute: Annotated[StrictInt, Field(ge=0, le=59)] | None = Field(default=None, description='First minute of the hour. Narrows an hour window; it does not pin a run to a minute, because due-ness is still repeat_interval elapsed and the scheduler only looks on its own sweep.')
        to_minute: Annotated[StrictInt, Field(ge=0, le=59)] | None = Field(default=None, description='Last minute of the hour.')
        repeat_interval: Annotated[StrictInt, Field(ge=-1)] | None = Field(default=None, description='Seconds between STARTS after a run that did not fail. 300 with a task that takes 240 means the next start is about 60 seconds after it finishes - 45 in fact, because of the grace in the rule above.')
        retry_interval: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Seconds between starts after a run that ended in error/timeout/fail/failed/failure. Set it BELOW repeat_interval to retry a failure sooner than the normal schedule.')
        timeout: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Seconds a run may take before it is killed. Set it above the SLOWEST thing inside the command and below repeat_interval.')
        weekdays: Annotated[list[Literal[1, 2, 3, 4, 5, 6, 7]], UNIQUE] | None = Field(default=None, description="Which days of the week the record may run on. The one field that is a SET rather than a from_/to_ pair, because a pair cannot say 'Monday and Thursday'.")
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
        enabled: StrictBool = Field(default=None, description='Whether this stream notifies.')
        telegram_chat: StrictStr | None = Field(default=None, description='The routing LEVEL this stream sends at - not a chat id. The level is looked up in the level -> chat map; a level with no chat does not send, which is how a stream is muted.')
        chat_id: StrictStr | None = Field(default=None, description='One specific chat, for the rare case that needs one. Prefer telegram_chat.')
    return NotifyRule


def _Output() -> type[Declared]:
    class Output(Declared):
        'What a scheduled SQL task does with its result set: nothing, rows in the chat, or a file.'

        object_name = 'output'
        f_format: Literal['none', 'plain', 'xlsx', 'csv', 'txt', 'xml', 'json', ''] | None = Field(default=None, alias='format', description='none = status only. plain = the rows pasted into messages (~30 rows each). The rest = ONE file sent as one Telegram document - the quiet choice for a result longer than a few dozen rows.')
        telegram_chat: StrictStr | None = Field(default=None, description='Which chat receives the rows or the file. Separate from notify: the run log and the deliverable may go to different chats.')
        chat_id: StrictStr | None = Field(default=None, description='One specific chat, for the rare case that needs one. Prefer telegram_chat.')
        max_rows: Annotated[StrictInt, Field(ge=1, le=5000)] | None = Field(default=None, description='How many rows of each result set a plain target fetches. The chat is shown the first 100 of them and told how many there were; a file format is not limited by it.')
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
        winrm_auth: Literal['negotiate', 'ntlm', 'kerberos', 'credssp', 'basic', ''] | None = None
        cert_validation: StrictBool | None = None
        smb_min_protocol: Literal['NT1', 'SMB2', 'SMB2_02', 'SMB2_10', 'SMB3', 'SMB3_00', 'SMB3_02', 'SMB3_11', ''] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
        command_timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
        output_after_exit_seconds: Annotated[StrictFloat, Field(ge=0, le=600)] | None = None
        credential_name: StrictStr | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        password_ref: StrictStr | None = None
        key_passphrase: StrictStr | None = None
        run_as: Literal['login', 'root', 'administrator'] | None = None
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
        on_standby: StrictBool
        beside_another_node: StrictBool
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
        oracle_rman_configure: Literal['apply', 'skip'] | None = None
        backup_files_readable_by: Literal['owner', 'group', 'everyone'] | None = None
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
        source_jobs_enabled: StrictBool = None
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
        credential_name: Annotated[StrictStr, NOT_BLANK]
        time_window: TimeWindow | None = None
        active: StrictBool | None = None
        notify: Notify
        output: Output
        sql_access: SqlAccess | None = None
        note: StrictStr | None = None
    return SqlTarget


def _SqlStoredResult() -> type[Declared]:
    class SqlStoredResult(Declared):
        "How large a result a SQL task run's row in the store keeps."

        object_name = 'sql_stored_result'
        max_bytes: Annotated[StrictInt, Field(ge=0)] = None
    return SqlStoredResult


def _DbInstance() -> type[Declared]:
    class DbInstance(Declared):
        'One machine or database instance in the inventory: how to reach it, what it is, and what runs against it.'

        object_name = 'db_instance'
        server_id: Annotated[StrictStr, NOT_BLANK]
        site: Annotated[StrictStr, NOT_BLANK]
        environment: Annotated[StrictStr, NOT_BLANK]
        system: Annotated[StrictStr, NOT_BLANK] | None = None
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
        report_policy: Annotated[dict[str, Any], checked_by('dbabrain.lib.report_policy.problems')] | None = None
        reports: dict[str, Any] | StrictBool | None = None
        cmd_access: CmdAccess | None = None
        sql_access: SqlAccess | None = None
        container_name: StrictStr | None = None
        target_id: StrictStr | None = None
        sqlserver_driver: StrictStr | None = None
        sqlserver_tls_verify: StrictBool = None
        sqlserver_encrypt: Literal['prefer', 'require'] = None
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
        store_admin_only: StrictBool = None
        max_unpacked_mb: Annotated[StrictInt, Field(ge=1)] | None = None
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
        level_given_at: Annotated[StrictStr, NOT_BLANK] = None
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
        repeat_after_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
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
        enabled: StrictBool = Field(description='Measure before copying.')
        factor: Annotated[StrictFloat, Field(ge=1)] = Field(default=None, description='Free space needed = bytes to copy x factor.')
        on_unknown: Literal['refuse', 'proceed'] = Field(default=None, description='What to do when a number could not be read.')
        measure_restore: StrictBool = Field(default=None, description='Also measure the database each restore builds, before its first RESTORE: the files the backup says it holds, less the files it overwrites, against the free space of the data volume - free >= added x factor, a measurement that cannot be made held to on_unknown.')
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
        sql_runs_archive_after_seconds: Annotated[StrictInt, Field(ge=1)] = None
        metric_results_archive_after_seconds: Annotated[StrictInt, Field(ge=1)] = None
        sla_results_archive_after_seconds: Annotated[StrictInt, Field(ge=1)] = None
        target_health_archive_after_seconds: Annotated[StrictInt, Field(ge=1)] = None
        scheduler_lease: StoreSchedulerLease = None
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


def _StoreSchedulerLease() -> type[Declared]:
    class StoreSchedulerLease(Declared):
        'The scheduler lease: one node schedules at a time, and the other takes over when it stops (2.7).'

        object_name = 'store_scheduler_lease'
        lease_seconds: Annotated[StrictInt, Field(ge=1)]
        renew_seconds: Annotated[StrictInt, Field(ge=1)]
        handover_wait_seconds: Annotated[StrictInt, Field(ge=0)]
        service_leave_seconds: Annotated[StrictInt, Field(ge=0)] = None
        held_runs_again_seconds: Annotated[StrictInt, Field(ge=60)] = None
    return StoreSchedulerLease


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
        question_timeout_seconds: Annotated[StrictInt, Field(ge=60)] = None
        pending_level_seconds: Annotated[StrictInt, Field(ge=1)] = None
        process_seconds: Annotated[StrictInt, Field(ge=1)] = None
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
        evidence_late_after_intervals: Annotated[StrictFloat, Field(ge=1)]
        evidence_late_status: Literal['WARNING', 'CRITICAL']
        catalog_unread_status: Literal['WARNING', 'CRITICAL']
        copy_failed_status: Literal['WARNING', 'CRITICAL']
        system_databases: list[StrictStr]
        system_databases_at_most: Literal['OK', 'WARNING', 'CRITICAL']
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
        'How old a successful restore drill may be and still count as proof, and what a database never restored is worth.'

        object_name = 'restore_drill_defaults'
        max_age_hours: Annotated[StrictFloat, Field(ge=1)]
        never_drilled_status: Literal['WARNING', 'CRITICAL']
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
        not_applicable_values: list[StrictStr] | None = None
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
        report_only: StrictBool | None = None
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
        replace_mode: Literal['posix-rename', 'remove+rename', 'move-item', ''] | None = None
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
        mtime_utc: StrictStr | None = None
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
        host: HostBlockRequest | None = None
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
        secrets: dict[str, Any] | None = None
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
        log_number: Annotated[StrictInt, Field(ge=0, le=99)] | None = None
        search: StrictStr | None = None
        note: StrictStr | None = None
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
        'Whether a PostgreSQL cluster has left recovery, as the server answered it (2.2).'

        object_name = 'output_postgresql_recovery'
        in_recovery: StrictBool
        replay_paused: StrictBool
        databases: Annotated[StrictInt, Field(ge=0)]
        server_warning: Annotated[StrictStr, NOT_BLANK] | None = None
    return PostgresqlRecoveryAnswer


def _ContainerStateAnswer() -> type[Declared]:
    class ContainerStateAnswer(Declared):
        "A Docker container's state as docker inspect answers it (2.2)."

        object_name = 'output_container_state'
        status: Literal['created', 'running', 'paused', 'restarting', 'removing', 'exited', 'dead']
        restart_count: Annotated[StrictInt, Field(ge=0)]
    return ContainerStateAnswer


def _OracleInstanceStateAnswer() -> type[Declared]:
    class OracleInstanceStateAnswer(Declared):
        'An Oracle instance as v$instance says it is, after a restore step (2.2).'

        object_name = 'output_oracle_instance_state'
        instance_name: Annotated[StrictStr, NOT_BLANK]
        status: Literal['STARTED', 'MOUNTED', 'OPEN', 'OPEN MIGRATE']
    return OracleInstanceStateAnswer


def _OracleDatabaseStateAnswer() -> type[Declared]:
    class OracleDatabaseStateAnswer(Declared):
        'An Oracle database as v$database says it is, after a restore step (2.2); none in NOMOUNT.'

        object_name = 'output_oracle_database_state'
        name: Annotated[StrictStr, NOT_BLANK]
        open_mode: Literal['MOUNTED', 'READ WRITE', 'READ ONLY', 'READ ONLY WITH APPLY', 'MIGRATE']
        database_role: Literal['PRIMARY', 'PHYSICAL STANDBY', 'LOGICAL STANDBY', 'SNAPSHOT STANDBY', 'FAR SYNC']
        dbid: Annotated[StrictInt, Field(ge=0)]
    return OracleDatabaseStateAnswer


def _OracleNewestLogScnAnswer() -> type[Declared]:
    class OracleNewestLogScnAnswer(Declared):
        'The SCN the newest archived-log backup under a folder reaches, as the source database answers it (2.2).'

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
        "A stored backup file whose run's hash step failed, read again only past its entry's late_hash_window_seconds: deleted at its source unproven, never offloaded."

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
        written: StrictStr = None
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
        "A database a restore took up from this entry's own unfinished run."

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
        'Where one restored database stopped, as the target recorded it, against what the plan asked.'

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
        last_kind: StrictStr = None
        last_file: StrictStr = None
        still_until: StrictStr = None
        still_logs: Annotated[StrictInt, Field(ge=0)] = None
        planned: StrictBool = None
        engine: StrictStr = None
    return RestoreLandedAnswer


def _RestorePlainDeletedAnswer() -> type[Declared]:
    class RestorePlainDeletedAnswer(Declared):
        'The staged copies a restore deleted once it worked - decrypted or plain.'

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
        'What restore-by-id did: a restore run, or a copy only (2.2). Its dry run answers another object.'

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
        'What catalog-correct wrote, or would write (2.1).'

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
        'What catalog-correct-run wrote, or would write, and what in the store proves it (2.5.0).'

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
        'What the signing of the rows written before signed, signed as found and refused (backup_restore catalog-sign-existing).'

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
        'The signing of the rows written before the catalog signed, asked once per node (backup_restore catalog-sign-existing).'

        object_name = 'input_catalog_sign_existing'
        by: Annotated[StrictStr, NOT_BLANK]
        apply: StrictBool = None
    return CatalogSignExistingRequest


def _SigningRefusalAnswer() -> type[Declared]:
    class SigningRefusalAnswer(Declared):
        'One row the signing of the rows written before refused, and why.'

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
        "Where each file of a run sits in its engine's log sequence, and when its backup began and ended, asked of the source and written where the row has none (2.1.0)."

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
        'One dead run of the entry, recorded as its own backup run with what it wrote (2.2).'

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
        "What a backup run took in of its entry's runs that died before cataloguing what they wrote (2.2)."

        object_name = 'output_backup_adopt'
        dead: Annotated[StrictInt, Field(ge=0)]
        adopted: list[BackupAdoptedRunAnswer]
        waiting: list[StrictStr]
        not_given: list[StrictStr]
        error: StrictStr = None
    return BackupAdoptAnswer


def _BackupCataloguedAnswer() -> type[Declared]:
    class BackupCataloguedAnswer(Declared):
        'What a backup run put in the catalog (0.34.0).'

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
        "The whole of what a backup run's script said it wrote, kept when the catalog could not be written (2.5.0)."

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
        'What became of a backup run the catalog holds no file of, when a later backup reached it (2.5.0).'

        object_name = 'output_unrecorded_run'
        outcome: Literal['recorded', 'waiting', 'abandoned']
        tier: Literal['', 'late_hash', 'receipt_match', '']
        age_seconds: Annotated[StrictInt, Field(ge=0)] | None
        files: Annotated[StrictInt, Field(ge=0)]
        why: Annotated[StrictStr, NOT_BLANK]
    return UnrecordedRunAnswer


def _FullBasesAnswer() -> type[Declared]:
    class FullBasesAnswer(Declared):
        'The full each database of a differential stands on, read before it runs (2.5.0).'

        object_name = 'output_full_bases'
        databases: list[FullBaseAnswer]
    return FullBasesAnswer


def _FullBaseAnswer() -> type[Declared]:
    class FullBaseAnswer(Declared):
        "Whether the full one database's next differential stands on is still held (2.5.0)."

        object_name = 'output_full_base'
        database: Annotated[StrictStr, NOT_BLANK]
        state: Literal['whole', 'lost', 'unsure']
        why: Annotated[StrictStr, NOT_BLANK]
    return FullBaseAnswer


def _RansomCheckAnswer() -> type[Declared]:
    class RansomCheckAnswer(Declared):
        'Whether a backup folder holds a ransomware marker (2.2).'

        object_name = 'output_ransom_check'
        checked: StrictBool
        markers: list[StrictStr]
        error: StrictStr | None
    return RansomCheckAnswer


def _BackupScrubCountedAnswer() -> type[Declared]:
    class BackupScrubCountedAnswer(Declared):
        "A backup run's rolling scrub, counted: the lists are in output_backup_scrub."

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
        left_out: list[StrictStr] = None
    return ServerMetadataSummaryAnswer


def _BackupLeftOutAnswer() -> type[Declared]:
    class BackupLeftOutAnswer(Declared):
        'What the retry of a failed backup run leaves out, and what the next run is counted from.'

        object_name = 'output_backup_left_out'
        databases: list[BackupTakenDatabaseAnswer]
        counted_from: Annotated[StrictStr, NOT_BLANK] | None
    return BackupLeftOutAnswer


def _BackupTakenDatabaseAnswer() -> type[Declared]:
    class BackupTakenDatabaseAnswer(Declared):
        'One database that already has its backup of this round.'

        object_name = 'output_backup_taken_database'
        database: Annotated[StrictStr, NOT_BLANK]
        backup_run_id: Annotated[StrictInt, Field(ge=1)]
        started_at: Annotated[StrictStr, NOT_BLANK]
    return BackupTakenDatabaseAnswer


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
        left_out: BackupLeftOutAnswer = None
        counted_from: Annotated[StrictStr, NOT_BLANK] = None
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
        'The retention a backup run recorded of its entry: backup_runs.retention_json.'

        object_name = 'output_retention_record'
        default_seconds: Annotated[StrictInt, Field(ge=0)] | None
        uniform: StrictBool
        by_type: list[RetentionWindowAnswer]
    return RetentionRecordAnswer


def _RmanChainRecordAnswer() -> type[Declared]:
    class RmanChainRecordAnswer(Declared):
        'The RMAN chain an Oracle source named right after a backup run (0.40.0): the pieces a restore from the repository copies by.'

        object_name = 'output_rman_chain_record'
        pieces: list[StrictStr]
        error: StrictStr | None
        clock_offset_minutes: Annotated[StrictInt, Field(ge=-1440)] | None
        recorded_at: StrictStr
    return RmanChainRecordAnswer


def _RmanChainAskedAnswer() -> type[Declared]:
    class RmanChainAskedAnswer(Declared):
        'What asking an Oracle source for its RMAN chain after a backup did (0.40.0).'

        object_name = 'output_rman_chain_asked'
        piece_count: Annotated[StrictInt, Field(ge=0)]
        clock_offset_minutes: Annotated[StrictInt, Field(ge=-1440)] | None
        error: StrictStr | None
    return RmanChainAskedAnswer


def _RedoThreadAnswer() -> type[Declared]:
    class RedoThreadAnswer(Declared):
        'One redo thread as an Oracle source stated it right after a backup run (V$THREAD).'

        object_name = 'output_redo_thread'
        thread: Annotated[StrictInt, Field(ge=1)]
        status: StrictStr
        enabled: StrictStr
        last_sequence: Annotated[StrictInt, Field(ge=0)] | None
        last_change: StrictStr | None
    return RedoThreadAnswer


def _RedoThreadsRecordAnswer() -> type[Declared]:
    class RedoThreadsRecordAnswer(Declared):
        "Each redo thread's state as an Oracle source stated it right after a backup run: a thread CLOSED then holds back no moment up to it."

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
        items: list[MetricItemRequest] | None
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
        source: FileLoginRequest | None = None
        source_dir: StrictStr | None = None
        target: FileLoginRequest | None = None
        target_dir: StrictStr | None = None
        chain: StagingChainRequest | None = None
        include: list[StrictStr] | None = None
        window_hours: Annotated[StrictFloat, Field(ge=0)] | None = None
        make_readable: StrictBool | None = None
        space_check: RestoreSpaceCheck | None = None
        staging_marker: StrictStr | None = None
        replace: list[StrictStr] | None = None
        plan_only: StrictBool | None = None
        incoming: list[IncomingFileRequest] | None = None
        dry_run: StrictBool | None = None
    return PrepareStagingRequest


def _StagingChainRequest() -> type[Declared]:
    class StagingChainRequest(Declared):
        "prepare-staging's chain: which source catalog to ask for the backup chain a restore needs (common.cli_backup_copy._chain)."

        object_name = 'input_staging_chain'
        db_type: Annotated[StrictStr, NOT_BLANK] = Field(description='The engine whose catalog is asked for the chain: oracle (RMAN); postgresql and sqlserver are refused - their chain is read from the backup catalog by LSN.')
        backup_dir: StrictStr | None = Field(default=None, description="The backup entry's folder as the source sees it.")
        container: StrictStr | None = Field(default=None, description="The source's container, when its database runs in one.")
        oracle_home: StrictStr | None = Field(default=None, description='ORACLE_HOME on the source host, for an Oracle installed on the host itself (2.2).')
        oracle_sid: StrictStr | None = Field(default=None, description='The instance RMAN connects to.')
        point_in_time: StrictStr | None = Field(default=None, description='The moment the chain must reach; empty for the newest.')
        databases: list[StrictStr] | None = Field(default=None, description='The databases (PDBs) the chain is narrowed to; absent for the whole instance.')
    return StagingChainRequest


def _HostBlockRequest() -> type[Declared]:
    class HostBlockRequest(Declared):
        'Where a command runs on a host: how it is reached, its login, and the container or pod inside it.'

        object_name = 'input_host_block'
        runtime: Literal['linux', 'windows', 'docker', 'k8s', ''] | None = None
        access: Literal['ssh', 'winrm', 'wmi', 'local', ''] | None = None
        method: Literal['ssh', 'winrm', 'wmi', 'local', ''] | None = None
        host: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        key_file: StrictStr | None = None
        key_passphrase: StrictStr | None = None
        container: StrictStr | None = None
        pod: StrictStr | None = None
        namespace: StrictStr | None = None
        pod_container: StrictStr | None = None
        sudo: StrictBool | None = None
        ssl: StrictBool | None = None
        auth: StrictStr | None = None
        winrm_auth: StrictStr | None = None
        cert_validation: StrictBool | None = None
        smb_min_protocol: StrictStr | None = None
    return HostBlockRequest


def _McpHostBlockRequest() -> type[Declared]:
    class McpHostBlockRequest(Declared):
        "Where an MCP tool's command runs on a host: the host block without the secrets, which never enter through MCP."

        object_name = 'input_mcp_host_block'
        access: Literal['ssh', 'winrm', 'wmi', ''] | None = Field(default=None, description='How the host is reached. winrm and wmi reach a Windows host only.')
        runtime: Literal['linux', 'windows', 'docker', 'k8s', ''] | None = Field(default=None, description='What the command runs in: the host itself (linux, windows), a container on it (docker) or a pod (k8s).')
        host: StrictStr | None = Field(default=None, description="The host's address. Left out, the command runs on this machine.")
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = Field(default=None, description='The port of that access.')
        username: StrictStr | None = Field(default=None, description='The operating-system login.')
        key_file: StrictStr | None = Field(default=None, description="The private key's file, an absolute path on the machine that runs the command.")
        container: StrictStr | None = Field(default=None, description='runtime docker: the container the command runs in - required there.')
        pod: StrictStr | None = Field(default=None, description='runtime k8s: the pod the command runs in - required there.')
        namespace: StrictStr | None = Field(default=None, description="runtime k8s: the pod's namespace.")
        pod_container: StrictStr | None = Field(default=None, description='runtime k8s: which container of the pod, when it has several.')
        sudo: StrictBool | None = Field(default=None, description='Run docker or kubectl through sudo on the host.')
        ssl: StrictBool | None = Field(default=None, description='winrm: over HTTPS.')
        auth: StrictStr | None = Field(default=None, description='winrm: the authentication, such as negotiate, ntlm or kerberos.')
        smb_min_protocol: StrictStr | None = Field(default=None, description='wmi: the oldest SMB dialect allowed, for a host that speaks no newer one.')
    return McpHostBlockRequest


def _FileLoginRequest() -> type[Declared]:
    class FileLoginRequest(Declared):
        'The login of a host files are copied to or staged on, over SSH or WinRM.'

        object_name = 'input_file_login'
        host: Annotated[StrictStr, NOT_BLANK]
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        key_file: StrictStr | None = None
        key_passphrase: StrictStr | None = None
        platform: Literal['linux', 'windows', ''] | None = None
        method: Literal['ssh', 'winrm', ''] | None = None
        open_timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
        container: StrictStr | None = None
        ssl: StrictBool | None = None
        auth: StrictStr | None = None
        winrm_auth: StrictStr | None = None
        cert_validation: StrictBool | None = None
    return FileLoginRequest


def _McpCopySourceRequest() -> type[Declared]:
    class McpCopySourceRequest(Declared):
        'The SSH host an MCP copy reads its files from. No secret enters through MCP.'

        object_name = 'input_mcp_copy_source'
        host: Annotated[StrictStr, NOT_BLANK] = Field(description="The host's address.")
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = Field(default=None, description='The port.')
        username: StrictStr | None = Field(default=None, description='The operating-system login.')
        key_file: StrictStr | None = Field(default=None, description="The private key's file, an absolute path on the machine that runs the command.")
        platform: Literal['linux', 'windows', ''] | None = Field(default=None, description='What the host runs. A windows host takes drive paths and PowerShell.')
        open_timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description='How long opening the connection may take.')
        container: StrictStr | None = Field(default=None, description='copy-files direct source: the container the files are in, by their paths there.')
    return McpCopySourceRequest


def _McpSshHostRequest() -> type[Declared]:
    class McpSshHostRequest(Declared):
        'The SSH host an MCP copy writes its files to, or a staging reads the backup from. No secret enters through MCP.'

        object_name = 'input_mcp_ssh_host'
        host: Annotated[StrictStr, NOT_BLANK] = Field(description="The host's address.")
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = Field(default=None, description='The port.')
        username: StrictStr | None = Field(default=None, description='The operating-system login.')
        key_file: StrictStr | None = Field(default=None, description="The private key's file, an absolute path on the machine that runs the command.")
        platform: Literal['linux', 'windows', ''] | None = Field(default=None, description='What the host runs. A windows host takes drive paths and PowerShell.')
        open_timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description='How long opening the connection may take.')
    return McpSshHostRequest


def _McpStagingTargetRequest() -> type[Declared]:
    class McpStagingTargetRequest(Declared):
        'The host an MCP staging prepares or finishes the folder on. No secret enters through MCP.'

        object_name = 'input_mcp_staging_target'
        host: Annotated[StrictStr, NOT_BLANK] = Field(description="The host's address.")
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = Field(default=None, description='The port.')
        username: StrictStr | None = Field(default=None, description='The operating-system login.')
        key_file: StrictStr | None = Field(default=None, description="The private key's file, an absolute path on the machine that runs the command.")
        platform: Literal['linux', 'windows', ''] | None = Field(default=None, description='What the host runs. A windows host takes drive paths and PowerShell.')
        method: Literal['ssh', 'winrm', ''] | None = Field(default=None, description='How it is reached. winrm: a Windows host with no SSH, as the target of a staging only.')
        open_timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description='How long opening the connection may take.')
        ssl: StrictBool | None = Field(default=None, description='winrm: over HTTPS.')
        auth: StrictStr | None = Field(default=None, description='winrm: the authentication, such as negotiate, ntlm or kerberos.')
        cert_validation: StrictBool | None = Field(default=None, description="winrm with ssl: check the host's certificate.")
    return McpStagingTargetRequest


def _SqlcmdHostRequest() -> type[Declared]:
    class SqlcmdHostRequest(Declared):
        'The host a sqlcmd runs on.'

        object_name = 'input_sqlcmd_host'
        host: StrictStr | None = None
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        key_file: StrictStr | None = None
        key_passphrase: StrictStr | None = None
        open_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
    return SqlcmdHostRequest


def _McpSqlcmdHostRequest() -> type[Declared]:
    class McpSqlcmdHostRequest(Declared):
        "The host an MCP script's sqlcmd runs on. No secret enters through MCP."

        object_name = 'input_mcp_sqlcmd_host'
        host: StrictStr | None = Field(default=None, description="The host's address.")
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = Field(default=None, description='The port.')
        username: StrictStr | None = Field(default=None, description='The operating-system login.')
        key_file: StrictStr | None = Field(default=None, description="The private key's file, an absolute path on the machine that runs the command.")
        open_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long opening the connection may take.')
    return McpSqlcmdHostRequest


def _DockerHostRequest() -> type[Declared]:
    class DockerHostRequest(Declared):
        "The Ubuntu host a lab database's containers run on, over SSH."

        object_name = 'input_docker_host'
        host: Annotated[StrictStr, NOT_BLANK]
        username: Annotated[StrictStr, NOT_BLANK]
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
        password: StrictStr | None = None
        key_file: StrictStr | None = None
        key_passphrase: StrictStr | None = None
        label: StrictStr | None = None
    return DockerHostRequest


def _McpDockerHostRequest() -> type[Declared]:
    class McpDockerHostRequest(Declared):
        "The Ubuntu host a lab database's containers run on. No secret enters through MCP."

        object_name = 'input_mcp_docker_host'
        host: Annotated[StrictStr, NOT_BLANK] = Field(description="The host's address.")
        username: Annotated[StrictStr, NOT_BLANK] = Field(description='The operating-system login.')
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = Field(default=None, description='The SSH port.')
        key_file: StrictStr | None = Field(default=None, description="The private key's file, an absolute path on the machine that runs the command.")
        label: StrictStr | None = Field(default=None, description='What messages call this host, instead of its address.')
    return McpDockerHostRequest


def _ShareLoginRequest() -> type[Declared]:
    class ShareLoginRequest(Declared):
        'A Windows share, and the login that opens it.'

        object_name = 'input_share_login'
        host: Annotated[StrictStr, NOT_BLANK]
        share: Annotated[StrictStr, NOT_BLANK]
        username: StrictStr | None = None
        password: StrictStr | None = None
        domain: StrictStr | None = None
        min_protocol: StrictStr | None = None
        io_timeout_seconds: Annotated[StrictInt, Field(ge=5, le=3600)] | None = None
    return ShareLoginRequest


def _McpShareLoginRequest() -> type[Declared]:
    class McpShareLoginRequest(Declared):
        'A Windows share an MCP copy reads from. No secret enters through MCP.'

        object_name = 'input_mcp_share_login'
        host: Annotated[StrictStr, NOT_BLANK] = Field(description='The machine that shares it.')
        share: Annotated[StrictStr, NOT_BLANK] = Field(description="The share's name.")
        username: StrictStr | None = Field(default=None, description='The login.')
        domain: StrictStr | None = Field(default=None, description="The login's domain.")
        min_protocol: StrictStr | None = Field(default=None, description='The oldest SMB dialect allowed: NT1, SMB2, SMB2_02, SMB2_10, SMB3, SMB3_00, SMB3_02 or SMB3_11.')
        io_timeout_seconds: Annotated[StrictInt, Field(ge=5, le=3600)] | None = Field(default=None, description='How long one read may wait for the share.')
    return McpShareLoginRequest


def _CopyFileRequest() -> type[Declared]:
    class CopyFileRequest(Declared):
        'One file to copy, and the facts it must arrive with.'

        object_name = 'input_copy_file'
        source: Annotated[StrictStr, NOT_BLANK] = Field(description='The file as the source names it: an absolute path on the host, or its path under the share.')
        target: Annotated[StrictStr, NOT_BLANK] = Field(description='Where it goes: an absolute path on the target.')
        file_name: Annotated[StrictStr, NOT_BLANK] = Field(description='The last part of both paths.')
        size_bytes: Annotated[StrictInt, Field(ge=0)] = Field(description="The file's exact bytes.")
        sha256: Annotated[StrictStr, NOT_BLANK] = Field(description="The file's SHA-256, in hexadecimal.")
    return CopyFileRequest


def _CopyEncryptionRequest() -> type[Declared]:
    class CopyEncryptionRequest(Declared):
        'The public key files are encrypted for while they are copied.'

        object_name = 'input_copy_encryption'
        recipients: list[StrictStr] = Field(description="The key's public half, each age1...")
        key_id: Annotated[StrictInt, Field(ge=1)] = Field(description="The key's number in the runtime store.")
        key_expires_at: Annotated[StrictStr, NOT_BLANK] = Field(description='When the key stops encrypting, in UTC: refused at and after it.')
    return CopyEncryptionRequest


def _VerifiedFileRequest() -> type[Declared]:
    class VerifiedFileRequest(Declared):
        'One file to delete, and the facts it is held to first.'

        object_name = 'input_verified_file'
        path: Annotated[StrictStr, NOT_BLANK] = Field(description='The file, by its absolute path.')
        file_name: Annotated[StrictStr, NOT_BLANK] = Field(description='The last part of path.')
        size_bytes: Annotated[StrictInt, Field(ge=0)] = Field(description="The file's exact bytes.")
        sha256: Annotated[StrictStr, NOT_BLANK] = Field(description="The file's SHA-256, in hexadecimal.")
        must_be_under: Annotated[StrictStr, NOT_BLANK] = Field(description='The folder the file must be strictly inside; the folder itself is never deleted.')
    return VerifiedFileRequest


def _EmptyFolderRequest() -> type[Declared]:
    class EmptyFolderRequest(Declared):
        'One empty folder to delete.'

        object_name = 'input_empty_folder'
        path: Annotated[StrictStr, NOT_BLANK] = Field(description='The folder, by its absolute path. One that is not empty stops the list.')
        must_be_under: Annotated[StrictStr, NOT_BLANK] = Field(description='The folder it must be strictly inside; that one is never deleted.')
    return EmptyFolderRequest


def _StagedFileRequest() -> type[Declared]:
    class StagedFileRequest(Declared):
        'One file a copy landed, to be finished in its staging folder.'

        object_name = 'input_staged_file'
        path: Annotated[StrictStr, NOT_BLANK] = Field(description='The file, relative to target_dir.')
        mtime: Annotated[StrictFloat, Field(ge=-2147483648)] | None = Field(default=None, description="The source's modification time, in epoch seconds. Null leaves the file's own time.")
        size_bytes: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="The file's exact bytes.")
    return StagedFileRequest


def _IncomingFileRequest() -> type[Declared]:
    class IncomingFileRequest(Declared):
        'One file the caller is about to write into a staging folder.'

        object_name = 'input_incoming_file'
        path: Annotated[StrictStr, NOT_BLANK] = Field(description='The file, relative to target_dir.')
        size_bytes: Annotated[StrictInt, Field(ge=0)] = Field(description="The file's exact bytes.")
    return IncomingFileRequest


def _BackupInstanceRequest() -> type[Declared]:
    class BackupInstanceRequest(Declared):
        'The SQL Server instance that lists its own backup folder.'

        object_name = 'input_backup_instance'
        host: Annotated[StrictStr, NOT_BLANK]
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
        username: StrictStr | None = None
        password: StrictStr | None = None
        os_login: HostBlockRequest | None = None
    return BackupInstanceRequest


def _McpBackupInstanceRequest() -> type[Declared]:
    class McpBackupInstanceRequest(Declared):
        'The SQL Server instance that lists its own backup folder. No secret enters through MCP.'

        object_name = 'input_mcp_backup_instance'
        host: Annotated[StrictStr, NOT_BLANK] = Field(description="The instance's address.")
        port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = Field(default=None, description='Its port.')
        username: StrictStr | None = Field(default=None, description='The SQL login.')
    return McpBackupInstanceRequest


def _AuthorizedByRequest() -> type[Declared]:
    class AuthorizedByRequest(Declared):
        'Where the approval of a dangerous operation came from.'

        object_name = 'input_authorized_by'
        channel: StrictStr | None = Field(default=None, description='The channel a person approved it on, such as telegram. Written into the evidence.')
    return AuthorizedByRequest


def _MaintenanceWindowRequest() -> type[Declared]:
    class MaintenanceWindowRequest(Declared):
        'When a maintenance operation may run: one approved window (start, end), or the recurring fields of time_window.'

        object_name = 'input_maintenance_window'
        start: StrictStr | None = Field(default=None, description="One approved window: when it opens, YYYY-MM-DD HH:MM in the node's timezone.")
        end: StrictStr | None = Field(default=None, description="One approved window: when it closes, YYYY-MM-DD HH:MM in the node's timezone.")
        from_year: Annotated[StrictInt, Field(ge=1970, le=9999)] | None = Field(default=None, description='First calendar year the schedule is allowed in.')
        to_year: Annotated[StrictInt, Field(ge=1970, le=9999)] | None = Field(default=None, description='Last calendar year. Retires a one-off without deleting the record that explains it.')
        from_month: Annotated[StrictInt, Field(ge=1, le=12)] | None = Field(default=None, description='First month of the year the schedule is allowed in.')
        to_month: Annotated[StrictInt, Field(ge=1, le=12)] | None = Field(default=None, description='Last month. from 11 to 2 is the winter.')
        from_day: Annotated[StrictInt, Field(ge=1, le=31)] | None = Field(default=None, description="First day OF THE MONTH. There is no weekday dimension: 'weekends only' cannot be said here.")
        to_day: Annotated[StrictInt, Field(ge=1, le=31)] | None = Field(default=None, description='Last day of the month.')
        from_hour: Annotated[StrictInt, Field(ge=0, le=23)] | None = Field(default=None, description="First hour of the day. The field the estate actually schedules by, and the one whose meaning moves with the node's timezone.")
        to_hour: Annotated[StrictInt, Field(ge=0, le=23)] | None = Field(default=None, description="Last hour. 23 is the idiom for 'all day'; 0 means midnight alone, which is how a schedule fires once a day by accident.")
        from_minute: Annotated[StrictInt, Field(ge=0, le=59)] | None = Field(default=None, description='First minute of the hour. Narrows an hour window; it does not pin a run to a minute, because due-ness is still repeat_interval elapsed and the scheduler only looks on its own sweep.')
        to_minute: Annotated[StrictInt, Field(ge=0, le=59)] | None = Field(default=None, description='Last minute of the hour.')
        weekdays: Annotated[list[Literal[1, 2, 3, 4, 5, 6, 7]], UNIQUE] | None = Field(default=None, description="Which days of the week the record may run on. The one field that is a SET rather than a from_/to_ pair, because a pair cannot say 'Monday and Thursday'.")
    return MaintenanceWindowRequest


def _McpWaitFactsRequest() -> type[Declared]:
    class McpWaitFactsRequest(Declared):
        "The limits of reading a host's facts, for this run only."

        object_name = 'input_mcp_wait_facts'
        connect_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long one connection attempt may take.')
        facts_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long gathering the pre-checks may take.')
        max_uptime_days_warn: Annotated[StrictInt, Field(ge=0)] = Field(default=None, description='An uptime longer than this is reported before a restart.')
        min_free_gb_system: Annotated[StrictFloat, Field(ge=0)] = Field(default=None, description='Free space the system drive must have.')
    return McpWaitFactsRequest


def _McpWaitServiceRequest() -> type[Declared]:
    class McpWaitServiceRequest(Declared):
        'The limits of a service operation, for this run only.'

        object_name = 'input_mcp_wait_service'
        connect_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long one connection attempt may take.')
        facts_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long gathering the pre-checks may take.')
        services_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long its services may take to start.')
        poll_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How often it is asked while waiting.')
    return McpWaitServiceRequest


def _McpWaitRestartRequest() -> type[Declared]:
    class McpWaitRestartRequest(Declared):
        'The limits of a host restart, for this run only.'

        object_name = 'input_mcp_wait_restart'
        connect_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long one connection attempt may take.')
        facts_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long gathering the pre-checks may take.')
        down_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long a host may take to go down.')
        up_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long it may take to come back.')
        services_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long its services may take to start.')
        poll_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How often it is asked while waiting.')
    return McpWaitRestartRequest


def _McpWaitUpdatesRequest() -> type[Declared]:
    class McpWaitUpdatesRequest(Declared):
        'The limits of an update of a host, for this run only.'

        object_name = 'input_mcp_wait_updates'
        connect_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long one connection attempt may take.')
        facts_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long gathering the pre-checks may take.')
        down_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long a host may take to go down.')
        up_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long it may take to come back.')
        services_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long its services may take to start.')
        poll_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How often it is asked while waiting.')
        patch_timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long a patch install may run.')
    return McpWaitUpdatesRequest


def _TargetProfileRequest() -> type[Declared]:
    class TargetProfileRequest(Declared):
        'What a server is, where the inventory does not say it: it decides the script dialect and the tool.'

        object_name = 'input_target_profile'
        db_type: Literal['sqlserver', 'postgresql', 'oracle', 'mysql', 'mariadb', ''] | None = Field(default=None, description='The engine.')
        major_version: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description="The engine's major version, such as 2019 or 16.")
        platform: Literal['windows', 'linux', ''] | None = Field(default=None, description='What the host runs.')
        os: StrictStr | None = Field(default=None, description="The operating system's name, such as Windows Server 2019.")
        os_text: StrictStr | None = Field(default=None, description='The same as os, by its longer name.')
        os_major: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="The operating system's major version.")
        os_minor: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Its minor version.')
        runtime: Literal['host', 'docker', 'k8s', ''] | None = Field(default=None, description='What the engine runs in.')
        container_name: StrictStr | None = Field(default=None, description='The container it runs in: runtime is then docker.')
    return TargetProfileRequest


def _LastRunRequest() -> type[Declared]:
    class LastRunRequest(Declared):
        'The newest run of one app command.'

        object_name = 'input_last_run'
        status: StrictStr | None = Field(default=None, description='How the run ended, such as done or error.')
        started_at: StrictStr | None = Field(default=None, description='When it started, in UTC.')
    return LastRunRequest


def _SchemaSideRequest() -> type[Declared]:
    class SchemaSideRequest(Declared):
        'One end of a schema copy.'

        object_name = 'input_schema_side'
        target: StrictStr | None = None
        credential_name: StrictStr | None = None
        connection: dict[str, Any] | None = None
        database_name: Annotated[StrictStr, NOT_BLANK]
        f_schema: StrictStr | None = Field(default=None, alias='schema')
    return SchemaSideRequest


def _McpSchemaSideRequest() -> type[Declared]:
    class McpSchemaSideRequest(Declared):
        'One end of an MCP schema copy.'

        object_name = 'input_mcp_schema_side'
        target: Annotated[StrictStr, NOT_BLANK] = Field(description='The server, as list-targets names it: its login is completed by this node.')
        database_name: Annotated[StrictStr, NOT_BLANK] = Field(description='The database.')
        f_schema: StrictStr | None = Field(default=None, alias='schema', description='The schema.')
    return McpSchemaSideRequest


def _DatabaseSideRequest() -> type[Declared]:
    class DatabaseSideRequest(Declared):
        'One of two databases compared.'

        object_name = 'input_database_side'
        target: StrictStr | None = None
        credential_name: StrictStr | None = None
        connection: dict[str, Any] | None = None
        database_name: Annotated[StrictStr, NOT_BLANK]
    return DatabaseSideRequest


def _McpDatabaseSideRequest() -> type[Declared]:
    class McpDatabaseSideRequest(Declared):
        'One of two databases an MCP tool compares.'

        object_name = 'input_mcp_database_side'
        target: StrictStr | None = Field(default=None, description="The server, as list-targets names it: its login is completed by this node. Left out of destination, it is the source's.")
        database_name: Annotated[StrictStr, NOT_BLANK] = Field(description='The database.')
    return McpDatabaseSideRequest


def _RelaySideRequest() -> type[Declared]:
    class RelaySideRequest(Declared):
        'One end of a file relayed between two hosts.'

        object_name = 'input_relay_side'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        access: dict[str, Any] | None = None
        path: Annotated[StrictStr, NOT_BLANK]
    return RelaySideRequest


def _McpRelaySideRequest() -> type[Declared]:
    class McpRelaySideRequest(Declared):
        'One end of a file an MCP tool relays between two hosts.'

        object_name = 'input_mcp_relay_side'
        target: Annotated[StrictStr, NOT_BLANK] = Field(description='The server the file is on or goes to, as list-targets names it: its login is completed by this node.')
        path: Annotated[StrictStr, NOT_BLANK] = Field(description="The file's absolute path on that host.")
    return McpRelaySideRequest


def _TaskSourceRequest() -> type[Declared]:
    class TaskSourceRequest(Declared):
        "A second server a task's program reads from, by name."

        object_name = 'input_task_source'
        server_id: Annotated[StrictStr, NOT_BLANK] = Field(description='The server, as list-targets names it.')
        db_type: Annotated[StrictStr, NOT_BLANK] = Field(description='Its engine.')
        credential_name: Annotated[StrictStr, NOT_BLANK] = Field(description='Which of its logins the program uses.')
        instance_name: StrictStr | None = Field(default=None, description='Its instance, when it has several.')
        service_name: StrictStr | None = Field(default=None, description='Its database or service.')
    return TaskSourceRequest


def _TaskProgramRequest() -> type[Declared]:
    class TaskProgramRequest(Declared):
        "The program whose output becomes a SQL task's input."

        object_name = 'input_task_program'
        script: Annotated[StrictStr, NOT_BLANK] = Field(description='The program: a file under the tool root.')
        args: list[StrictStr] = Field(default=None, description='Its arguments. {name} is a declared parameter or a target placeholder.')
        rows_path: StrictStr | None = Field(default=None, description='Where the rows are in its JSON output.')
        parameter: StrictStr | None = Field(default=None, description='The declared parameter each batch of rows is bound to.')
        batch_rows: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='Rows per batch.')
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(default=None, description='How long the program may run.')
        accept_exit_codes: list[StrictInt] = Field(default=None, description='The exit codes that are not a failure.')
        target_connection: StrictBool | None = Field(default=None, description="The program reads its target's login from stdin: only for one that connects itself.")
        host_connection: StrictBool | None = Field(default=None, description="The program reads the host's login from stdin: only for one that runs commands there.")
        rows_as_result: StrictBool | None = Field(default=None, description="The program's rows are the run's result: no parameter is bound.")
        source_connection: TaskSourceRequest | None = Field(default=None, description='A second server the program reads from.')
        payload_format: Literal['json', 'xml', ''] | None = Field(default=None, description='How the rows are handed to the SQL. xml is for a SQL Server older than 2016.')
    return TaskProgramRequest


def _TaskParameterRequest() -> type[Declared]:
    class TaskParameterRequest(Declared):
        "One argument a SQL task's script reads."

        object_name = 'input_task_parameter'
        name: Annotated[StrictStr, NOT_BLANK] = Field(description='Its name, as the script says it without the @ or :.')
        f_type: StrictStr | None = Field(default=None, alias='type', description='Its SQL type, such as int or nvarchar(50).')
        default: StrictStr | StrictInt | StrictFloat | StrictBool | None = Field(default=None, description='Its value when a run states none.')
        required: StrictBool | None = Field(default=None, description='A run must state it.')
        description: StrictStr | None = Field(default=None, description='What it is for, as a person reads it.')
    return TaskParameterRequest


def _TaskNotifyRequest() -> type[Declared]:
    class TaskNotifyRequest(Declared):
        'Who hears that a SQL task ran, warned or failed, as a registration states it: a rule left out is written the way the target would have run.'

        object_name = 'input_task_notify'
        logging_on_run: NotifyRule | StrictBool | None = Field(default=None, description='Says that the task ran.')
        alert_on_warning: NotifyRule | StrictBool | None = Field(default=None, description='Says that it warned. Left out, it goes as alert_on_error does.')
        alert_on_error: NotifyRule | StrictBool | None = Field(default=None, description='Says that it failed.')
    return TaskNotifyRequest


def _MetricClockRequest() -> type[Declared]:
    class MetricClockRequest(Declared):
        "The reference clocks a metric's reading is compared with."

        object_name = 'input_metric_clock'
        reference: list[StrictStr] | None = None
        timeout_seconds: Annotated[StrictFloat, Field(ge=0)] | None = None
    return MetricClockRequest


def _MetricItemRequest() -> type[Declared]:
    class MetricItemRequest(Declared):
        'One metric of a batch: a query (sql), a script run on the host (script), or a program run on this machine (local).'

        object_name = 'input_metric_item'
        f_id: StrictStr | StrictInt | None = Field(default=None, alias='id')
        kind: Literal['sql', 'script', 'local']
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        sql: StrictStr | None = None
        max_rows: Annotated[StrictInt, Field(ge=0)] | None = None
        per_database: StrictBool | None = None
        max_databases: Annotated[StrictInt, Field(ge=0)] | None = None
        script: StrictStr | None = None
        shell: StrictStr | None = None
        access: dict[str, Any] | None = None
        credential: dict[str, Any] | None = None
        path: StrictStr | None = None
        argv: list[StrictStr] | None = None
        env: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool | None] | None = None
        clock: MetricClockRequest | None = None
        require_local_host: StrictBool | None = None
        host: StrictStr | None = None
    return MetricItemRequest


def _SeverityRemapRequest() -> type[Declared]:
    class SeverityRemapRequest(Declared):
        'One severity remap.'

        object_name = 'input_severity_remap'
        server_id: Annotated[StrictStr, NOT_BLANK] = Field(description='The instance.')
        metric_code: Annotated[StrictStr, NOT_BLANK] = Field(description='The metric.')
        metric_item: StrictStr | None = Field(default=None, description='One item of it. Left out, every item.')
        severity_map: dict[str, Annotated[StrictStr, NOT_BLANK]] | None = Field(default=None, description='What to report instead: {status: status}, such as {CRITICAL: WARNING}. Null or {} takes the remap off. Any key: the keys are the statuses remapped.')
        note: StrictStr | None = Field(default=None, description='Why.')
    return SeverityRemapRequest


def _McpEncryptFileRequest() -> type[Declared]:
    class McpEncryptFileRequest(Declared):
        "What encrypt-file takes over MCP: its command's request, the host without its secrets."

        object_name = 'input_mcp_encrypt_file'
        host: McpHostBlockRequest | None = Field(description='Where the file is: the host, how it is reached and its login.')
        path: Annotated[StrictStr, NOT_BLANK] = Field(description='The one plain file, in full.')
        file_name: Annotated[StrictStr, NOT_BLANK] = Field(description='The last part of path - stated, and held to it.')
        size_bytes: Annotated[StrictInt, Field(ge=0)] = Field(description="The plain file's bytes, as the catalog proved them.")
        sha256: Annotated[StrictStr, NOT_BLANK] = Field(description="The plain file's sha256, as the catalog proved it.")
        must_be_under: Annotated[StrictStr, NOT_BLANK] = Field(description='The repository folder path must be strictly under.')
        recipients: list[StrictStr] = Field(description="The key's public half (age1...).")
        key_id: Annotated[StrictInt, Field(ge=1)] = Field(description="The key's number in the runtime store.")
        key_expires_at: Annotated[StrictStr, NOT_BLANK] = Field(description='When the key stops encrypting (UTC) - refused at and after it.')
        timeout_seconds: Annotated[StrictInt, Field(ge=10)] = Field(description="Seconds the encryption may take on the host - required (3600 was the code's): the offload's hash_timeout_seconds.")
    return McpEncryptFileRequest


def _McpBuildShowcaseRequest() -> type[Declared]:
    class McpBuildShowcaseRequest(Declared):
        "What build-showcase takes over MCP: its command's request, without the notes a request file is documented with."

        object_name = 'input_mcp_build_showcase'
        source: StrictStr | None = Field(default=None, description='The folder of the pages to copy.')
        output: StrictStr | None = Field(default=None, description='The showcase folder.')
        pattern: StrictStr | None = Field(default=None, description='Which files of it, as a glob.')
        stamp: StrictBool | None = Field(default=None, description='Name each page after the moment it states, in UTC (showcase.py reads it as a flag, true when absent).')
        allow: list[StrictStr] | None = Field(default=None, description='Texts whose line the scan of the output does not count as a finding.')
        extra_terms: dict[str, Annotated[StrictStr, NOT_BLANK]] | None = Field(default=None, description='More names to replace, each with its kind, such as {"SITECODE": "database"}. Any key: the keys are the estate\'s own names.')
        force: StrictBool | None = Field(default=None, description='Replace an existing output.')
        verify: StrictBool | None = Field(default=None, description="Scan the output for the estate's names after. False only to debug, never to publish.")
    return McpBuildShowcaseRequest


def _FinishStagingRequest() -> type[Declared]:
    class FinishStagingRequest(Declared):
        "The files that just travelled into a staging, to be given their source's times, and the folder to open for the engine."

        object_name = 'input_finish_staging'
        target: FileLoginRequest | None
        target_dir: StrictStr | None
        files: list[StagedFileRequest] | None = None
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
        replaced_fields: list[ReplacedFieldAnswer] | None = None
        logins_at_new_address: list[LoginAtNewAddressAnswer] | None = None
        files_written: list[Any] | None = None
        f_next: list[Any] | None = Field(default=None, alias='next')
        warnings: list[Any] | None = None
    return RegistrationAnswer


def _LoginAtNewAddressAnswer() -> type[Declared]:
    class LoginAtNewAddressAnswer(Declared):
        'A stored password that is now sent to an address it was not sent to before.'

        object_name = 'output_login_at_new_address'
        password_ref: Annotated[StrictStr, NOT_BLANK]
        server_id: Annotated[StrictStr, NOT_BLANK]
        address: Annotated[StrictStr, NOT_BLANK]
        served_before: StrictStr
    return LoginAtNewAddressAnswer


def _ReplacedFieldAnswer() -> type[Declared]:
    class ReplacedFieldAnswer(Declared):
        'One value a registrar replaced: where it stood, what it was, what it is now.'

        object_name = 'output_replaced_field'
        record: Annotated[StrictStr, NOT_BLANK]
        field: Annotated[StrictStr, NOT_BLANK]
        was: Annotated[StrictStr, NOT_BLANK]
        now: StrictStr | None
    return ReplacedFieldAnswer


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
        match: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool | None] | None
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
        read_only_by: Literal['engine', 'rollback'] | None = None
        warnings: list[Any] | None = None
        transport: StrictStr | None = None
        via: StrictStr | None = None
        login: StrictStr | None = None
        client: StrictStr | None = None
        db_version: StrictStr = None
    return RunSqlAnswer


def _McpAnswerAnswer() -> type[Declared]:
    class McpAnswerAnswer(Declared):
        "What every MCP tool answers around its data: the envelope each tool's own answer extends."

        object_name = 'output_mcp_answer'
        untrusted: Annotated[StrictStr, NOT_BLANK] | None = None
        success: StrictBool
        message: StrictStr | None = None
        error: StrictStr | None = None
        error_kind: StrictStr | None = None
        metrics: dict[str, Any] | None = None
        warning: Annotated[StrictStr, NOT_BLANK] | None = None
    return McpAnswerAnswer


def _McpRunSelectRequest() -> type[Declared]:
    class McpRunSelectRequest(Declared):
        "What run-select takes over MCP: one SELECT on one server the node's inventory names, always rolled back - a change goes through run-sql-write - and how its rows come back."

        object_name = 'input_mcp_run_select'
        exactly_one_of: ClassVar[tuple[tuple[str, ...], ...]] = (('sql_text', 'sql_file'),)
        server_id: Annotated[StrictStr, NOT_BLANK] = Field(description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        sql_text: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description='The one SELECT to run: SELECT is its first word - no DECLARE before it and no WITH query, a subquery in FROM instead. It is checked before it runs and rolled back after it: a statement that would change something is refused. Give it here or as sql_file, not both.')
        sql_file: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description="An absolute path on the node to a file holding that one SELECT, in place of sql_text. Read only on a node that offers read-file content, and checked as sql_text is; a node's own secret files are refused. Over MCP, below the admin level: a relative path under runtime/output/ of the node.")
        f_format: Literal['json', 'txt', 'csv', 'xml', 'xlsx', 'raw'] | None = Field(default=None, alias='format', description="How the rows come back. json (the default): rows and columns as data. txt, csv, xml or raw: the rows as that text - txt is an aligned table, a fraction of the JSON's length. xlsx: a workbook written to output_path, and its path answered.")
        output_path: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description="Where format xlsx writes its workbook: a relative path under runtime/output/ of the node's root - a tool that only reads writes nowhere else. Required with xlsx, and only with it.")
        database_name: StrictStr | None = Field(default=None, description='One database.')
        params: list[StrictStr | StrictInt | StrictFloat | StrictBool | list[StrictStr | StrictInt | StrictFloat | StrictBool | None] | None] | None = Field(default=None, description="Values bound to the statement's placeholders, in their order.")
        named_params: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool | None] | None = Field(default=None, description="Values by name, bound where an Oracle or PostgreSQL statement says :name. Any key: the names are the statement's own.")
        capture: Literal['first', 'all'] | None = Field(default=None, description='Which result sets to keep: first (the default) or all.')
        max_rows: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='At most this many rows.')
        max_result_sets: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='At most this many result sets.')
        connect_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long connecting may take.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpRunSelectRequest


def _McpRunSelectAnswer() -> type[Declared]:
    class McpRunSelectAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        'What run-select answers when its statement ran and its format is json.'

        object_name = 'output_mcp_run_select'
        untrusted: Annotated[StrictStr, NOT_BLANK]
        operation: Literal['run-select']
        message: Annotated[StrictStr, NOT_BLANK]
        data: McpRunSelectDataAnswer
        metrics: McpRunSelectMetricsAnswer
    return McpRunSelectAnswer


def _McpRunSelectDataAnswer() -> type[Declared]:
    class McpRunSelectDataAnswer(Declared):
        'What a run-select statement returned, and where it ran.'

        object_name = 'output_mcp_run_select_data'
        server_id: Annotated[StrictStr, NOT_BLANK]
        database_name: StrictStr
        columns: list[StrictStr] | None = None
        rows: list[list[JsonValue | None]] | None = None
        truncated: StrictBool | None = None
        result_sets: list[McpRunSelectResultSetAnswer] | None = None
        result_sets_truncated: StrictBool | None = None
        row_count: Annotated[StrictInt, Field(ge=0)]
        affected_rows: Annotated[StrictInt, Field(ge=0)]
        committed: StrictBool
        read_only_by: Literal['engine', 'rollback'] | None = None
        warnings: list[StrictStr] | None = None
        via: StrictStr | None = None
        login: StrictStr | None = None
        client: StrictStr | None = None
    return McpRunSelectDataAnswer


def _McpRunSelectResultSetAnswer() -> type[Declared]:
    class McpRunSelectResultSetAnswer(Declared):
        'One result set of a run-select answer.'

        object_name = 'output_mcp_run_select_result_set'
        columns: list[StrictStr]
        rows: list[list[JsonValue | None]]
        row_count: Annotated[StrictInt, Field(ge=0)] | None = None
        truncated: StrictBool
    return McpRunSelectResultSetAnswer


def _McpRunSelectMetricsAnswer() -> type[Declared]:
    class McpRunSelectMetricsAnswer(Declared):
        'The counts of a run-select answer.'

        object_name = 'output_mcp_run_select_metrics'
        row_count: Annotated[StrictInt, Field(ge=0)]
        affected_rows: Annotated[StrictInt, Field(ge=0)]
        result_sets: Annotated[StrictInt, Field(ge=0)]
    return McpRunSelectMetricsAnswer


def _McpRunSelectRenderedAnswer() -> type[Declared]:
    class McpRunSelectRenderedAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        'What run-select answers when its statement ran and its format is not json: the rows as text, or the workbook it wrote.'

        object_name = 'output_mcp_run_select_rendered'
        exactly_one_of: ClassVar[tuple[tuple[str, ...], ...]] = (('output', 'file'),)
        untrusted: Annotated[StrictStr, NOT_BLANK]
        operation: Literal['run-select']
        output: StrictStr | None = None
        file: McpRunSelectFileAnswer | None = None
        stderr: StrictStr | None = None
    return McpRunSelectRenderedAnswer


def _McpRunSelectFileAnswer() -> type[Declared]:
    class McpRunSelectFileAnswer(Declared):
        'The workbook a run-select of format xlsx wrote.'

        object_name = 'output_mcp_run_select_file'
        output_path: Annotated[StrictStr, NOT_BLANK]
        f_bytes: Annotated[StrictInt, Field(ge=0)] = Field(alias='bytes')
        row_count: Annotated[StrictInt, Field(ge=0)]
        truncated_cells: Annotated[StrictInt, Field(ge=0)]
        note: Annotated[StrictStr, NOT_BLANK] | None = None
    return McpRunSelectFileAnswer


def _McpListTargetsAnswer() -> type[Declared]:
    class McpListTargetsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What list-targets answers when it succeeded: list-targets's answer, as the node sends it."

        object_name = 'output_mcp_list_targets'
        operation: Literal['list-targets', '']
        data: TargetListAnswer
    return McpListTargetsAnswer


def _McpListObjectsDatabasesAnswer() -> type[Declared]:
    class McpListObjectsDatabasesAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What list-objects databases answers when it succeeded: list-databases's answer, as the node sends it."

        object_name = 'output_mcp_list_objects_databases'
        operation: Literal['list-databases', '']
        data: DatabaseListAnswer
    return McpListObjectsDatabasesAnswer


def _McpListObjectsSchemasAnswer() -> type[Declared]:
    class McpListObjectsSchemasAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What list-objects schemas answers when it succeeded: list-schemas's answer, as the node sends it."

        object_name = 'output_mcp_list_objects_schemas'
        operation: Literal['list-schemas', '']
        data: SchemaListAnswer
    return McpListObjectsSchemasAnswer


def _McpListObjectsJobsAnswer() -> type[Declared]:
    class McpListObjectsJobsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What list-objects jobs answers when it succeeded: list-jobs's answer, as the node sends it."

        object_name = 'output_mcp_list_objects_jobs'
        operation: Literal['list-jobs', '']
        data: JobListAnswer
    return McpListObjectsJobsAnswer


def _McpListFilesFolderAnswer() -> type[Declared]:
    class McpListFilesFolderAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What list-files folder answers when it succeeded: list-files's answer, as the node sends it."

        object_name = 'output_mcp_list_files_folder'
        operation: Literal['list-files', '']
        data: ListFilesAnswer
    return McpListFilesFolderAnswer


def _McpListFilesShareFolderAnswer() -> type[Declared]:
    class McpListFilesShareFolderAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What list-files share-folder answers when it succeeded: smb-list's answer, as the node sends it."

        object_name = 'output_mcp_list_files_share_folder'
        operation: Literal['smb-list', '']
        data: SmbListAnswer
    return McpListFilesShareFolderAnswer


def _McpListFilesBackupSetsAnswer() -> type[Declared]:
    class McpListFilesBackupSetsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What list-files backup-sets answers when it succeeded: list-backup-files's answer, as the node sends it."

        object_name = 'output_mcp_list_files_backup_sets'
        operation: Literal['list-backup-files', '']
        data: BackupFileListAnswer
    return McpListFilesBackupSetsAnswer


def _McpListFilesPrunePlanAnswer() -> type[Declared]:
    class McpListFilesPrunePlanAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What list-files prune-plan answers when it succeeded: prune-backup-files's answer, as the node sends it."

        object_name = 'output_mcp_list_files_prune_plan'
        operation: Literal['prune-backup-files', '']
        data: BackupPruneAnswer
    return McpListFilesPrunePlanAnswer


def _McpReadInstanceStatusAnswer() -> type[Declared]:
    class McpReadInstanceStatusAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-instance status answers when it succeeded: db-status's answer, as the node sends it."

        object_name = 'output_mcp_read_instance_status'
        operation: Literal['db-status', '']
        data: DbStatusAnswer
    return McpReadInstanceStatusAnswer


def _McpReadInstanceActivityAnswer() -> type[Declared]:
    class McpReadInstanceActivityAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-instance requests / blocking / waits / top-queries / deadlocks / errorlog answer when they succeeded: db-activity's answer, as the node sends it."

        object_name = 'output_mcp_read_instance_activity'
        operation: Literal['db-activity', '']
        data: DbActivityAnswer
    return McpReadInstanceActivityAnswer


def _McpReadInstanceTransactionsAnswer() -> type[Declared]:
    class McpReadInstanceTransactionsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-instance transactions answers when it succeeded: trace-session's answer, as the node sends it."

        object_name = 'output_mcp_read_instance_transactions'
        operation: Literal['trace-session', '']
        data: TraceSessionAnswer
    return McpReadInstanceTransactionsAnswer


def _McpReadObjectTableAnswer() -> type[Declared]:
    class McpReadObjectTableAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-object table answers when it succeeded: table-info's answer, as the node sends it."

        object_name = 'output_mcp_read_object_table'
        operation: Literal['table-info', '']
        data: TableInfoAnswer
    return McpReadObjectTableAnswer


def _McpReadObjectSourceAnswer() -> type[Declared]:
    class McpReadObjectSourceAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-object source answers when it succeeded: object-source's answer, as the node sends it."

        object_name = 'output_mcp_read_object_source'
        operation: Literal['object-source', '']
        data: ObjectSourceAnswer
    return McpReadObjectSourceAnswer


def _McpReadQueryPlanAnswer() -> type[Declared]:
    class McpReadQueryPlanAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-query-plan answers when it succeeded: query-plan's answer, as the node sends it."

        object_name = 'output_mcp_read_query_plan'
        operation: Literal['query-plan', '']
        data: McpReadQueryPlanDataAnswer
    return McpReadQueryPlanAnswer


def _McpReadFileContentAnswer() -> type[Declared]:
    class McpReadFileContentAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-file content answers when it succeeded: read-file's answer, as the node sends it."

        object_name = 'output_mcp_read_file_content'
        operation: Literal['read-file', '']
        data: ReadFileAnswer
    return McpReadFileContentAnswer


def _McpReadFileSha256Answer() -> type[Declared]:
    class McpReadFileSha256Answer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-file sha256 answers when it succeeded: file-checksum's answer, as the node sends it."

        object_name = 'output_mcp_read_file_sha256'
        operation: Literal['file-checksum', '']
        data: FileChecksumAnswer
    return McpReadFileSha256Answer


def _McpReadHostFactsAnswer() -> type[Declared]:
    class McpReadHostFactsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-host facts answers when it succeeded: host-facts's answer, as the node sends it."

        object_name = 'output_mcp_read_host_facts'
        operation: Literal['host-facts', '']
        data: GateReportAnswer
    return McpReadHostFactsAnswer


def _McpReadHostPortsAnswer() -> type[Declared]:
    class McpReadHostPortsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-host ports answers when it succeeded: probe-host's answer, as the node sends it."

        object_name = 'output_mcp_read_host_ports'
        operation: Literal['probe-host', '']
        data: ProbeHostAnswer
    return McpReadHostPortsAnswer


def _McpReadNodeStatusAnswer() -> type[Declared]:
    class McpReadNodeStatusAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-node status answers when it succeeded: self-status's answer, as the node sends it."

        object_name = 'output_mcp_read_node_status'
        operation: Literal['self-status', '']
        data: SelfStatusAnswer
    return McpReadNodeStatusAnswer


def _McpReadNodeKeyAnswer() -> type[Declared]:
    class McpReadNodeKeyAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-node key answers when it succeeded: key-status's answer, as the node sends it."

        object_name = 'output_mcp_read_node_key'
        operation: Literal['key-status', '']
        data: KeyStatusAnswer
    return McpReadNodeKeyAnswer


def _McpReadConfigReferenceAnswer() -> type[Declared]:
    class McpReadConfigReferenceAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-config-reference answers when it succeeded: describe-object's answer, as the node sends it."

        object_name = 'output_mcp_read_config_reference'
        operation: Literal['describe-object', '']
        data: DescribeObjectAnswer
    return McpReadConfigReferenceAnswer


def _McpReadGuideAnswer() -> type[Declared]:
    class McpReadGuideAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What read-guide answers when it succeeded: guide's answer, as the node sends it."

        object_name = 'output_mcp_read_guide'
        operation: Literal['guide', '']
        data: GuideAnswer
    return McpReadGuideAnswer


def _McpCheckConfigObjectsAnswer() -> type[Declared]:
    class McpCheckConfigObjectsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-config objects answers when it succeeded: check-objects's answer, as the node sends it."

        object_name = 'output_mcp_check_config_objects'
        operation: Literal['check-objects', '']
        data: CheckObjectsAnswer
    return McpCheckConfigObjectsAnswer


def _McpCheckConfigReferencesAnswer() -> type[Declared]:
    class McpCheckConfigReferencesAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-config references answers when it succeeded: check-references's answer, as the node sends it."

        object_name = 'output_mcp_check_config_references'
        operation: Literal['check-references', '']
        data: CheckReferencesAnswer
    return McpCheckConfigReferencesAnswer


def _McpCheckConfigCredentialsAnswer() -> type[Declared]:
    class McpCheckConfigCredentialsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-config credentials answers when it succeeded: check-credentials's answer, as the node sends it."

        object_name = 'output_mcp_check_config_credentials'
        operation: Literal['check-credentials', '']
        data: CheckCredentialsAnswer
    return McpCheckConfigCredentialsAnswer


def _McpCheckConfigSecretsAnswer() -> type[Declared]:
    class McpCheckConfigSecretsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-config secrets answers when it succeeded: check-secret's answer, as the node sends it."

        object_name = 'output_mcp_check_config_secrets'
        operation: Literal['check-secret', '']
        data: SecretCheckAnswer
    return McpCheckConfigSecretsAnswer


def _McpCheckConfigSecretLiteralsAnswer() -> type[Declared]:
    class McpCheckConfigSecretLiteralsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-config secret-literals answers when it succeeded: check-secret-literals's answer, as the node sends it."

        object_name = 'output_mcp_check_config_secret_literals'
        operation: Literal['check-secret-literals', '']
        data: IdentifierScanAnswer
    return McpCheckConfigSecretLiteralsAnswer


def _McpCheckConfigIdentifiersAnswer() -> type[Declared]:
    class McpCheckConfigIdentifiersAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-config identifiers answers when it succeeded: check-identifiers's answer, as the node sends it."

        object_name = 'output_mcp_check_config_identifiers'
        operation: Literal['check-identifiers', '']
        data: IdentifierScanAnswer
    return McpCheckConfigIdentifiersAnswer


def _McpCheckInstanceMetadataAnswer() -> type[Declared]:
    class McpCheckInstanceMetadataAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-instance metadata answers when it succeeded: sqlserver-verify-instance's answer, as the node sends it."

        object_name = 'output_mcp_check_instance_metadata'
        operation: Literal['sqlserver-verify-instance', '']
        data: GateReportAnswer
    return McpCheckInstanceMetadataAnswer


def _McpCheckInstancePatchPrecheckAnswer() -> type[Declared]:
    class McpCheckInstancePatchPrecheckAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-instance patch-precheck answers when it succeeded: sqlserver-precheck's answer, as the node sends it."

        object_name = 'output_mcp_check_instance_patch_precheck'
        operation: Literal['sqlserver-precheck', '']
        data: GateReportAnswer
    return McpCheckInstancePatchPrecheckAnswer


def _McpCheckInstancePatchBuildAnswer() -> type[Declared]:
    class McpCheckInstancePatchBuildAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-instance patch-build answers when it succeeded: sqlserver-verify-build's answer, as the node sends it."

        object_name = 'output_mcp_check_instance_patch_build'
        operation: Literal['sqlserver-verify-build', '']
        data: GateReportAnswer
    return McpCheckInstancePatchBuildAnswer


def _McpCheckInstanceCompareDatabasesAnswer() -> type[Declared]:
    class McpCheckInstanceCompareDatabasesAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What check-instance compare-databases answers when it succeeded: compare-databases's answer, as the node sends it."

        object_name = 'output_mcp_check_instance_compare_databases'
        operation: Literal['compare-databases', '']
        data: CompareDatabasesAnswer
    return McpCheckInstanceCompareDatabasesAnswer


def _McpRunSqlScriptAnswer() -> type[Declared]:
    class McpRunSqlScriptAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What run-sql-script answers when it succeeded: run-sqlcmd's answer, as the node sends it."

        object_name = 'output_mcp_run_sql_script'
        operation: Literal['run-sqlcmd', '']
        data: RunSqlcmdAnswer
    return McpRunSqlScriptAnswer


def _McpRunCmdAnswer() -> type[Declared]:
    class McpRunCmdAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What run-cmd answers when it succeeded: run-cmd's answer, as the node sends it."

        object_name = 'output_mcp_run_cmd'
        operation: Literal['run-cmd', '']
        data: RunCmdAnswer
    return McpRunCmdAnswer


def _McpRunBackupStopAnswer() -> type[Declared]:
    class McpRunBackupStopAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What run-backup stop answers when it succeeded: backup-stop's answer, as the node sends it."

        object_name = 'output_mcp_run_backup_stop'
        operation: Literal['backup-stop', '']
        data: BackupStopAnswer
    return McpRunBackupStopAnswer


def _McpRunBackupStartAnswer() -> type[Declared]:
    class McpRunBackupStartAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What run-backup start answers when it succeeded: backup-database's answer, as the node sends it."

        object_name = 'output_mcp_run_backup_start'
        operation: Literal['backup-database', '']
        data: BackupDatabaseAnswer
    return McpRunBackupStartAnswer


def _McpManageStagingFinishAnswer() -> type[Declared]:
    class McpManageStagingFinishAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-staging finish answers when it succeeded: finish-staging's answer, as the node sends it."

        object_name = 'output_mcp_manage_staging_finish'
        operation: Literal['finish-staging', '']
        data: FinishStagingAnswer
    return McpManageStagingFinishAnswer


def _McpManageStagingPrepareAnswer() -> type[Declared]:
    class McpManageStagingPrepareAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-staging prepare answers when it succeeded: prepare-staging's answer, as the node sends it."

        object_name = 'output_mcp_manage_staging_prepare'
        operation: Literal['prepare-staging', '']
        data: PrepareStagingAnswer
    return McpManageStagingPrepareAnswer


def _McpManageInstanceRemoveAnswer() -> type[Declared]:
    class McpManageInstanceRemoveAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-instance remove answers when it succeeded: instance-remove's answer, as the node sends it."

        object_name = 'output_mcp_manage_instance_remove'
        operation: Literal['instance-remove', '']
        data: InstanceRemoveAnswer
    return McpManageInstanceRemoveAnswer


def _McpManageInstanceRemoveFromReportAnswer() -> type[Declared]:
    class McpManageInstanceRemoveFromReportAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-instance remove-from-report answers when it succeeded: report-server-remove's answer, as the node sends it."

        object_name = 'output_mcp_manage_instance_remove_from_report'
        operation: Literal['report-server-remove', '']
        data: ReportServerRemoveAnswer
    return McpManageInstanceRemoveFromReportAnswer


def _McpManageInstanceSetActiveAnswer() -> type[Declared]:
    class McpManageInstanceSetActiveAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-instance set-active answers when it succeeded: instance-active's answer, as the node sends it."

        object_name = 'output_mcp_manage_instance_set_active'
        operation: Literal['instance-active', '']
        data: ConfigEditAnswer
    return McpManageInstanceSetActiveAnswer


def _McpManageInstanceAddAnswer() -> type[Declared]:
    class McpManageInstanceAddAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-instance add answers when it succeeded: instance-add's answer, as the node sends it."

        object_name = 'output_mcp_manage_instance_add'
        operation: Literal['instance-add', '']
        data: RegistrationAnswer
    return McpManageInstanceAddAnswer


def _McpManageCredentialRotatePasswordAnswer() -> type[Declared]:
    class McpManageCredentialRotatePasswordAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-credential rotate-password answers when it succeeded: rotate-password's answer, as the node sends it."

        object_name = 'output_mcp_manage_credential_rotate_password'
        operation: Literal['rotate-password', '']
        data: SecretCheckAnswer
    return McpManageCredentialRotatePasswordAnswer


def _McpManageCredentialRemoveAnswer() -> type[Declared]:
    class McpManageCredentialRemoveAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-credential remove answers when it succeeded: credential-remove's answer, as the node sends it."

        object_name = 'output_mcp_manage_credential_remove'
        operation: Literal['credential-remove', '']
        data: CredentialRemoveAnswer
    return McpManageCredentialRemoveAnswer


def _McpManageCredentialAddHostLoginAnswer() -> type[Declared]:
    class McpManageCredentialAddHostLoginAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-credential add-host-login answers when it succeeded: remote-credential-add's answer, as the node sends it."

        object_name = 'output_mcp_manage_credential_add_host_login'
        operation: Literal['remote-credential-add', '']
        data: RegistrationAnswer
    return McpManageCredentialAddHostLoginAnswer


def _McpManageCredentialAddShareLoginAnswer() -> type[Declared]:
    class McpManageCredentialAddShareLoginAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-credential add-share-login answers when it succeeded: smb-credential's answer, as the node sends it."

        object_name = 'output_mcp_manage_credential_add_share_login'
        operation: Literal['smb-credential', '']
        data: SmbCredentialAnswer
    return McpManageCredentialAddShareLoginAnswer


def _McpManageCredentialSealSshKeyAnswer() -> type[Declared]:
    class McpManageCredentialSealSshKeyAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-credential seal-ssh-key answers when it succeeded: seal-ssh-key's answer, as the node sends it."

        object_name = 'output_mcp_manage_credential_seal_ssh_key'
        operation: Literal['seal-ssh-key', '']
        data: SealSshKeyAnswer
    return McpManageCredentialSealSshKeyAnswer


def _McpManageSqlTaskAddCommandAnswer() -> type[Declared]:
    class McpManageSqlTaskAddCommandAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-sql-task add-command answers when it succeeded: sql-command-add's answer, as the node sends it."

        object_name = 'output_mcp_manage_sql_task_add_command'
        operation: Literal['sql-command-add', '']
        data: RegistrationAnswer
    return McpManageSqlTaskAddCommandAnswer


def _McpManageSqlTaskAddTargetAnswer() -> type[Declared]:
    class McpManageSqlTaskAddTargetAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-sql-task add-target answers when it succeeded: sql-target-add's answer, as the node sends it."

        object_name = 'output_mcp_manage_sql_task_add_target'
        operation: Literal['sql-target-add', '']
        data: RegistrationAnswer
    return McpManageSqlTaskAddTargetAnswer


def _McpManageMetricSwitchAnswer() -> type[Declared]:
    class McpManageMetricSwitchAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-metric switch answers when it succeeded: metric-toggle's answer, as the node sends it."

        object_name = 'output_mcp_manage_metric_switch'
        operation: Literal['metric-toggle', '']
        data: ConfigEditAnswer
    return McpManageMetricSwitchAnswer


def _McpManageMetricSetSeverityAnswer() -> type[Declared]:
    class McpManageMetricSetSeverityAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-metric set-severity answers when it succeeded: metric-severity's answer, as the node sends it."

        object_name = 'output_mcp_manage_metric_set_severity'
        operation: Literal['metric-severity', '']
        data: ConfigEditAnswer
    return McpManageMetricSetSeverityAnswer


def _McpManageMetricSetEnvAnswer() -> type[Declared]:
    class McpManageMetricSetEnvAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-metric set-env answers when it succeeded: metric-env's answer, as the node sends it."

        object_name = 'output_mcp_manage_metric_set_env'
        operation: Literal['metric-env', '']
        data: ConfigEditAnswer
    return McpManageMetricSetEnvAnswer


def _McpManageAppCommandSetAnswer() -> type[Declared]:
    class McpManageAppCommandSetAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-app-command set answers when it succeeded: app-command-set's answer, as the node sends it."

        object_name = 'output_mcp_manage_app_command_set'
        operation: Literal['app-command-set', '']
        data: ConfigEditAnswer
    return McpManageAppCommandSetAnswer


def _McpManageConfigRemoveEntryAnswer() -> type[Declared]:
    class McpManageConfigRemoveEntryAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-config remove-entry answers when it succeeded: entry-remove's answer, as the node sends it."

        object_name = 'output_mcp_manage_config_remove_entry'
        operation: Literal['entry-remove', '']
        data: EntryRemoveAnswer
    return McpManageConfigRemoveEntryAnswer


def _McpManageConfigUpgradeAnswer() -> type[Declared]:
    class McpManageConfigUpgradeAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-config upgrade answers when it succeeded: upgrade-config's answer, as the node sends it."

        object_name = 'output_mcp_manage_config_upgrade'
        operation: Literal['upgrade-config', '']
        data: ConfigMigrationAnswer
    return McpManageConfigUpgradeAnswer


def _McpManageConfigStandardizeNamesAnswer() -> type[Declared]:
    class McpManageConfigStandardizeNamesAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-config standardize-names answers when it succeeded: standardize-field-names's answer, as the node sends it."

        object_name = 'output_mcp_manage_config_standardize_names'
        operation: Literal['standardize-field-names', '']
        data: ConfigMigrationAnswer
    return McpManageConfigStandardizeNamesAnswer


def _McpManageConfigLiftExampleAnswer() -> type[Declared]:
    class McpManageConfigLiftExampleAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-config lift-example answers when it succeeded: lift-example's answer, as the node sends it."

        object_name = 'output_mcp_manage_config_lift_example'
        operation: Literal['lift-example', '']
        data: ExampleLiftAnswer
    return McpManageConfigLiftExampleAnswer


def _McpManageConfigEncryptSecretsAnswer() -> type[Declared]:
    class McpManageConfigEncryptSecretsAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-config encrypt-secrets answers when it succeeded: encrypt-secret's answer, as the node sends it."

        object_name = 'output_mcp_manage_config_encrypt_secrets'
        operation: Literal['encrypt-secret', '']
        data: EncryptSecretAnswer
    return McpManageConfigEncryptSecretsAnswer


def _McpManageHostRestartHostAnswer() -> type[Declared]:
    class McpManageHostRestartHostAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-host restart-host answers when it succeeded: host-restart's answer, as the node sends it."

        object_name = 'output_mcp_manage_host_restart_host'
        operation: Literal['host-restart', '']
        data: GateReportAnswer
    return McpManageHostRestartHostAnswer


def _McpManageHostInstallUpdatesAnswer() -> type[Declared]:
    class McpManageHostInstallUpdatesAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-host install-updates answers when it succeeded: host-updates's answer, as the node sends it."

        object_name = 'output_mcp_manage_host_install_updates'
        operation: Literal['host-updates', '']
        data: GateReportAnswer
    return McpManageHostInstallUpdatesAnswer


def _McpManageHostServiceAnswer() -> type[Declared]:
    class McpManageHostServiceAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-host start-service / stop-service / restart-service answer when they succeeded: service-action's answer, as the node sends it."

        object_name = 'output_mcp_manage_host_service'
        operation: Literal['host-service', '']
        data: GateReportAnswer
    return McpManageHostServiceAnswer


def _McpManageJobDisableAnswer() -> type[Declared]:
    class McpManageJobDisableAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-job disable answers when it succeeded: disable-job's answer, as the node sends it."

        object_name = 'output_mcp_manage_job_disable'
        operation: Literal['disable-job', '']
        data: GateReportAnswer
    return McpManageJobDisableAnswer


def _McpManageJobStartAnswer() -> type[Declared]:
    class McpManageJobStartAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-job start answers when it succeeded: start-job's answer, as the node sends it."

        object_name = 'output_mcp_manage_job_start'
        operation: Literal['start-job', '']
        data: GateReportAnswer
    return McpManageJobStartAnswer


def _McpManageLabDatabaseMoveAnswer() -> type[Declared]:
    class McpManageLabDatabaseMoveAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-lab-database move answers when it succeeded: move-db-docker's answer, as the node sends it."

        object_name = 'output_mcp_manage_lab_database_move'
        operation: Literal['move-db-docker', '']
        data: MoveDbDockerAnswer
    return McpManageLabDatabaseMoveAnswer


def _McpManageLabDatabaseCreateAnswer() -> type[Declared]:
    class McpManageLabDatabaseCreateAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What manage-lab-database create answers when it succeeded: create-db-docker's answer, as the node sends it."

        object_name = 'output_mcp_manage_lab_database_create'
        operation: Literal['create-db-docker', '']
        data: CreateDbDockerAnswer
    return McpManageLabDatabaseCreateAnswer


def _McpKillSessionAnswer() -> type[Declared]:
    class McpKillSessionAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What kill-session answers when it succeeded: kill-spid's answer, as the node sends it."

        object_name = 'output_mcp_kill_session'
        operation: Literal['kill-spid', '']
        data: GateReportAnswer
    return McpKillSessionAnswer


def _McpShrinkLogAnswer() -> type[Declared]:
    class McpShrinkLogAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What shrink-log answers when it succeeded: shrink-log's answer, as the node sends it."

        object_name = 'output_mcp_shrink_log'
        operation: Literal['shrink-log', '']
        data: GateReportAnswer
    return McpShrinkLogAnswer


def _McpApplyPatchAnswer() -> type[Declared]:
    class McpApplyPatchAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What apply-patch answers when it succeeded: sqlserver-apply-cu's answer, as the node sends it."

        object_name = 'output_mcp_apply_patch'
        operation: Literal['sqlserver-apply-cu', '']
        data: GateReportAnswer
    return McpApplyPatchAnswer


def _McpCopySchemaAnswer() -> type[Declared]:
    class McpCopySchemaAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What copy-schema answers when it succeeded: copy-schema's answer, as the node sends it."

        object_name = 'output_mcp_copy_schema'
        operation: Literal['copy-schema', '']
        data: CopySchemaAnswer
    return McpCopySchemaAnswer


def _McpCopyInstanceMetadataReplayAnswer() -> type[Declared]:
    class McpCopyInstanceMetadataReplayAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What copy-instance-metadata replay answers when it succeeded: sqlserver-replay-instance's answer, as the node sends it."

        object_name = 'output_mcp_copy_instance_metadata_replay'
        operation: Literal['sqlserver-replay-instance', '']
        data: GateReportAnswer
    return McpCopyInstanceMetadataReplayAnswer


def _McpCopyInstanceMetadataExportAnswer() -> type[Declared]:
    class McpCopyInstanceMetadataExportAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What copy-instance-metadata export answers when it succeeded: sqlserver-export-instance's answer, as the node sends it."

        object_name = 'output_mcp_copy_instance_metadata_export'
        operation: Literal['sqlserver-export-instance', '']
        data: GateReportAnswer
    return McpCopyInstanceMetadataExportAnswer


def _McpCopyFilesDirectAnswer() -> type[Declared]:
    class McpCopyFilesDirectAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What copy-files direct answers when it succeeded: copy-files's answer, as the node sends it."

        object_name = 'output_mcp_copy_files_direct'
        operation: Literal['copy-files', '']
        data: CopyFilesAnswer
    return McpCopyFilesDirectAnswer


def _McpCopyFilesRelayAnswer() -> type[Declared]:
    class McpCopyFilesRelayAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What copy-files relay answers when it succeeded: relay-file's answer, as the node sends it."

        object_name = 'output_mcp_copy_files_relay'
        operation: Literal['relay-file', '']
        data: FileRelayAnswer
    return McpCopyFilesRelayAnswer


def _McpSendFileFileAnswer() -> type[Declared]:
    class McpSendFileFileAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What send-file file answers when it succeeded: send-file's answer, as the node sends it."

        object_name = 'output_mcp_send_file_file'
        operation: Literal['send-file', '']
        data: FileCopyAnswer
    return McpSendFileFileAnswer


def _McpSendFileArchiveAnswer() -> type[Declared]:
    class McpSendFileArchiveAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What send-file archive answers when it succeeded: push-file's answer, as the node sends it."

        object_name = 'output_mcp_send_file_archive'
        operation: Literal['push-file', '']
        data: FilePullPushAnswer
    return McpSendFileArchiveAnswer


def _McpDeleteFilesStrayFileAnswer() -> type[Declared]:
    class McpDeleteFilesStrayFileAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What delete-files stray-file answers when it succeeded: delete-file's answer, as the node sends it."

        object_name = 'output_mcp_delete_files_stray_file'
        operation: Literal['delete-file', '']
        data: FileDeleteAnswer
    return McpDeleteFilesStrayFileAnswer


def _McpDeleteFilesVerifiedAnswer() -> type[Declared]:
    class McpDeleteFilesVerifiedAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What delete-files verified answers when it succeeded: delete-verified-files's answer, as the node sends it."

        object_name = 'output_mcp_delete_files_verified'
        operation: Literal['delete-verified-files', '']
        data: FilesDeleteVerifiedAnswer
    return McpDeleteFilesVerifiedAnswer


def _McpDeleteFilesEmptyFoldersAnswer() -> type[Declared]:
    class McpDeleteFilesEmptyFoldersAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What delete-files empty-folders answers when it succeeded: delete-empty-folders's answer, as the node sends it."

        object_name = 'output_mcp_delete_files_empty_folders'
        operation: Literal['delete-empty-folders', '']
        data: FoldersDeleteEmptyAnswer
    return McpDeleteFilesEmptyFoldersAnswer


def _McpDeleteFilesShareFileAnswer() -> type[Declared]:
    class McpDeleteFilesShareFileAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What delete-files share-file answers when it succeeded: smb-delete's answer, as the node sends it."

        object_name = 'output_mcp_delete_files_share_file'
        operation: Literal['smb-delete', '']
        data: SmbDeleteAnswer
    return McpDeleteFilesShareFileAnswer


def _McpEncryptFileAnswer() -> type[Declared]:
    class McpEncryptFileAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What encrypt-file answers when it succeeded: encrypt-file's answer, as the node sends it."

        object_name = 'output_mcp_encrypt_file'
        operation: Literal['encrypt-file', '']
        data: FileEncryptAnswer
    return McpEncryptFileAnswer


def _McpRequestKeyAnswer() -> type[Declared]:
    class McpRequestKeyAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What request-key answers when it succeeded: key-request's answer, as the node sends it."

        object_name = 'output_mcp_request_key'
        operation: Literal['key-request', '']
        data: KeyRequestAnswer
    return McpRequestKeyAnswer


def _McpCreateToolRootAnswer() -> type[Declared]:
    class McpCreateToolRootAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What create-tool-root answers when it succeeded: init's answer, as the node sends it."

        object_name = 'output_mcp_create_tool_root'
        operation: Literal['init', '']
        data: InitAnswer
    return McpCreateToolRootAnswer


def _McpExportConfigAnswer() -> type[Declared]:
    class McpExportConfigAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What export-config answers when it succeeded: export-data's answer, as the node sends it."

        object_name = 'output_mcp_export_config'
        operation: Literal['export-data', '']
        data: ExportDataAnswer
    return McpExportConfigAnswer


def _McpImportConfigAnswer() -> type[Declared]:
    class McpImportConfigAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What import-config answers when it succeeded: import-data's answer, as the node sends it."

        object_name = 'output_mcp_import_config'
        operation: Literal['import-data', '']
        data: ImportDataAnswer
    return McpImportConfigAnswer


def _McpBuildShowcaseAnswer() -> type[Declared]:
    class McpBuildShowcaseAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What build-showcase answers when it succeeded: build-showcase's answer, as the node sends it."

        object_name = 'output_mcp_build_showcase'
        operation: Literal['build-showcase', '']
        data: ShowcaseAnswer
    return McpBuildShowcaseAnswer


def _McpBuildInventorySummaryAnswer() -> type[Declared]:
    class McpBuildInventorySummaryAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        "What build-inventory-summary answers when it succeeded: inventory-summary's answer, as the node sends it."

        object_name = 'output_mcp_build_inventory_summary'
        operation: Literal['inventory-summary', '']
        data: InventorySummaryAnswer
    return McpBuildInventorySummaryAnswer


def _McpReadQueryPlanDataAnswer() -> type[Declared]:
    class McpReadQueryPlanDataAnswer(Declared):
        "query-plan's answer as the node sends it: the summary, the plan document only with plan_xml."

        object_name = 'output_mcp_read_query_plan_data'
        plan_chars: Annotated[StrictInt, Field(ge=0)] | None = None
        plan_note: StrictStr | None = None
        server_id: StrictStr | None = None
        db_type: StrictStr | None = None
        database_name: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        plan: StrictStr | None = None
        plan_truncated: StrictBool | None = None
        estimated_cost: Annotated[StrictFloat, Field(ge=0)] | None = None
        estimated_rows: Annotated[StrictFloat, Field(ge=0)] | None = None
        top_operators: list[Any] | None = None
        missing_indexes: list[Any] | None = None
    return McpReadQueryPlanDataAnswer


def _McpRunSqlWriteAnswer() -> type[Declared]:
    class McpRunSqlWriteAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        'What run-sql-write answers with format json: what the statement did, and where.'

        object_name = 'output_mcp_run_sql_write'
        operation: Literal['run-sql-write', '']
        data: McpRunSelectDataAnswer
    return McpRunSqlWriteAnswer


def _McpRunSqlWriteRenderedAnswer() -> type[Declared]:
    class McpRunSqlWriteRenderedAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        'What run-sql-write answers with a format other than json: the result as text, or the workbook it wrote.'

        object_name = 'output_mcp_run_sql_write_rendered'
        exactly_one_of: ClassVar[tuple[tuple[str, ...], ...]] = (('output', 'file'),)
        operation: Literal['run-sql-write', '']
        untrusted: Annotated[StrictStr, NOT_BLANK]
        output: StrictStr | None = None
        file: McpRunSelectFileAnswer | None = None
        stderr: StrictStr | None = None
    return McpRunSqlWriteRenderedAnswer


def _McpCheckInstanceRestoreAnswer() -> type[Declared]:
    class McpCheckInstanceRestoreAnswer(Declared):
        "What check-instance restore answers: the restore entry's plan, nothing restored."

        object_name = 'output_mcp_check_instance_restore'
        untrusted: Annotated[StrictStr, NOT_BLANK] | None = None
        success: StrictBool
        operation: Literal['restore-entry-plan', '']
        restore_id: Annotated[StrictStr, NOT_BLANK]
        dry_run: StrictBool
        output: StrictStr
    return McpCheckInstanceRestoreAnswer


def _McpRunRestoreEntryPlanAnswer() -> type[Declared]:
    class McpRunRestoreEntryPlanAnswer(Declared):
        "What run-restore entry answers with dry_run true: the entry's plan, nothing restored."

        object_name = 'output_mcp_run_restore_entry_plan'
        untrusted: Annotated[StrictStr, NOT_BLANK] | None = None
        success: StrictBool
        operation: Literal['restore-entry', '']
        restore_id: Annotated[StrictStr, NOT_BLANK]
        dry_run: StrictBool
        output: StrictStr
    return McpRunRestoreEntryPlanAnswer


def _McpRunRestoreEntryStartedAnswer() -> type[Declared]:
    class McpRunRestoreEntryStartedAnswer(Declared):
        'What run-restore entry answers with dry_run false: the restore started on the node, and how to follow it.'

        object_name = 'output_mcp_run_restore_entry_started'
        success: StrictBool
        operation: Literal['restore-entry', '']
        restore_id: Annotated[StrictStr, NOT_BLANK]
        started: StrictBool
        pid: Annotated[StrictInt, Field(ge=0)] | None
        log: Annotated[StrictStr, NOT_BLANK]
        follow: StrictStr
        message: StrictStr
    return McpRunRestoreEntryStartedAnswer


def _McpReadStoreSchemaAnswer() -> type[Declared]:
    class McpReadStoreSchemaAnswer(Declared):
        "What read-store schema answers: the tables the caller may read with their columns, or one table's columns with their types."

        object_name = 'output_mcp_read_store_schema'
        exactly_one_of: ClassVar[tuple[tuple[str, ...], ...]] = (('tables', 'table'),)
        untrusted: Annotated[StrictStr, NOT_BLANK] | None = None
        tables: dict[str, Any] | None = None
        table: StrictStr | None = None
        columns: list[dict[str, Any]] | None = None
    return McpReadStoreSchemaAnswer


def _McpReadStoreQueryAnswer() -> type[Declared]:
    class McpReadStoreQueryAnswer(Declared):
        'What read-store query answers: the rows of one read-only SELECT on the store.'

        object_name = 'output_mcp_read_store_query'
        untrusted: Annotated[StrictStr, NOT_BLANK] | None = None
        columns: list[StrictStr]
        rows: list[list[JsonValue | None]]
        row_count: Annotated[StrictInt, Field(ge=0)]
        truncated: StrictBool
    return McpReadStoreQueryAnswer


def _McpPrintedTextAnswer() -> type[Declared]:
    class McpPrintedTextAnswer(MODELS['output_mcp_answer']):  # type: ignore[misc]
        'What a command operation answers when its request asked for a format other than json and the command printed text: the text, as it printed it.'

        object_name = 'output_mcp_printed_text'
        operation: Literal['check-credentials', 'check-objects', 'check-references', 'encrypt-secret', 'export-data', 'guide', 'import-data', 'init', 'list-targets', 'pack-backup', 'pack-files', 'run-cmd', 'self-status', '']
        output: StrictStr
        stderr: StrictStr
    return McpPrintedTextAnswer


def _McpListObjectsDatabasesRequest() -> type[Declared]:
    class McpListObjectsDatabasesRequest(Declared):
        "What list-objects databases takes over MCP: the fields of list-databases's request it reads, and the server it runs on."

        object_name = 'input_mcp_list_objects_databases'
        view: Literal['databases'] = Field(description='Which operation: databases.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        include_system: StrictBool | None = Field(default=None, description='Include system objects.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpListObjectsDatabasesRequest


def _McpListObjectsSchemasRequest() -> type[Declared]:
    class McpListObjectsSchemasRequest(Declared):
        "What list-objects schemas takes over MCP: the fields of list-schemas's request it reads, and the server it runs on."

        object_name = 'input_mcp_list_objects_schemas'
        view: Literal['schemas'] = Field(description='Which operation: schemas.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='One database.')
        include_system: StrictBool | None = Field(default=None, description='Include system objects.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpListObjectsSchemasRequest


def _McpListObjectsJobsRequest() -> type[Declared]:
    class McpListObjectsJobsRequest(Declared):
        "What list-objects jobs takes over MCP: the fields of list-jobs's request it reads, and the server it runs on."

        object_name = 'input_mcp_list_objects_jobs'
        view: Literal['jobs'] = Field(description='Which operation: jobs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='One database.')
        enabled_only: StrictBool | None = Field(default=None, description='Only enabled jobs.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpListObjectsJobsRequest


def _McpListFilesFolderRequest() -> type[Declared]:
    class McpListFilesFolderRequest(Declared):
        "What list-files folder takes over MCP: the fields of list-files's request it reads."

        object_name = 'input_mcp_list_files_folder'
        view: Literal['folder'] = Field(description='Which operation: folder.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        folder: Annotated[StrictStr, NOT_BLANK] = Field(description='The absolute folder to list; not there is folder_found false.')
        max_files: Annotated[StrictInt, Field(ge=1, le=2000000)] | None = Field(default=None, description='The most entries answered; more is truncated, never cut silently.')
        timeout_seconds: Annotated[StrictInt, Field(ge=10, le=86400)] = Field(description="Seconds the listing may take on the host - required (600 was the code's): the caller's entry's (an offload's hash limit, a restore's staging_listing_timeout_seconds).")
        with_folders: StrictBool | None = Field(default=None, description="True also answers every folder under the folder, as `folders` (0.38.0) - what a staging cleanup names an emptied backup set's folders from.")
    return McpListFilesFolderRequest


def _McpListFilesShareFolderRequest() -> type[Declared]:
    class McpListFilesShareFolderRequest(Declared):
        "What list-files share-folder takes over MCP: the fields of smb-list's request it reads."

        object_name = 'input_mcp_list_files_share_folder'
        view: Literal['share-folder'] = Field(description='Which operation: share-folder.')
        host: StrictStr | None = Field(default=None, description='The machine sharing it: //host/share.')
        share: StrictStr | None = Field(default=None, description="The share's name on that host.")
        username: StrictStr | None = Field(default=None, description='The login. A domain before it (DOMAIN, then a backslash, then the user) is split off, as Windows writes it.')
        domain: StrictStr | None = Field(default=None, description="The login's domain, when not part of username.")
        backend: StrictStr | None = Field(default=None, description="smbclient | unc. Default: unc on Windows (the share's own path, after cmdkey), smbclient elsewhere.")
        min_protocol: StrictStr | None = Field(default=None, description="The oldest SMB dialect smbclient may speak to this share: NT1, SMB2, SMB2_02, SMB2_10, SMB3, SMB3_00, SMB3_02 or SMB3_11. NT1 for a Windows Server 2003 host, which speaks SMB1 only (Samba 4.x starts at SMB2 and times out). Absent keeps smbclient's own minimum; the unc backend ignores it.")
        io_timeout_seconds: Annotated[StrictInt, Field(ge=5, le=3600)] | None = Field(default=None, description="How long smbclient waits for each SMB request (its -t). Absent keeps smbclient's own 20 s; a slow link fails a large file with NT_STATUS_IO_TIMEOUT when one read outwaits it. The offload states it from the entry's offload_smb_timeout_seconds; the unc backend ignores it.")
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='The whole call. Default 600 for a listing or a delete, 3600 for one file.')
        path: StrictStr | None = Field(default=None, description="The folder under the share to list; empty = the share's root.")
        recurse: StrictBool | None = Field(default=None, description='Into subfolders (default true).')
        suffixes: list[StrictStr] | None = Field(default=None, description='Only file names ending in one of these, case-insensitive (e.g. [".bak", ".trn"]).')
    return McpListFilesShareFolderRequest


def _McpListFilesBackupSetsRequest() -> type[Declared]:
    class McpListFilesBackupSetsRequest(Declared):
        "What list-files backup-sets takes over MCP: the fields of list-backup-files's request it reads."

        object_name = 'input_mcp_list_files_backup_sets'
        view: Literal['backup-sets'] = Field(description='Which operation: backup-sets.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        target: McpBackupInstanceRequest | None = Field(default=None, description='The instance that lists its own backup folder.')
        db_type: StrictStr | None = Field(description='The engine the files belong to.')
        path: StrictStr | None = Field(description='The folder the backups are in, as the host or the instance that holds it names it.')
        database_name: StrictStr | None = Field(default=None, description='One database.')
        kinds: list[Literal['full', 'diff', 'log', 'controlfile']] | None = Field(default=None, description='Which kinds of backup. Left out, full, diff and log.')
        latest: StrictBool | None = Field(default=None, description='Only the newest per database and kind.')
        after: StrictStr | None = Field(default=None, description="Only backups finished after this moment, YYYY-MM-DD HH:MM:SS on the server's own clock.")
        before: StrictStr | None = Field(default=None, description="Only backups finished before this moment, YYYY-MM-DD HH:MM:SS on the server's own clock.")
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="Oracle and PostgreSQL: how long RMAN's report or the directory walk may run - required, 10 and up: a configured entry's listing_timeout_seconds. SQL Server is listed through the instance.")
        wal_segments: StrictBool | None = Field(default=None, description="PostgreSQL (0.35.0): answer every segment name under wal/ on the log row - what a restore's WAL continuity is read from. Off by default: a cluster archives thousands.")
    return McpListFilesBackupSetsRequest


def _McpListFilesPrunePlanRequest() -> type[Declared]:
    class McpListFilesPrunePlanRequest(Declared):
        "What list-files prune-plan takes over MCP: the fields of prune-backup-files's request it reads."

        object_name = 'input_mcp_list_files_prune_plan'
        view: Literal['prune-plan'] = Field(description='Which operation: prune-plan.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        target: McpBackupInstanceRequest | None = Field(default=None, description='The instance that lists its own backup folder.')
        db_type: StrictStr | None = Field(description='The engine the files belong to.')
        path: StrictStr | None = Field(description='The folder the backups are in, as the host or the instance that holds it names it.')
        database_name: StrictStr | None = Field(default=None, description='One database.')
        kinds: list[Literal['full', 'diff', 'log', 'controlfile']] | None = Field(default=None, description='Which kinds of backup. Left out, full, diff and log.')
        latest: StrictBool | None = Field(default=None, description='Only the newest per database and kind.')
        after: StrictStr | None = Field(default=None, description="Only backups finished after this moment, YYYY-MM-DD HH:MM:SS on the server's own clock.")
        before: StrictStr | None = Field(default=None, description="Only backups finished before this moment, YYYY-MM-DD HH:MM:SS on the server's own clock.")
        mode: StrictStr | None = Field(default=None, description='How obsolescence is judged.')
        cleanup_retention: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long files are kept.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="Oracle and PostgreSQL: how long RMAN's report or the directory walk may run - required, 10 and up: a configured entry's listing_timeout_seconds. SQL Server is listed through the instance.")
        wal_segments: StrictBool | None = Field(default=None, description="PostgreSQL (0.35.0): answer every segment name under wal/ on the log row - what a restore's WAL continuity is read from. Off by default: a cluster archives thousands.")
    return McpListFilesPrunePlanRequest


def _McpReadInstanceStatusRequest() -> type[Declared]:
    class McpReadInstanceStatusRequest(Declared):
        "What read-instance status takes over MCP: the fields of db-status's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_instance_status'
        view: Literal['status'] = Field(description='Which operation: status.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        depth: StrictStr | None = Field(default=None, description='instance | database | schema.')
        database_name: StrictStr | None = Field(default=None, description='One database.')
        database_names: list[StrictStr] | None = Field(default=None, description='Which databases, at depth database.')
    return McpReadInstanceStatusRequest


def _McpReadInstanceRequestsRequest() -> type[Declared]:
    class McpReadInstanceRequestsRequest(Declared):
        "What read-instance requests takes over MCP: the fields of db-activity's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_instance_requests'
        view: Literal['requests'] = Field(description='Which operation: requests.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='The database to read in; SQL Server: else master.')
        max_rows: Annotated[StrictInt, Field(ge=1, le=1000)] | None = Field(default=None, description='Rows at most, 1 to 1000 (default 50).')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadInstanceRequestsRequest


def _McpReadInstanceBlockingRequest() -> type[Declared]:
    class McpReadInstanceBlockingRequest(Declared):
        "What read-instance blocking takes over MCP: the fields of db-activity's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_instance_blocking'
        view: Literal['blocking'] = Field(description='Which operation: blocking.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='The database to read in; SQL Server: else master.')
        max_rows: Annotated[StrictInt, Field(ge=1, le=1000)] | None = Field(default=None, description='Rows at most, 1 to 1000 (default 50).')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadInstanceBlockingRequest


def _McpReadInstanceWaitsRequest() -> type[Declared]:
    class McpReadInstanceWaitsRequest(Declared):
        "What read-instance waits takes over MCP: the fields of db-activity's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_instance_waits'
        view: Literal['waits'] = Field(description='Which operation: waits.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='The database to read in; SQL Server: else master.')
        max_rows: Annotated[StrictInt, Field(ge=1, le=1000)] | None = Field(default=None, description='Rows at most, 1 to 1000 (default 50).')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadInstanceWaitsRequest


def _McpReadInstanceTopQueriesRequest() -> type[Declared]:
    class McpReadInstanceTopQueriesRequest(Declared):
        "What read-instance top-queries takes over MCP: the fields of db-activity's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_instance_top_queries'
        view: Literal['top-queries'] = Field(description='Which operation: top-queries.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='The database to read in; SQL Server: else master.')
        max_rows: Annotated[StrictInt, Field(ge=1, le=1000)] | None = Field(default=None, description='Rows at most, 1 to 1000 (default 50).')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadInstanceTopQueriesRequest


def _McpReadInstanceDeadlocksRequest() -> type[Declared]:
    class McpReadInstanceDeadlocksRequest(Declared):
        "What read-instance deadlocks takes over MCP: the fields of db-activity's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_instance_deadlocks'
        view: Literal['deadlocks'] = Field(description='Which operation: deadlocks.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='The database to read in; SQL Server: else master.')
        max_rows: Annotated[StrictInt, Field(ge=1, le=1000)] | None = Field(default=None, description='Rows at most, 1 to 1000 (default 50).')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadInstanceDeadlocksRequest


def _McpReadInstanceErrorlogRequest() -> type[Declared]:
    class McpReadInstanceErrorlogRequest(Declared):
        "What read-instance errorlog takes over MCP: the fields of db-activity's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_instance_errorlog'
        view: Literal['errorlog'] = Field(description='Which operation: errorlog.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='The database to read in; SQL Server: else master.')
        max_rows: Annotated[StrictInt, Field(ge=1, le=1000)] | None = Field(default=None, description='Rows at most, 1 to 1000 (default 50).')
        log_number: Annotated[StrictInt, Field(ge=0, le=99)] | None = Field(default=None, description='Which error log, 0 the current one (default), 1 the one before the last restart or cycle (PostgreSQL: the log files newest first). Oracle and MySQL keep one: 0 only.')
        search: StrictStr | None = Field(default=None, description='Only the lines holding this text (case-insensitive), at most 200 characters.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadInstanceErrorlogRequest


def _McpReadInstanceTransactionsRequest() -> type[Declared]:
    class McpReadInstanceTransactionsRequest(Declared):
        "What read-instance transactions takes over MCP: the fields of trace-session's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_instance_transactions'
        view: Literal['transactions'] = Field(description='Which operation: transactions.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        session_id: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Only this session.')
        blocking_only: StrictBool | None = Field(default=None, description='Only the sessions that block another.')
        min_tran_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Only transactions open this long - a session that blocks another is listed whatever its age.')
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description='How long the statement may run.')
        database_name: StrictStr | None = Field(default=None, description='The database the trace connects to.')
    return McpReadInstanceTransactionsRequest


def _McpReadObjectTableRequest() -> type[Declared]:
    class McpReadObjectTableRequest(Declared):
        "What read-object table takes over MCP: the fields of table-info's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_object_table'
        view: Literal['table'] = Field(description='Which operation: table.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='The database to read in; SQL Server: else master.')
        f_object: StrictStr | None = Field(default=None, alias='object', description='The object, `name`, `schema.name` or `[schema].[name]`.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadObjectTableRequest


def _McpReadObjectSourceRequest() -> type[Declared]:
    class McpReadObjectSourceRequest(Declared):
        "What read-object source takes over MCP: the fields of object-source's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_object_source'
        view: Literal['source'] = Field(description='Which operation: source.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='The database to read in; SQL Server: else master.')
        f_object: StrictStr | None = Field(default=None, alias='object', description='The object, `name`, `schema.name` or `[schema].[name]`.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadObjectSourceRequest


def _McpReadQueryPlanRequest() -> type[Declared]:
    class McpReadQueryPlanRequest(Declared):
        "What read-query-plan takes over MCP: the fields of query-plan's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_query_plan'
        plan_xml: StrictBool | None = Field(default=None, description="The plan document itself beside its summary (cost, top operators, missing indexes). Absent or false: the summary and the document's length - a plan is tens of thousands of characters.")
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='The database to read in; SQL Server: else master.')
        sql_text: StrictStr | None = Field(default=None, description='The one statement to compile - never run.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadQueryPlanRequest


def _McpReadFileContentRequest() -> type[Declared]:
    class McpReadFileContentRequest(Declared):
        "What read-file content takes over MCP: the fields of read-file's request it reads."

        object_name = 'input_mcp_read_file_content'
        view: Literal['content'] = Field(description='Which operation: content.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        path: Annotated[StrictStr, NOT_BLANK] = Field(description="The one file, in full - never a pattern, a link or a '..' segment.")
        max_bytes: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description='The largest file read; default 1048576, at most 16777216.')
        timeout_seconds: Annotated[StrictInt, Field(ge=10)] | None = Field(default=None, description='Seconds the host may take; default 120.')
    return McpReadFileContentRequest


def _McpReadFileSha256Request() -> type[Declared]:
    class McpReadFileSha256Request(Declared):
        "What read-file sha256 takes over MCP: the fields of file-checksum's request it reads."

        object_name = 'input_mcp_read_file_sha256'
        view: Literal['sha256'] = Field(description='Which operation: sha256.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        paths: list[StrictStr] | None = Field(default=None, description='The files to hash, full paths as that host sees them - or give folder instead.')
        algorithm: StrictStr | None = Field(default=None, description='sha256 - the only one; stated so another is a choice, not a surprise.')
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(description="Seconds the hashing may take - a large FULL hashes at disk speed. Required (3600 was the code's): the caller's entry's hash_timeout_seconds.")
        folder: StrictStr | None = Field(default=None, description='Instead of paths: every file under this folder, listed on the host (find, or Get-ChildItem -Recurse) and hashed there - a catalog backfill (0.34.0).')
        include: list[StrictStr] | None = Field(default=None, description='With folder: file name patterns, case-insensitive ("*.bak"); default every file.')
        container: StrictStr | None = Field(default=None, description="With folder: the folder is a path inside this container, translated to the host's through its mounts (docker inspect).")
        max_files: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description='With folder: at most this many files (default 5000); more is answered as truncated, never cut silently.')
    return McpReadFileSha256Request


def _McpReadHostFactsRequest() -> type[Declared]:
    class McpReadHostFactsRequest(Declared):
        "What read-host facts takes over MCP: the fields of host-facts's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_host_facts'
        view: Literal['facts'] = Field(description='Which operation: facts.')
        wait: McpWaitFactsRequest | None = Field(default=None, description="The limits of each step, for this run only: laid over the node's maintenance policy.")
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        platform: StrictStr | None = Field(default=None, description='What the host runs, windows or linux, when the inventory does not say.')
        services: list[StrictStr] | None = Field(default=None, description='The services, by their names on the host.')
        evidence: StrictStr | StrictBool | None = Field(default=None, description='Keep the evidence of the run in a file: true in the usual folder, or the folder to write it in.')
    return McpReadHostFactsRequest


def _McpReadHostPortsRequest() -> type[Declared]:
    class McpReadHostPortsRequest(Declared):
        "What read-host ports takes over MCP: the fields of probe-host's request it reads, and the server it runs on."

        object_name = 'input_mcp_read_host_ports'
        view: Literal['ports'] = Field(description='Which operation: ports.')
        host: StrictStr | None = Field(default=None, description='The address to probe, where the server is not one of the inventory: give server_id or this.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        ports: list[Annotated[StrictInt, Field(ge=1, le=65535)]] | None = Field(default=None, description='Which ports. Left out, the management and database ones.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpReadHostPortsRequest


def _McpReadNodeStatusRequest() -> type[Declared]:
    class McpReadNodeStatusRequest(Declared):
        "What read-node status takes over MCP: the fields of self-status's request it reads."

        object_name = 'input_mcp_read_node_status'
        view: Literal['status'] = Field(description='Which operation: status.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (default) | txt.')
        last_runs: dict[str, LastRunRequest] | None = Field(default=None, description="The newest run of each app command, {app code: run}. Left out, the answer says they were not stated. Any key: each is an app command's code, of this node's configuration.")
        store_error: StrictStr | None = Field(default=None, description='Why the caller could not read the last runs; shown in their place.')
    return McpReadNodeStatusRequest


def _McpReadNodeKeyRequest() -> type[Declared]:
    class McpReadNodeKeyRequest(Declared):
        "What read-node key takes over MCP: the fields of key-status's request it reads."

        object_name = 'input_mcp_read_node_key'
        view: Literal['key'] = Field(description='Which operation: key.')
        online: StrictBool | None = Field(default=None, description="Ask dbabrain.dev about the key too (GET /key/status, at the key's own signed srv); false reads it offline only.")
    return McpReadNodeKeyRequest


def _McpCheckConfigObjectsRequest() -> type[Declared]:
    class McpCheckConfigObjectsRequest(Declared):
        "What check-config objects takes over MCP: the fields of check-objects's request it reads."

        object_name = 'input_mcp_check_config_objects'
        check: Literal['objects'] = Field(description='Which operation: objects.')
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (default) | txt.')
    return McpCheckConfigObjectsRequest


def _McpCheckConfigReferencesRequest() -> type[Declared]:
    class McpCheckConfigReferencesRequest(Declared):
        "What check-config references takes over MCP: the fields of check-references's request it reads."

        object_name = 'input_mcp_check_config_references'
        check: Literal['references'] = Field(description='Which operation: references.')
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (default) | txt.')
    return McpCheckConfigReferencesRequest


def _McpCheckConfigCredentialsRequest() -> type[Declared]:
    class McpCheckConfigCredentialsRequest(Declared):
        "What check-config credentials takes over MCP: the fields of check-credentials's request it reads."

        object_name = 'input_mcp_check_config_credentials'
        check: Literal['credentials'] = Field(description='Which operation: credentials.')
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (default) | txt.')
    return McpCheckConfigCredentialsRequest


def _McpCheckConfigSecretsRequest() -> type[Declared]:
    class McpCheckConfigSecretsRequest(Declared):
        "What check-config secrets takes over MCP: the fields of check-secret's request it reads."

        object_name = 'input_mcp_check_config_secrets'
        check: Literal['secrets'] = Field(description='Which operation: secrets.')
        refs: list[StrictStr] | None = Field(default=None, description='The password references to try, by name. Left out with match, every one.')
        match: StrictStr | None = Field(default=None, description='Only the references whose name matches this regular expression.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpCheckConfigSecretsRequest


def _McpCheckConfigSecretLiteralsRequest() -> type[Declared]:
    class McpCheckConfigSecretLiteralsRequest(Declared):
        "What check-config secret-literals takes over MCP: the fields of check-secret-literals's request it reads."

        object_name = 'input_mcp_check_config_secret_literals'
        check: Literal['secret-literals'] = Field(description='Which operation: secret-literals.')
        root: StrictStr | None = Field(default=None, description='The folder of the tree to scan.')
        paths: list[StrictStr] | None = Field(default=None, description='The files and folders of the tree to scan. Left out, those that ship.')
        store: StrictStr | None = Field(default=None, description='The secret store compared against.')
    return McpCheckConfigSecretLiteralsRequest


def _McpCheckConfigIdentifiersRequest() -> type[Declared]:
    class McpCheckConfigIdentifiersRequest(Declared):
        "What check-config identifiers takes over MCP: the fields of check-identifiers's request it reads."

        object_name = 'input_mcp_check_config_identifiers'
        check: Literal['identifiers'] = Field(description='Which operation: identifiers.')
        root: StrictStr | None = Field(default=None, description='The folder of the tree to scan.')
        paths: list[StrictStr] | None = Field(default=None, description='The files and folders of the tree to scan. Left out, those that ship.')
        allow: list[StrictStr] | None = Field(default=None, description='Names the scan passes over.')
        extensions: list[StrictStr] | None = Field(default=None, description='The file name endings to read, such as .md.')
        extra_terms: list[StrictStr] | None = Field(default=None, description="More names to find, beside the inventory's.")
        from_inventory: StrictBool | None = Field(default=None, description='Take terms from the inventory.')
        max_examples: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How many places are shown for each name found; 3 when left out.')
    return McpCheckConfigIdentifiersRequest


def _McpCheckInstanceMetadataRequest() -> type[Declared]:
    class McpCheckInstanceMetadataRequest(Declared):
        "What check-instance metadata takes over MCP: the fields of sqlserver-verify-instance's request it reads, and the server it runs on."

        object_name = 'input_mcp_check_instance_metadata'
        check: Literal['metadata'] = Field(description='Which operation: metadata.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        bundle_dir: StrictStr | None = Field(default=None, description='The folder of the exported bundle on this machine.')
    return McpCheckInstanceMetadataRequest


def _McpCheckInstancePatchPrecheckRequest() -> type[Declared]:
    class McpCheckInstancePatchPrecheckRequest(Declared):
        "What check-instance patch-precheck takes over MCP: the fields of sqlserver-precheck's request it reads, and the server it runs on."

        object_name = 'input_mcp_check_instance_patch_precheck'
        check: Literal['patch-precheck'] = Field(description='Which operation: patch-precheck.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        instance_name: StrictStr | None = Field(default=None, description='The instance on the host.')
        installer: StrictStr | None = Field(default=None, description="The installer's file, by its path on the host.")
        installer_sha256: StrictStr | None = Field(default=None, description='The SHA-256 the installer must have.')
        skip_hash: StrictBool | None = Field(default=None, description="Do not check the installer's SHA-256.")
        expected_build: StrictStr | None = Field(default=None, description='The build it should end on.')
        registry_key: StrictStr | None = Field(default=None, description="Where the instance's build is read.")
        setup_account: StrictStr | None = Field(default=None, description='The Windows account setup runs as: it must be a sysadmin of the instance.')
        window: MaintenanceWindowRequest | None = Field(default=None, description='The maintenance window it must fall in. Left out, any time.')
        ignore_window: StrictBool | None = Field(default=None, description='Run even outside window. The evidence says so.')
    return McpCheckInstancePatchPrecheckRequest


def _McpCheckInstancePatchBuildRequest() -> type[Declared]:
    class McpCheckInstancePatchBuildRequest(Declared):
        "What check-instance patch-build takes over MCP: the fields of sqlserver-verify-build's request it reads, and the server it runs on."

        object_name = 'input_mcp_check_instance_patch_build'
        check: Literal['patch-build'] = Field(description='Which operation: patch-build.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        instance_name: StrictStr | None = Field(default=None, description='The instance on the host.')
        expected_build: StrictStr | None = Field(default=None, description='The build it should end on.')
        registry_key: StrictStr | None = Field(default=None, description="Where the instance's build is read.")
    return McpCheckInstancePatchBuildRequest


def _McpCheckInstanceCompareDatabasesRequest() -> type[Declared]:
    class McpCheckInstanceCompareDatabasesRequest(Declared):
        "What check-instance compare-databases takes over MCP: the fields of compare-databases's request it reads."

        object_name = 'input_mcp_check_instance_compare_databases'
        check: Literal['compare-databases'] = Field(description='Which operation: check-instance compare-databases.')
        source: McpDatabaseSideRequest = Field(description='The live side.')
        destination: McpDatabaseSideRequest = Field(description="The other side. With no target it is on the source's instance.")
        tables: list[StrictStr] | None = Field(default=None, description='Globs on schema.table or table, case aside; default every table.')
        exact: StrictBool | None = Field(default=None, description="true: COUNT(*) per table on both sides - true numbers, every table read. Default false: the engine's catalog (SQL Server current, the others' statistics).")
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description="How long each side's connection and reads may take; default 300.")
    return McpCheckInstanceCompareDatabasesRequest


def _McpRunSqlWriteRequest() -> type[Declared]:
    class McpRunSqlWriteRequest(Declared):
        "What run-sql-write takes over MCP: the fields of run-sql's request it reads, and the server it runs on."

        object_name = 'input_mcp_run_sql_write'
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        sql_text: StrictStr | None = Field(default=None, description='The SQL to run. Give it here or as sql_file.')
        sql_file: StrictStr | None = Field(default=None, description='A file holding the SQL, instead of sql_text. Over MCP, below the admin level: a relative path under runtime/output/ of the node.')
        database_name: StrictStr | None = Field(default=None, description='One database.')
        profile: TargetProfileRequest | None = Field(default=None, description='What the server is, where the inventory does not say it.')
        driver: StrictStr | None = Field(default=None, description='The database driver to use, by name, instead of the one chosen for the engine.')
        oracle_client_mode: StrictStr | None = Field(default=None, description='thin | thick.')
        params: list[StrictStr | StrictInt | StrictFloat | StrictBool | list[StrictStr | StrictInt | StrictFloat | StrictBool | None] | None] | None = Field(default=None, description="Values bound to the statement's placeholders, in their order.")
        define: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool] | None = Field(default=None, description="Oracle: the values of the script's &name substitutions, {name: value}. Any key: the names are the statement's own.")
        defines: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool] | None = Field(default=None, description="The same as define, by its plural name. Any key: the names are the statement's own.")
        prelude: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description='SQL text prepended to each batch.')
        named_params: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool | None] | None = Field(default=None, description="Values by name, bound where an Oracle or PostgreSQL statement says :name. Any key: the names are the statement's own.")
        autocommit: StrictBool | None = Field(default=None, description='Commit each statement.')
        commit: StrictBool | None = Field(default=None, description='Keep the changes: commit once at the end. Without it they are rolled back.')
        capture: Literal['first', 'all'] | None = Field(default=None, description='Which result sets to keep: first (the default) or all.')
        max_rows: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='At most this many rows.')
        max_result_sets: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='At most this many result sets.')
        connect_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long connecting may take.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
        output_path: StrictStr | None = Field(default=None, description='Write the rows to a file. Over MCP, below the admin level: a relative path under runtime/output/ of the node.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (default) | txt.')
    return McpRunSqlWriteRequest


def _McpRunSqlScriptRequest() -> type[Declared]:
    class McpRunSqlScriptRequest(Declared):
        "What run-sql-script takes over MCP: the fields of run-sqlcmd's request it reads."

        object_name = 'input_mcp_run_sql_script'
        host: McpSqlcmdHostRequest | None = Field(default=None, description='ssh and winrm: the host sqlcmd runs on.')
        sql: StrictStr | None = Field(description='The batch - for PostgreSQL, MySQL and Oracle the whole script, which the client reads on stdin.')
        instance: StrictStr | None = Field(default=None, description="Where the client connects, as the host running it sees it. SQL Server: the -S (required). PostgreSQL and MySQL: host or host:port (empty = the local socket). Oracle: Easy Connect host:port/service (empty = this host's own database).")
        sqlcmd_path: StrictStr | None = Field(default=None, description='The sqlcmd to run (default sqlcmd).')
        container: StrictStr | None = Field(default=None, description='The container the database runs in: its own client runs the script (docker exec), for a host with none of its own. ssh or local only.')
        username: StrictStr | None = Field(default=None, description='A database login. With password; give neither for -E (SQL Server) or / AS SYSDBA (Oracle).')
        login_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Seconds sqlcmd may take to log in (its -l); 30 when left out.')
        query_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Seconds one batch may run (sqlcmd -t); 0 is no limit.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='The whole run; 0 = none. Past it, the answer says timed_out.')
        via: StrictStr | None = Field(default=None, description='local | ssh (a Linux host) | winrm (a Windows host, through a local Invoke-Command).')
        db_type: StrictStr | None = Field(default=None, description="sqlserver (the default) | postgresql | mysql | oracle - which engine's client runs the script: sqlcmd, psql, mysql or sqlplus.")
        database_name: StrictStr | None = Field(default=None, description="PostgreSQL and MySQL: the database the script runs in (PostgreSQL's default postgres). Not read for SQL Server or Oracle.")
        client_path: StrictStr | None = Field(default=None, description='PostgreSQL, MySQL and Oracle: the client to run (default psql, mysql or sqlplus).')
        role: StrictStr | None = Field(default=None, description='Oracle: the privilege the login connects with - SYSDBA, SYSOPER, SYSBACKUP, SYSDG or SYSKM. With no login at all, / AS SYSDBA.')
    return McpRunSqlScriptRequest


def _McpRunCmdRequest() -> type[Declared]:
    class McpRunCmdRequest(Declared):
        "What run-cmd takes over MCP: the fields of run-cmd's request it reads, and the server it runs on."

        object_name = 'input_mcp_run_cmd'
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        platform: StrictStr | None = Field(default=None, description='windows | linux, when access does not say.')
        profile: TargetProfileRequest | None = Field(default=None, description='What the server is, where the inventory does not say it.')
        command: StrictStr | None = Field(default=None, description='The command line to run. Give it here or as script.')
        script: StrictStr | None = Field(default=None, description="A script's text to run, instead of command.")
        stdin: StrictStr | None = Field(default=None, description="What the command or script reads on its standard input. The way a secret reaches a script: the script is a file on the host while it runs, and nothing secret is written into it (2.0.0). Not with sudo, whose stdin is the login's password; not over WinRM.")
        sudo: StrictBool | None = Field(default=None, description="Run it through sudo, with the login's own password.")
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json | txt | raw.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
    return McpRunCmdRequest


def _McpRunBackupStopRequest() -> type[Declared]:
    class McpRunBackupStopRequest(Declared):
        "What run-backup stop takes over MCP: the fields of backup-stop's request it reads."

        object_name = 'input_mcp_run_backup_stop'
        operation: Literal['stop'] = Field(description='Which operation: stop.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        run_tag: StrictStr | None = Field(description="The run's DBABRAIN_RUN_TAG, <backup_id>_<job_runs id>: its pid file <temp>/dbabrain_runs/<tag>.pid and its sessions' host_name dbabrain:<tag>. A-Z a-z 0-9 _ . -, at most 100.")
        db_type: StrictStr | None = Field(description="The run's engine; sqlserver also ends every session the run opened.")
        env: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool] | None = Field(default=None, description="The run's own login. Four names are read, and any other is not sent: DOCKER_CONTAINER, MSSQL_SERVER, MSSQL_USER, MSSQL_PASSWORD. Any key: the run's whole environment, of which four names are read.")
        timeout_seconds: Annotated[StrictInt, Field(ge=10, le=3600)] = Field(description="Seconds the stop may take - the backup entry's stop_timeout_seconds (120 was the code's). `timeout`, its earlier spelling, is refused.")
    return McpRunBackupStopRequest


def _McpRunBackupStartRequest() -> type[Declared]:
    class McpRunBackupStartRequest(Declared):
        "What run-backup start takes over MCP: the fields of backup-database's request it reads."

        object_name = 'input_mcp_run_backup_start'
        operation: Literal['start'] = Field(description='Which operation: start.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        db_type: StrictStr | None = Field(description='The engine.')
        label: StrictStr | None = Field(default=None, description='What messages call this run, such as SALES/full.')
        level: StrictStr | None = Field(default=None, description='The kind of backup: full, diff or log.')
        script: StrictStr | None = Field(default=None, description="The backup script's text, in the shell of the host. Give it here or as script_path.")
        script_path: StrictStr | None = Field(default=None, description="The backup script's file on this machine, instead of script.")
        env: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool] | None = Field(default=None, description="The variables the backup script reads, {NAME: value}. Any key: the names are the backup script's own.")
        timeout: Annotated[StrictInt, Field(ge=0)] = Field(description='Seconds the script may run; 0 is no limit.')
        hash_timeout_seconds: Annotated[StrictInt, Field(ge=10, le=86400)] = Field(description="How long hashing the new files over the share may take once the script has ended - the entry's hash_timeout_seconds (3600 was the code's).")
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
    return McpRunBackupStartRequest


def _McpManageStagingFinishRequest() -> type[Declared]:
    class McpManageStagingFinishRequest(Declared):
        "What manage-staging finish takes over MCP: the fields of finish-staging's request it reads."

        object_name = 'input_mcp_manage_staging_finish'
        operation: Literal['finish'] = Field(description='Which operation: finish.')
        target: McpStagingTargetRequest | None = Field(description='The host the staging folder is on.')
        target_dir: StrictStr | None = Field(description='The staging directory on the target host - on a windows login a drive path (C:/dbabrain_restore/<restore_id>, either separator); a drive path on any other login is refused.')
        files: list[StagedFileRequest] | None = Field(default=None, description='The files the copy landed.')
        open_for_engine: StrictBool | None = Field(default=None, description="chmod -R a+rX on the target after, for the engine's own uid. Default true. On a windows target nothing is changed: SQL Server's service account reads the folder through its ACL, granted once by the operator.")
    return McpManageStagingFinishRequest


def _McpManageStagingPrepareRequest() -> type[Declared]:
    class McpManageStagingPrepareRequest(Declared):
        "What manage-staging prepare takes over MCP: the fields of prepare-staging's request it reads."

        object_name = 'input_mcp_manage_staging_prepare'
        operation: Literal['prepare'] = Field(description='Which operation: prepare.')
        source: McpSshHostRequest | None = Field(default=None, description='The host the backup is on, over SSH.')
        target: McpStagingTargetRequest | None = Field(default=None, description='The host the staging folder is on.')
        source_dir: StrictStr | None = Field(default=None, description='The backup directory on the source host.')
        target_dir: StrictStr | None = Field(default=None, description='The staging directory on the target host - on a windows login a drive path (C:/dbabrain_restore/<restore_id>, either separator); a drive path on any other login is refused.')
        chain: StagingChainRequest | None = Field(default=None, description="Ask RMAN for the chain at the source: {db_type (oracle - postgresql and sqlserver are refused: their chain is read by LSN from the backup catalog and stated as `include`, 2.2.0), backup_dir (the path RMAN's catalog names), container (where RMAN runs), point_in_time (set: the whole directory - RMAN decides what the moment needs), databases (refused: an RMAN directory holds a whole instance)}.")
        include: list[StrictStr] | None = Field(default=None, description='Path prefixes the restore needs; empty = everything. Stated, it is used as it is; absent, `chain` reads it from the source.')
        window_hours: Annotated[StrictFloat, Field(ge=0)] | None = Field(default=None, description='Also copy every file the source wrote in the last N hours, beside the include - copy_selection window. Ignored when include is empty (everything is copied).')
        make_readable: StrictBool | None = Field(default=None, description='When something under source_dir is not readable by the login: sudo -n chmod -R a+rX on it first (a live archivelog job writes 0640).')
        space_check: RestoreSpaceCheck | None = Field(default=None, description="The room the files still to copy must find on the target before the first one moves: free >= bytes x factor. A restore entry's own space_check, handed on by the app; the same object, the same defaults.")
        staging_marker: StrictStr | None = Field(default=None, description="The name of the file that marks target_dir as this tool's staging folder: only a marked folder is mirrored, and an unmarked one that shares no file with the source is refused. A restore entry's own staging_marker, handed on by the app.")
        replace: list[StrictStr] | None = Field(default=None, description="Relative paths that travel even when the target holds them at the same size and not older: a copy the caller's checksum gate found different.")
        plan_only: StrictBool | None = Field(default=None, description='true: answer only the files the request selects (and the chain, when asked), read from the source; the target is not opened and nothing is prepared.')
        incoming: list[IncomingFileRequest] | None = Field(default=None, description='Instead of a source: the files the caller is about to write, so that the folder is made and its room checked. source, source_dir, chain, include, window_hours, replace and plan_only are then refused.')
        dry_run: StrictBool | None = Field(default=None, description='With incoming (0.39.0): read only - whether target_dir is there and whose, which files are there already, and whether the rest fit, each a verdict; nothing is made or written. Refused without incoming.')
    return McpManageStagingPrepareRequest


def _McpManageInstanceRemoveRequest() -> type[Declared]:
    class McpManageInstanceRemoveRequest(Declared):
        "What manage-instance remove takes over MCP: the fields of instance-remove's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_instance_remove'
        operation: Literal['remove'] = Field(description='Which operation: remove.')
        data_dir: StrictStr | None = Field(default=None, description='The data/ folder the record is removed from.')
        server_id: StrictStr | None = Field(description='The server to remove.')
        apply: StrictBool | None = Field(default=None, description='true removes the record; absent or false answers the plan and writes nothing.')
    return McpManageInstanceRemoveRequest


def _McpManageInstanceRemoveFromReportRequest() -> type[Declared]:
    class McpManageInstanceRemoveFromReportRequest(Declared):
        "What manage-instance remove-from-report takes over MCP: the fields of report-server-remove's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_instance_remove_from_report'
        operation: Literal['remove-from-report'] = Field(description='Which operation: remove-from-report.')
        data_dir: StrictStr | None = Field(default=None, description='The data/ folder the record is removed from.')
        server_id: StrictStr | None = Field(description='The server to take off.')
        inventory: StrictStr | None = Field(default=None, description="The canonical inventory's path.")
        apply: StrictBool | None = Field(default=None, description='true removes the record; absent or false answers the plan and writes nothing.')
    return McpManageInstanceRemoveFromReportRequest


def _McpManageInstanceSetActiveRequest() -> type[Declared]:
    class McpManageInstanceSetActiveRequest(Declared):
        "What manage-instance set-active takes over MCP: the fields of instance-active's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_instance_set_active'
        operation: Literal['set-active'] = Field(description='Which operation: set-active.')
        server_id: Annotated[StrictStr, NOT_BLANK] = Field(description='The instance, as written in db_instances.json.')
        active: StrictBool = Field(description="true switches the record on for every app, false off. metrics.enabled is manage-metric switch's.")
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
    return McpManageInstanceSetActiveRequest


def _McpManageInstanceAddRequest() -> type[Declared]:
    class McpManageInstanceAddRequest(Declared):
        "What manage-instance add takes over MCP: the fields of instance-add's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_instance_add'
        operation: Literal['add'] = Field(description='Which operation: add.')
        server_id: StrictStr | None = Field(description='The name the server is known by everywhere; unique.')
        db_type: StrictStr | None = Field(description='The engine.')
        ip: StrictStr | None = Field(description="The server's address.")
        site: Annotated[StrictStr, NOT_BLANK] = Field(description='Which site or company the machine belongs to. Required to register; a keep_default request writes no inventory field and carries none.')
        environment: Annotated[StrictStr, NOT_BLANK] = Field(description='Whether the machine is production, and how a person groups it. Required to register - a restore onto a target whose record states no environment is refused, and only the owner knows it; a keep_default request carries none.')
        port: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Its port.')
        service_name: StrictStr | None = Field(default=None, description='The service or database the server is known for: a label on SQL Server, the service connected to on Oracle.')
        database_name: StrictStr | None = Field(default=None, description='One database.')
        username: StrictStr | None = Field(default=None, description='The database login.')
        password_ref: StrictStr | None = Field(default=None, description='The reference of a password already in the secret store.')
        credential_name: StrictStr | None = Field(default=None, description="Which login in users.json; default: the instance's own.")
        role: StrictStr | None = Field(default=None, description='What the login is for.')
        replace: StrictBool | None = Field(default=None, description='Overwrite an existing server_id.')
        active: StrictBool | None = Field(default=None, description='Registered switched on (default) or off.')
        keep_default: StrictBool | None = Field(default=None, description="Add this login beside a registered server's default, which stays its default: no inventory field is written.")
        instance_name: StrictStr | None = Field(default=None, description='The instance on the server (SQL Server) or the SID (Oracle).')
        sid: StrictStr | None = Field(default=None, description='The Oracle SID, when it differs from instance_name.')
        major_version: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description='Which SQL variant of a metric runs here.')
        server_name: StrictStr | None = Field(default=None, description="The machine's name as the server reports it.")
        os: StrictStr | None = Field(default=None, description="The machine's operating system and its version, as the machine reports it.")
        platform: Literal['windows', 'linux', ''] | None = Field(default=None, description='Which command dialect the host speaks.')
        owner: StrictStr | None = Field(default=None, description='Who answers for this machine.')
        oracle_home: StrictStr | None = Field(default=None, description='The Oracle home whose sqlplus, rman and imp run for this instance, when Oracle runs on the host itself.')
        pg_bin_dir: StrictStr | None = Field(default=None, description="The folder holding this cluster's PostgreSQL binaries (pg_ctl, pg_combinebackup, psql), when PostgreSQL runs on the host itself.")
        pg_data_dir: StrictStr | None = Field(default=None, description="The cluster's data directory (SHOW data_directory) - where a restore lays the cluster down.")
        container_name: StrictStr | None = Field(default=None, description='The container the engine runs in, for backups and host commands.')
        note: StrictStr | None = Field(default=None, description='What a person should know about this machine.')
    return McpManageInstanceAddRequest


def _McpManageCredentialRotatePasswordRequest() -> type[Declared]:
    class McpManageCredentialRotatePasswordRequest(Declared):
        "What manage-credential rotate-password takes over MCP: the fields of rotate-password's request it reads."

        object_name = 'input_mcp_manage_credential_rotate_password'
        operation: Literal['rotate-password'] = Field(description='Which operation: manage-credential rotate-password.')
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        refs: list[StrictStr] | None = Field(default=None, description='The password references to rotate.')
        match: StrictStr | None = Field(default=None, description='The references whose name matches this regular expression, instead of refs.')
        host_overrides: dict[str, Annotated[StrictStr, NOT_BLANK]] | None = Field(default=None, description="Which node of a cluster to reach, {password reference: address}. Any key: the keys are the estate's own password references.")
        password_length: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long a new password is.')
        plaintext_store: StrictStr | None = Field(default=None, description='Where a plaintext copy goes.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The second answer, where the node's emergency_operations.json asks two for manage-credential rotate-password or does not list it: the ref when the request picks one, `<n> logins` when it picks several.")
    return McpManageCredentialRotatePasswordRequest


def _McpManageCredentialRemoveRequest() -> type[Declared]:
    class McpManageCredentialRemoveRequest(Declared):
        "What manage-credential remove takes over MCP: the fields of credential-remove's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_credential_remove'
        operation: Literal['remove'] = Field(description='Which operation: remove.')
        data_dir: StrictStr | None = Field(default=None, description='The data/ folder the record is removed from.')
        credential_name: StrictStr | None = Field(description='The login to remove.')
        server_id: StrictStr | None = Field(default=None, description="The server whose login it is, where several servers' groups share the name.")
        apply: StrictBool | None = Field(default=None, description='true removes the record; absent or false answers the plan and writes nothing.')
    return McpManageCredentialRemoveRequest


def _McpManageCredentialAddHostLoginRequest() -> type[Declared]:
    class McpManageCredentialAddHostLoginRequest(Declared):
        "What manage-credential add-host-login takes over MCP: the fields of remote-credential-add's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_credential_add_host_login'
        operation: Literal['add-host-login'] = Field(description='Which operation: add-host-login.')
        server_id: StrictStr | None = Field(description='The server whose host login this is, as list-targets names it.')
        host: StrictStr | None = Field(default=None, description="The host's address.")
        server_description: StrictStr | None = Field(default=None, description='What the host is, for whoever reads the credentials.')
        username: StrictStr | None = Field(description='The operating-system account.')
        password_ref: StrictStr | None = Field(default=None, description='The reference of a password already in the secret store.')
        auth_type: StrictStr | None = Field(default=None, description='How the account signs in: password or key.')
        key_file: StrictStr | None = Field(default=None, description="auth_type key: the private key's file.")
        credential_name: StrictStr | None = Field(default=None, description="Which login in users.json; default: the instance's own.")
        role: StrictStr | None = Field(default=None, description='A label of what the login is for.')
        account_owner: StrictStr | None = Field(default=None, description='Who answers for the account.')
        note: StrictStr | None = Field(default=None, description='Why the login exists.')
        method: StrictStr | None = Field(default=None, description='ssh, winrm or wmi: also write how the host is reached, its cmd_access.')
        platform: StrictStr | None = Field(default=None, description='What the host runs: windows or linux.')
        port: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='The port.')
        shell: StrictStr | None = Field(default=None, description='The shell scripts run in on the host, such as bash or powershell.')
        ssl: StrictBool | None = Field(default=None, description='winrm: over HTTPS.')
        enabled: StrictBool | None = Field(default=None, description='Whether that cmd_access is switched on.')
        replace: StrictBool | None = Field(default=None, description="Change the login of that name when there is one, instead of refusing. What the request does not name stays, in the login and in the host's cmd_access; replaced_fields in the answer says each value that went.")
    return McpManageCredentialAddHostLoginRequest


def _McpManageCredentialAddShareLoginRequest() -> type[Declared]:
    class McpManageCredentialAddShareLoginRequest(Declared):
        "What manage-credential add-share-login takes over MCP: the fields of smb-credential's request it reads."

        object_name = 'input_mcp_manage_credential_add_share_login'
        operation: Literal['add-share-login'] = Field(description='Which operation: add-share-login.')
        username: StrictStr | None = Field(default=None, description='The login. A domain before it (DOMAIN, then a backslash, then the user) is split off, as Windows writes it.')
        domain: StrictStr | None = Field(default=None, description="The login's domain, when not part of username.")
        target: StrictStr | None = Field(default=None, description='The host whose UNC paths the stored login opens.')
    return McpManageCredentialAddShareLoginRequest


def _McpManageCredentialSealSshKeyRequest() -> type[Declared]:
    class McpManageCredentialSealSshKeyRequest(Declared):
        "What manage-credential seal-ssh-key takes over MCP: the fields of seal-ssh-key's request it reads."

        object_name = 'input_mcp_manage_credential_seal_ssh_key'
        operation: Literal['seal-ssh-key'] = Field(description='Which operation: manage-credential seal-ssh-key.')
        key_file: StrictStr | None = Field(description="The key's FULL path - this command reads no configuration.")
        passphrase_ref: StrictStr | None = Field(description='The secret ref its random passphrase is stored under; one already holding another value is refused.')
        generate: StrictBool | None = Field(default=None, description='Make a new ed25519 pair at key_file (and its .pub) instead of sealing one; never over a file.')
        comment: StrictStr | None = Field(default=None, description="The .pub's comment when generating (default: the file's name).")
        also_plaintext: StrictBool | None = Field(default=None, description='Also write the ref into secrets/secret_text.json, which deploy regenerates the store from (a master).')
    return McpManageCredentialSealSshKeyRequest


def _McpManageSqlTaskAddCommandRequest() -> type[Declared]:
    class McpManageSqlTaskAddCommandRequest(Declared):
        "What manage-sql-task add-command takes over MCP: the fields of sql-command-add's request it reads."

        object_name = 'input_mcp_manage_sql_task_add_command'
        operation: Literal['add-command'] = Field(description='Which operation: add-command.')
        display_name: StrictStr | None = Field(description="What a person reads as the task's name.")
        db_type: StrictStr | None = Field(description='sqlserver | oracle | postgresql.')
        sql_id: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='The id; the next free one when absent.')
        sql_code: StrictStr | None = Field(default=None, description='The short name logs use for the task.')
        script_type: StrictStr | None = Field(default=None, description='How the SQL is laid out: single (one file), array (a list of files in order) or folder (every *.sql of one).')
        script_path: StrictStr | None = Field(default=None, description='The .sql file (single) or its folder (folder), under the tool root.')
        script_paths: list[StrictStr] | None = Field(default=None, description='script_type array: the .sql files, in the order they run.')
        final_script_paths: list[StrictStr] | None = Field(default=None, description='Files run once after all the others, such as a roll-up.')
        sql_text: StrictStr | None = Field(default=None, description='The SQL itself: it is written to a file, at script_path when given.')
        version_from: StrictStr | None = Field(default=None, description='The first / last SQL Server version the script is for, written into the sql_commands.json record as given - the record holds it as text ("2017").')
        version_to: StrictStr | None = Field(default=None, description='The first / last SQL Server version the script is for, written into the sql_commands.json record as given - the record holds it as text ("2017").')
        parameters: list[TaskParameterRequest] | None = Field(default=None, description='The arguments the script reads.')
        autocommit: StrictBool | None = Field(default=None, description='Commit each statement.')
        progress_per_file: StrictBool | None = Field(default=None, description='Send one message for each file finished.')
        input_type: StrictStr | None = Field(default=None, description="Where the task's rows come from: none, or python (a program run first, stated in input).")
        f_input: TaskProgramRequest | None = Field(default=None, alias='input', description='input_type python: the program run first, whose output the SQL reads.')
        active: StrictBool | None = Field(default=None, description='The scheduler runs the task.')
        note: StrictStr | None = Field(default=None, description='Why it exists.')
        replace: StrictBool | None = Field(default=None, description='Overwrite the task of this sql_id when there is one.')
    return McpManageSqlTaskAddCommandRequest


def _McpManageSqlTaskAddTargetRequest() -> type[Declared]:
    class McpManageSqlTaskAddTargetRequest(Declared):
        "What manage-sql-task add-target takes over MCP: the fields of sql-target-add's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_sql_task_add_target'
        operation: Literal['add-target'] = Field(description='Which operation: add-target.')
        sql_id: Annotated[StrictInt, Field(ge=0)] | None = Field(description='The task to run, by its sql_id.')
        server_id: StrictStr | None = Field(description='The server the task runs on, as list-targets names it; its record in db_instances.json gives the task its engine and instance.')
        target_no: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="The target's number within the task; the next free one when left out.")
        instance_name: StrictStr | None = Field(default=None, description="The server's instance, when it has several.")
        service_name: StrictStr | None = Field(default=None, description='A label.')
        database_name: StrictStr | None = Field(default=None, description='One database.')
        credential_name: Annotated[StrictStr, NOT_BLANK] = Field(description="Which login in users.json the task connects with - required, never the instance's own by default.")
        time_window: TimeWindow | None = Field(default=None, description='When it runs, and how often.')
        manual_only: StrictBool | None = Field(default=None, description='Run only when asked for, never on a schedule.')
        notify: TaskNotifyRequest | None = Field(default=None, description='Who hears that it ran, warned or failed.')
        logging_on_run: StrictBool | None = Field(default=None, description='The flat form: send a message when each run starts, to logging_chat. A boolean - the parser reads it as one; the whole block goes under notify.')
        alert_on_error: StrictBool | None = Field(default=None, description='The flat form: send a message when a run fails, to error_chat. A boolean - the parser reads it as one; the whole block goes under notify.')
        logging_chat: StrictStr | None = Field(default=None, description='The chat that hears of runs, by its routing level such as logging.')
        logging_chat_id: StrictStr | None = Field(default=None, description='That chat by its Telegram id, instead of logging_chat.')
        error_chat: StrictStr | None = Field(default=None, description='The chat that hears of failures, by its routing level such as error.')
        error_chat_id: StrictStr | None = Field(default=None, description='That chat by its Telegram id, instead of error_chat.')
        output: Output | None = Field(default=None, description='What is done with its result set: nothing, rows in a chat, or a file.')
        output_chat: StrictStr | None = Field(default=None, description='The chat the result goes to, by its routing level such as sql.')
        output_chat_id: StrictStr | None = Field(default=None, description='That chat by its Telegram id, instead of output_chat.')
        output_max_rows: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='At most this many rows are pasted into the chat.')
        active: StrictBool | None = Field(default=None, description='Switched on.')
        note: StrictStr | None = Field(default=None, description='Why it exists.')
        replace: StrictBool | None = Field(default=None, description='Overwrite this target when there is one.')
    return McpManageSqlTaskAddTargetRequest


def _McpManageMetricSwitchRequest() -> type[Declared]:
    class McpManageMetricSwitchRequest(Declared):
        "What manage-metric switch takes over MCP: the fields of metric-toggle's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_metric_switch'
        operation: Literal['switch'] = Field(description='Which operation: switch.')
        server_id: StrictStr | None = Field(description='The server, as list-targets names it.')
        scope: StrictStr | None = Field(description='What to switch: all, one collector type, or one metric by its code.')
        state: StrictStr | None = Field(description='on or off.')
        reason: StrictStr | None = Field(default=None, description='With state off, at any scope: why it is off - metric_overrides.<CODE>.disabled_reason for one metric, metrics.off_notes.<all | collector:type>.reason otherwise; the date it went off is written beside it (disabled_at, off_notes.<scope>.at) with or without a reason.')
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
    return McpManageMetricSwitchRequest


def _McpManageMetricSetSeverityRequest() -> type[Declared]:
    class McpManageMetricSetSeverityRequest(Declared):
        "What manage-metric set-severity takes over MCP: the fields of metric-severity's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_metric_set_severity'
        operation: Literal['set-severity'] = Field(description='Which operation: set-severity.')
        server_id: StrictStr | None = Field(default=None, description='The instance. Required in the one-remap form; absent beside items.')
        metric_code: StrictStr | None = Field(default=None, description='The metric. Required in the one-remap form; absent beside items. "*" is every metric of the server - metrics.severity_map, under each metric\'s own map, which still wins; it takes no metric_item.')
        metric_item: StrictStr | None = Field(default=None, description='One item of the metric, such as one database. Left out, every item.')
        severity_map: dict[str, Annotated[StrictStr, NOT_BLANK]] | None = Field(default=None, description='What to report instead: {status: status}, such as {CRITICAL: WARNING}. Null or {} takes the remap off. Any key: the keys are the statuses remapped.')
        note: StrictStr | None = Field(default=None, description='Why the status is remapped.')
        items: list[SeverityRemapRequest] | None = Field(default=None, description='Several remaps written together, all or none. Give nothing else with it but data_dir.')
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
    return McpManageMetricSetSeverityRequest


def _McpManageMetricSetEnvRequest() -> type[Declared]:
    class McpManageMetricSetEnvRequest(Declared):
        "What manage-metric set-env takes over MCP: the fields of metric-env's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_metric_set_env'
        operation: Literal['set-env'] = Field(description='Which operation: set-env.')
        server_id: Annotated[StrictStr, NOT_BLANK] = Field(description='The instance, as written in db_instances.json.')
        env: dict[str, Annotated[StrictStr, NOT_BLANK] | None] = Field(description="{NAME: value}: the variables the server's metric scripts read. Null removes one. A name that says it is a secret is refused. Any key: the names are the metric scripts' own.")
        metric_code: StrictStr | None = Field(default=None, description="The variables go to that metric's own block (metric_overrides.<CODE>.collector_env), which wins over the target's.")
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
    return McpManageMetricSetEnvRequest


def _McpManageAppCommandSetRequest() -> type[Declared]:
    class McpManageAppCommandSetRequest(Declared):
        "What manage-app-command set takes over MCP: the fields of app-command-set's request it reads."

        object_name = 'input_mcp_manage_app_command_set'
        operation: Literal['set'] = Field(description='Which operation: set.')
        app_code: StrictStr | None = Field(description='The app command to change, by its code.')
        active: StrictBool | None = Field(default=None, description='Switched on.')
        node_role: StrictStr | None = Field(default=None, description='Which nodes run it, by their role.')
        run_mode: StrictStr | None = Field(default=None, description='sync (one at a time: not started while an earlier run is open) or async.')
        max_parallel: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='run_mode async: at most this many run at once.')
        time_window: TimeWindow | None = Field(default=None, description='Its schedule: only the fields stated change.')
        sort_order: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Its place in the list.')
        display_name: StrictStr | None = Field(default=None, description='What a person reads as its name.')
        note: StrictStr | None = Field(default=None, description='Why.')
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
    return McpManageAppCommandSetRequest


def _McpManageConfigRemoveEntryRequest() -> type[Declared]:
    class McpManageConfigRemoveEntryRequest(Declared):
        "What manage-config remove-entry takes over MCP: the fields of entry-remove's request it reads."

        object_name = 'input_mcp_manage_config_remove_entry'
        operation: Literal['remove-entry'] = Field(description='Which operation: remove-entry.')
        data_dir: StrictStr | None = Field(default=None, description='The data/ folder the record is removed from.')
        file: StrictStr | None = Field(description='The data/*.json file name.')
        match: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool | None] | None = Field(description="The record's fields, {field: value}. Exactly one record must match, and its own key (backup_id, sql_id, id, name ...) must be among them. Any key: the keys are the fields of whichever file's record.")
        apply: StrictBool | None = Field(default=None, description='true removes the record; absent or false answers the plan and writes nothing.')
    return McpManageConfigRemoveEntryRequest


def _McpManageConfigUpgradeRequest() -> type[Declared]:
    class McpManageConfigUpgradeRequest(Declared):
        "What manage-config upgrade takes over MCP: the fields of upgrade-config's request it reads."

        object_name = 'input_mcp_manage_config_upgrade'
        operation: Literal['upgrade'] = Field(description='Which operation: upgrade.')
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        steps: list[StrictStr] | None = Field(default=None, description='Only these steps, by name. An unknown one is refused with the list of them. A step named here also takes the shipped value where the node states the one an earlier version shipped; a run that names none keeps it, and answers both under `offers`.')
    return McpManageConfigUpgradeRequest


def _McpManageConfigStandardizeNamesRequest() -> type[Declared]:
    class McpManageConfigStandardizeNamesRequest(Declared):
        "What manage-config standardize-names takes over MCP: the fields of standardize-field-names's request it reads."

        object_name = 'input_mcp_manage_config_standardize_names'
        operation: Literal['standardize-names'] = Field(description='Which operation: standardize-names.')
        data_dir: StrictStr | None = Field(default=None, description='Another data/ folder to read.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        file: StrictStr | None = Field(default=None, description='Only this file of data/.')
    return McpManageConfigStandardizeNamesRequest


def _McpManageConfigLiftExampleRequest() -> type[Declared]:
    class McpManageConfigLiftExampleRequest(Declared):
        "What manage-config lift-example takes over MCP: the fields of lift-example's request it reads."

        object_name = 'input_mcp_manage_config_lift_example'
        operation: Literal['lift-example'] = Field(description='Which operation: manage-config lift-example.')
        source: StrictStr | None = Field(description='The config file to copy.')
        destination: StrictStr | None = Field(default=None, description='The example file to write.')
        blank_keys: list[StrictStr] | None = Field(default=None, description='The keys whose values are emptied in the example.')
        write: StrictBool | None = Field(default=None, description='Write it (default) or only report.')
    return McpManageConfigLiftExampleRequest


def _McpManageConfigEncryptSecretsRequest() -> type[Declared]:
    class McpManageConfigEncryptSecretsRequest(Declared):
        "What manage-config encrypt-secrets takes over MCP: the fields of encrypt-secret's request it reads."

        object_name = 'input_mcp_manage_config_encrypt_secrets'
        operation: Literal['encrypt-secrets'] = Field(description='Which operation: encrypt-secrets.')
        source: StrictStr | None = Field(default=None, description='The plaintext file; default secrets/secret_text.json.')
        dest: StrictStr | None = Field(default=None, description='The encrypted store; default data/encrypted_secret_text.json.')
        force: StrictBool | None = Field(default=None, description='true replaces the store even when it holds secrets the plaintext file does not, or does not open with this passphrase.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (the envelope, default) or txt (the lines a person reads).')
    return McpManageConfigEncryptSecretsRequest


def _McpManageHostRestartHostRequest() -> type[Declared]:
    class McpManageHostRestartHostRequest(Declared):
        "What manage-host restart-host takes over MCP: the fields of host-restart's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_host_restart_host'
        operation: Literal['restart-host'] = Field(description='Which operation: restart-host.')
        wait: McpWaitRestartRequest | None = Field(default=None, description="The limits of each step, for this run only: laid over the node's maintenance policy.")
        overrides: list[Literal['ignore-window']] | None = Field(default=None, description='Blocking gates accepted on purpose. ignore-window: run outside the maintenance window.')
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        platform: StrictStr | None = Field(default=None, description='What the host runs, windows or linux, when the inventory does not say.')
        services: list[StrictStr] | None = Field(default=None, description='The services, by their names on the host.')
        window: MaintenanceWindowRequest | None = Field(default=None, description='The maintenance window it must fall in. Left out, any time.')
        ignore_window: StrictBool | None = Field(default=None, description='Run even outside window. The evidence says so.')
        evidence: StrictStr | StrictBool | None = Field(default=None, description='Keep the evidence of the run in a file: true in the usual folder, or the folder to write it in.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpManageHostRestartHostRequest


def _McpManageHostInstallUpdatesRequest() -> type[Declared]:
    class McpManageHostInstallUpdatesRequest(Declared):
        "What manage-host install-updates takes over MCP: the fields of host-updates's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_host_install_updates'
        operation: Literal['install-updates'] = Field(description='Which operation: install-updates.')
        wait: McpWaitUpdatesRequest | None = Field(default=None, description="The limits of each step, for this run only: laid over the node's maintenance policy.")
        overrides: list[Literal['ignore-window']] | None = Field(default=None, description='Blocking gates accepted on purpose. ignore-window: run outside the maintenance window.')
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        platform: StrictStr | None = Field(default=None, description='What the host runs, windows or linux, when the inventory does not say.')
        services: list[StrictStr] | None = Field(default=None, description='The services, by their names on the host.')
        window: MaintenanceWindowRequest | None = Field(default=None, description='The maintenance window it must fall in. Left out, any time.')
        ignore_window: StrictBool | None = Field(default=None, description='Run even outside window. The evidence says so.')
        evidence: StrictStr | StrictBool | None = Field(default=None, description='Keep the evidence of the run in a file: true in the usual folder, or the folder to write it in.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        restart: StrictBool | None = Field(default=None, description='When the installed updates need a reboot, run manage-host restart-host.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpManageHostInstallUpdatesRequest


def _McpManageHostStopServiceRequest() -> type[Declared]:
    class McpManageHostStopServiceRequest(Declared):
        "What manage-host stop-service takes over MCP: the fields of host-service's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_host_stop_service'
        operation: Literal['stop-service'] = Field(description='Which operation: stop-service.')
        wait: McpWaitServiceRequest | None = Field(default=None, description="The limits of each step, for this run only: laid over the node's maintenance policy.")
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        platform: StrictStr | None = Field(default=None, description='What the host runs, windows or linux, when the inventory does not say.')
        services: list[StrictStr] | None = Field(default=None, description='The services, by their names on the host.')
        evidence: StrictStr | StrictBool | None = Field(default=None, description='Keep the evidence of the run in a file: true in the usual folder, or the folder to write it in.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpManageHostStopServiceRequest


def _McpManageHostRestartServiceRequest() -> type[Declared]:
    class McpManageHostRestartServiceRequest(Declared):
        "What manage-host restart-service takes over MCP: the fields of host-service's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_host_restart_service'
        operation: Literal['restart-service'] = Field(description='Which operation: restart-service.')
        wait: McpWaitServiceRequest | None = Field(default=None, description="The limits of each step, for this run only: laid over the node's maintenance policy.")
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        platform: StrictStr | None = Field(default=None, description='What the host runs, windows or linux, when the inventory does not say.')
        services: list[StrictStr] | None = Field(default=None, description='The services, by their names on the host.')
        evidence: StrictStr | StrictBool | None = Field(default=None, description='Keep the evidence of the run in a file: true in the usual folder, or the folder to write it in.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpManageHostRestartServiceRequest


def _McpManageHostStartServiceRequest() -> type[Declared]:
    class McpManageHostStartServiceRequest(Declared):
        "What manage-host start-service takes over MCP: the fields of host-service's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_host_start_service'
        operation: Literal['start-service'] = Field(description='Which operation: start-service.')
        wait: McpWaitServiceRequest | None = Field(default=None, description="The limits of each step, for this run only: laid over the node's maintenance policy.")
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        platform: StrictStr | None = Field(default=None, description='What the host runs, windows or linux, when the inventory does not say.')
        services: list[StrictStr] | None = Field(default=None, description='The services, by their names on the host.')
        evidence: StrictStr | StrictBool | None = Field(default=None, description='Keep the evidence of the run in a file: true in the usual folder, or the folder to write it in.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpManageHostStartServiceRequest


def _McpManageJobDisableRequest() -> type[Declared]:
    class McpManageJobDisableRequest(Declared):
        "What manage-job disable takes over MCP: the fields of disable-job's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_job_disable'
        operation: Literal['disable'] = Field(description='Which operation: disable.')
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='One database.')
        job_name: StrictStr | None = Field(default=None, description='The Agent job.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpManageJobDisableRequest


def _McpManageJobStartRequest() -> type[Declared]:
    class McpManageJobStartRequest(Declared):
        "What manage-job start takes over MCP: the fields of start-job's request it reads, and the server it runs on."

        object_name = 'input_mcp_manage_job_start'
        operation: Literal['start'] = Field(description='Which operation: start.')
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='One database.')
        job_name: StrictStr | None = Field(default=None, description='The Agent job.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpManageJobStartRequest


def _McpManageLabDatabaseMoveRequest() -> type[Declared]:
    class McpManageLabDatabaseMoveRequest(Declared):
        "What manage-lab-database move takes over MCP: the fields of move-db-docker's request it reads."

        object_name = 'input_mcp_manage_lab_database_move'
        operation: Literal['move'] = Field(description='Which operation: move.')
        source: McpDockerHostRequest | None = Field(description='Where it runs now.')
        destination: McpDockerHostRequest | None = Field(description='Where it goes.')
        name: StrictStr | None = Field(description='The instance: its folder name and compose project.')
        engine: StrictStr | None = Field(description='Its engine, for the health probe. The caller reads it from the registry.')
        containers_dir: StrictStr | None = Field(description="Instance folders on the source: the lab is found under this folder and its name. Stated by the caller - the node's own is sre.docker_db.containers_dir; a request without it is refused by name.")
        dest_containers_dir: StrictStr | None = Field(default=None, description="Instance folders on the destination. Omitted = the source's.")
        stage_dir: StrictStr | None = Field(default=None, description='Where the bundle is written on both hosts.')
        include_volumes: StrictBool | None = Field(default=None, description="Ship the volumes' contents (default true). false = an EMPTY database there.")
        commit_container: StrictBool | None = Field(default=None, description="Ship the container's own filesystem too - for an engine writing outside its volumes.")
        stop_source: StrictBool | None = Field(default=None, description='Stop the source once the destination is healthy (kept, not removed).')
        keep_stage: StrictBool | None = Field(default=None, description='Leave the bundle on both hosts.')
        force: StrictBool | None = Field(default=None, description='Replace an instance of the same name on the destination - destroys it.')
        health_timeout: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="How long to wait for health. Omitted = the engine's own ceiling.")
        dry_run: StrictBool | None = Field(default=None, description='Read the source and say what would move; change nothing.')
    return McpManageLabDatabaseMoveRequest


def _McpManageLabDatabaseCreateRequest() -> type[Declared]:
    class McpManageLabDatabaseCreateRequest(Declared):
        "What manage-lab-database create takes over MCP: the fields of create-db-docker's request it reads."

        object_name = 'input_mcp_manage_lab_database_create'
        operation: Literal['create'] = Field(description='Which operation: create.')
        remote: McpDockerHostRequest | None = Field(default=None, description='Build on this Ubuntu host over SSH. Left out, on this machine.')
        name: StrictStr | None = Field(description="The instance's name: folder, compose project and container.")
        engine: StrictStr | None = Field(description='postgres | mysql | mssql | oracle | oracle-xe.')
        version: StrictStr | None = Field(description='The image tag, checked against the registry first.')
        mode: StrictStr | None = Field(default=None, description='single (default) | ha-lab.')
        replicas: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="ha-lab only: standbys. Omitted = the engine's default.")
        host_port: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="The host port of the primary. Omitted = the engine's own.")
        password_ref: StrictStr | None = Field(default=None, description='The secret REF the connection record names.')
        backup_mount: StrictStr | None = Field(default=None, description="Host folder bind-mounted at the same path; empty = none. Omitted means nothing stated: no mount for an engine that needs none, and refused by name for one that mounts its backup folder (SQL Server) - the node's own is sre.docker_db.backup_mount.")
        network_subnet: StrictStr | None = Field(default=None, description="The compose network's /24. Omitted = derived from the name.")
        data_host_dir: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description='PostgreSQL single only (0.37.0): keep the data in this host folder, bound at /var/lib/postgresql, instead of a Docker named volume - e.g. on a share. Absent: the named volume.')
        run_as: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description="The uid:gid the container runs as (0.37.0) - for a host folder whose files only one uid can own, such as an NFS share that maps every user to one uid. Absent: the image's own user.")
        timezone: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description="A single instance (0.40.0): the container's TZ - the clock its database reads its own time in. Absent: the image's own, UTC.")
        containers_dir: StrictStr | None = Field(description="Where the instance folder is written on its host. Stated by the caller - the node's own is sre.docker_db.containers_dir - because the command reads no configuration and assumes no folder; a request without it is refused by name.")
        worker_host: StrictStr | None = Field(default=None, description='The address recorded for an instance built on this machine.')
        install_docker: StrictBool | None = Field(default=None, description='With remote: install Docker and prepare the folders first. Never on a dry run.')
        health_timeout: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="How long to wait for health. Omitted = the engine's own ceiling.")
        force: StrictBool | None = Field(default=None, description='Rebuild an existing instance - destroys its containers and volumes.')
        dry_run: StrictBool | None = Field(default=None, description='Render the plan; connect to nothing, change nothing.')
    return McpManageLabDatabaseCreateRequest


def _McpKillSessionRequest() -> type[Declared]:
    class McpKillSessionRequest(Declared):
        "What kill-session takes over MCP: the fields of kill-spid's request it reads, and the server it runs on."

        object_name = 'input_mcp_kill_session'
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        session_id: Annotated[StrictInt, Field(ge=1)] | None = Field(default=None, description="The session - SQL Server's spid (51 and up), PostgreSQL's pid, Oracle's SID, MySQL's connection id.")
        report_rollback: StrictBool | None = Field(default=None, description="Report the rollback's progress.")
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpKillSessionRequest


def _McpShrinkLogRequest() -> type[Declared]:
    class McpShrinkLogRequest(Declared):
        "What shrink-log takes over MCP: the fields of shrink-log's request it reads, and the server it runs on."

        object_name = 'input_mcp_shrink_log'
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        database_name: StrictStr | None = Field(default=None, description='One database.')
        size_mb: Annotated[StrictFloat, Field(ge=0)] | None = Field(default=None, description='The size to shrink to.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpShrinkLogRequest


def _McpApplyPatchRequest() -> type[Declared]:
    class McpApplyPatchRequest(Declared):
        "What apply-patch takes over MCP: the fields of sqlserver-apply-cu's request it reads, and the server it runs on."

        object_name = 'input_mcp_apply_patch'
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        instance_name: StrictStr | None = Field(default=None, description='The instance on the host.')
        kb: StrictStr | None = Field(default=None, description="The update's KB.")
        installer: StrictStr | None = Field(default=None, description="The installer's file, by its path on the host.")
        installer_sha256: StrictStr | None = Field(default=None, description='The SHA-256 the installer must have.')
        skip_hash: StrictBool | None = Field(default=None, description="Do not check the installer's SHA-256.")
        expected_build: StrictStr | None = Field(default=None, description='The build it should end on.')
        registry_key: StrictStr | None = Field(default=None, description="Where the instance's build is read.")
        setup_account: StrictStr | None = Field(default=None, description='The Windows account setup runs as: it must be a sysadmin of the instance.')
        window: MaintenanceWindowRequest | None = Field(default=None, description='The maintenance window it must fall in. Left out, any time.')
        ignore_window: StrictBool | None = Field(default=None, description='Run even outside window. The evidence says so.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
        confirm_target: StrictStr | None = Field(default=None, description="The target's own id, typed as the second answer where an operation takes a machine down.")
    return McpApplyPatchRequest


def _McpCopySchemaRequest() -> type[Declared]:
    class McpCopySchemaRequest(Declared):
        "What copy-schema takes over MCP: the fields of copy-schema's request it reads, and the server it runs on."

        object_name = 'input_mcp_copy_schema'
        source: McpSchemaSideRequest = Field(description='Where the schema is read from.')
        destination: McpSchemaSideRequest = Field(description='Where it is written.')
        mode: StrictStr | None = Field(default=None, description='plan | apply.')
        tables: list[StrictStr] | None = Field(default=None, description='The same as include_tables, by its short name.')
        include_tables: list[StrictStr] | None = Field(default=None, description='Only these tables. Names or globs, such as SALES_*.')
        exclude_tables: list[StrictStr] | None = Field(default=None, description='Not these tables. Names or globs, such as SALES_*.')
        modules: list[StrictStr] | None = Field(default=None, description='The same as include_modules, by its short name.')
        include_modules: list[StrictStr] | None = Field(default=None, description='Only these views, procedures, functions and triggers. Names or globs, such as SALES_*.')
        exclude_modules: list[StrictStr] | None = Field(default=None, description='Not these modules. Names or globs, such as SALES_*.')
        with_data: list[StrictStr] | None = Field(default=None, description='The tables whose rows are copied too. Left out, none. Names or globs, such as SALES_*.')
        batch_size: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='Rows per batch.')
        create_schema: StrictBool | None = Field(default=None, description='Create the schema at the destination when it is not there; true when left out.')
        skip_nonempty_tables: StrictBool | None = Field(default=None, description='Leave a table with rows alone.')
        map_filegroups: dict[str, Annotated[StrictStr, NOT_BLANK]] | None = Field(default=None, description='A filegroup the destination does not have, and the one used instead, such as {"FG_ARCHIVE": "PRIMARY"}. Any key: the keys are the source\'s own filegroups.')
        partition_boundaries: Literal['all', 'none'] | list[StrictStr | StrictInt | StrictFloat | StrictBool] | None = Field(default=None, description="A partition function's boundary values: all of the source's, none, or this list.")
        module_passes: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How many passes over the views, procedures and functions: one that needs another is tried again in the next.')
        phases: list[Literal['partitions', 'change_tracking_database', 'tables', 'change_tracking_tables', 'indexes', 'checks', 'data', 'modules', 'foreign_keys']] | None = Field(default=None, description='Only these phases, always run in this order. Left out, all.')
        plan: StrictBool | None = Field(default=None, description='true (as when left out) answers what would be done; false does it. mode, when given, decides instead.')
        verify: StrictBool | None = Field(default=None, description='Compare the two sides after the copy; true when left out.')
        keep_definer_rights: StrictBool | None = Field(default=None, description="true keeps a routine or a view that runs with its owner's rights or a user's - EXECUTE AS on SQL Server, a definer on PostgreSQL and MySQL - and a MySQL trigger.")
        run_source_code: StrictBool | None = Field(default=None, description="true lets the copy run what the source's owner wrote, with the rights of its own login: a function that an index, a check, a generated column, a partition key or a row policy calls, and a trigger that stands on the destination.")
        report_unsupported: StrictBool | None = Field(default=None, description='List what cannot be copied.')
        assert_dest_instance: StrictStr | None = Field(default=None, description='The instance it must be.')
        lock_name: StrictStr | None = Field(default=None, description='The application lock that keeps two copies apart. Left out, it is named after the destination.')
        lock_timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait for that lock.')
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='How long to wait.')
    return McpCopySchemaRequest


def _McpCopyInstanceMetadataReplayRequest() -> type[Declared]:
    class McpCopyInstanceMetadataReplayRequest(Declared):
        "What copy-instance-metadata replay takes over MCP: the fields of sqlserver-replay-instance's request it reads, and the server it runs on."

        object_name = 'input_mcp_copy_instance_metadata_replay'
        operation: Literal['replay'] = Field(description='Which operation: replay.')
        confirm: Literal['yes'] | None = Field(default=None, description='The answer "yes", sent once the person has agreed to this operation on this target (with `reason`); without it nothing runs.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        bundle_dir: StrictStr | None = Field(default=None, description='The folder of the exported bundle on this machine.')
        include: list[StrictStr] | None = Field(default=None, description='Only these artifacts, by name. An unknown one is refused with the list of them. Left out, every one.')
        phase: StrictStr | None = Field(default=None, description='pre-database | post-database | all.')
        on_missing_secret: StrictStr | None = Field(default=None, description='fail | skip.')
        on_unsupported: StrictStr | None = Field(default=None, description='fail | skip.')
        dry_run: StrictBool | None = Field(default=None, description='Plan only: change nothing.')
        assume_yes: StrictBool | None = Field(default=None, description='Unattended: take the typed yes as given.')
        authorized_by: AuthorizedByRequest | None = Field(default=None, description='Where the approval came from, for the evidence.')
        reason: StrictStr | None = Field(default=None, description='Why, for the evidence.')
    return McpCopyInstanceMetadataReplayRequest


def _McpCopyInstanceMetadataExportRequest() -> type[Declared]:
    class McpCopyInstanceMetadataExportRequest(Declared):
        "What copy-instance-metadata export takes over MCP: the fields of sqlserver-export-instance's request it reads, and the server it runs on."

        object_name = 'input_mcp_copy_instance_metadata_export'
        operation: Literal['export'] = Field(description='Which operation: export.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        output_dir: StrictStr | None = Field(default=None, description='Where the bundle goes.')
        include: list[StrictStr] | None = Field(default=None, description='Only these artifacts, by name. An unknown one is refused with the list of them. Left out, every one.')
        secret_prefix: StrictStr | None = Field(default=None, description='The ref prefix for secrets.')
    return McpCopyInstanceMetadataExportRequest


def _McpCopyFilesDirectRequest() -> type[Declared]:
    class McpCopyFilesDirectRequest(Declared):
        "What copy-files direct takes over MCP: the fields of copy-files's request it reads."

        object_name = 'input_mcp_copy_files_direct'
        operation: Literal['direct'] = Field(description='Which operation: direct.')
        source: McpCopySourceRequest | None = Field(default=None, description='The SSH host the files are on. Or give source_share.')
        target: McpSshHostRequest = Field(description="The SSH host the files go to. Nothing there is ever removed but this copy's own partial file.")
        source_share: McpShareLoginRequest | None = Field(default=None, description='Instead of source: a Windows share the files are on.')
        files: list[CopyFileRequest] = Field(description='The files, at least one. Each is put in place only when it arrives with its size_bytes and sha256.')
        overwrite: StrictBool = Field(description='false: a target name that already holds a file is left exactly as it is (the source is not read, the line fails saying so), and a copy lands only by a rename that refuses an existing name. true: the target name is replaced in one step. Required on every request (0.37.0).')
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] = Field(description="Seconds the whole copy may take - required (six hours was the code's): the offload's copy_timeout_seconds, a restore's staging_copy_timeout_seconds.")
        stall_seconds: Annotated[StrictInt, Field(ge=10)] = Field(description="Seconds one read or write may stop moving before its file fails - required (300 was the code's): the offload's offload_stall_seconds, a restore's staging_stall_seconds.")
        transfer: Literal['cat', 'sftp'] = Field(description='How the bytes travel over SSH: cat (a plain cat channel with a large window, the source read ahead in a thread) or sftp (paramiko SFTP, read ahead and pipelined). Required - never assumed (0.37.0).')
        encrypt: CopyEncryptionRequest | None = Field(default=None, description='Encrypt each file on the way: it lands as <target>.age and its plain bytes never reach the target.')
    return McpCopyFilesDirectRequest


def _McpCopyFilesRelayRequest() -> type[Declared]:
    class McpCopyFilesRelayRequest(Declared):
        "What copy-files relay takes over MCP: the fields of relay-file's request it reads."

        object_name = 'input_mcp_copy_files_relay'
        operation: Literal['relay'] = Field(description='Which operation: relay.')
        source: McpRelaySideRequest = Field(description='Where the file is.')
        destination: McpRelaySideRequest = Field(description='Where it goes.')
        overwrite: StrictBool | None = Field(default=None, description='Replace an existing file.')
        make_dirs: StrictBool | None = Field(default=None, description='Create missing folders.')
    return McpCopyFilesRelayRequest


def _McpCopyOneFileRequest() -> type[Declared]:
    class McpCopyOneFileRequest(Declared):
        "What fetch-file file and send-file file take over MCP: one file, copied from or to a server's host."

        object_name = 'input_mcp_copy_one_file'
        operation: Literal['file'] = Field(description='Which operation: file.')
        server_id: StrictStr | None = Field(default=None, description="The server, as list-targets names it; its login is completed from this node's inventory and encrypted secret store.")
        remote_path: StrictStr | None = Field(default=None, description='The file on the host.')
        local_path: StrictStr | None = Field(default=None, description='The file here. Over MCP, below the admin level: a relative path under runtime/output/ of the node.')
        overwrite: StrictBool | None = Field(default=None, description='Replace an existing file.')
        make_dirs: StrictBool | None = Field(default=None, description='Create missing folders.')
    return McpCopyOneFileRequest


def _McpCopyArchiveRequest() -> type[Declared]:
    class McpCopyArchiveRequest(Declared):
        'What fetch-file archive and send-file archive take over MCP: files packed into one archive on the way.'

        object_name = 'input_mcp_copy_archive'
        operation: Literal['archive'] = Field(description='Which operation: archive.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        remote_path: StrictStr | None = Field(default=None, description='The file there.')
        local_path: StrictStr | None = Field(default=None, description='The file here.')
    return McpCopyArchiveRequest


def _McpDeleteFilesStrayFileRequest() -> type[Declared]:
    class McpDeleteFilesStrayFileRequest(Declared):
        "What delete-files stray-file takes over MCP: the fields of delete-file's request it reads."

        object_name = 'input_mcp_delete_files_stray_file'
        operation: Literal['stray-file'] = Field(description='Which operation: stray-file.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        path: StrictStr | None = Field(default=None, description='The ONE file, by its absolute path - never a pattern, never a folder.')
        must_be_under: StrictStr | None = Field(description='The folder the file must be strictly inside; the fence itself is never deleted.')
        force: StrictBool | None = Field(default=None, description='Must be true - this file has no stored facts to be held to. Without it the command refuses and names delete-files verified.')
        dry_run: StrictBool = Field(description='Measure the file and answer what would be deleted; delete nothing.')
        timeout_seconds: Annotated[StrictInt, Field(ge=10)] = Field(description="Seconds one delete may take on the host, its hashing included - required (the hash's 3600 was the code's): the caller's entry's hash_timeout_seconds.")
    return McpDeleteFilesStrayFileRequest


def _McpDeleteFilesVerifiedRequest() -> type[Declared]:
    class McpDeleteFilesVerifiedRequest(Declared):
        "What delete-files verified takes over MCP: the fields of delete-verified-files's request it reads."

        object_name = 'input_mcp_delete_files_verified'
        operation: Literal['verified'] = Field(description='Which operation: verified.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        files: list[VerifiedFileRequest] = Field(description='The files, at most 20000. One bad or repeated item refuses the whole list before the host is reached.')
        dry_run: StrictBool = Field(description='Check every fact, delete nothing.')
        timeout_seconds: Annotated[StrictInt, Field(ge=10)] = Field(description="Seconds one delete may take on the host, its hashing included - required (the hash's 3600 was the code's): the caller's entry's hash_timeout_seconds.")
    return McpDeleteFilesVerifiedRequest


def _McpDeleteFilesEmptyFoldersRequest() -> type[Declared]:
    class McpDeleteFilesEmptyFoldersRequest(Declared):
        "What delete-files empty-folders takes over MCP: the fields of delete-empty-folders's request it reads."

        object_name = 'input_mcp_delete_files_empty_folders'
        operation: Literal['empty-folders'] = Field(description='Which operation: empty-folders.')
        host: McpHostBlockRequest | None = Field(default=None, description='Where it runs: the host, how it is reached and its login. Left out, this machine.')
        folders: list[EmptyFolderRequest] = Field(description='The folders, at most 20000, deepest first: a parent before its child is refused as not empty and stops the list.')
        dry_run: StrictBool = Field(description='Check every fact, delete nothing.')
        timeout_seconds: Annotated[StrictInt, Field(ge=10)] = Field(description="Seconds one delete may take on the host, its hashing included - required (the hash's 3600 was the code's): the caller's entry's hash_timeout_seconds.")
    return McpDeleteFilesEmptyFoldersRequest


def _McpDeleteFilesShareFileRequest() -> type[Declared]:
    class McpDeleteFilesShareFileRequest(Declared):
        "What delete-files share-file takes over MCP: the fields of smb-delete's request it reads."

        object_name = 'input_mcp_delete_files_share_file'
        operation: Literal['share-file'] = Field(description='Which operation: share-file.')
        host: StrictStr | None = Field(default=None, description='The machine sharing it: //host/share.')
        share: StrictStr | None = Field(default=None, description="The share's name on that host.")
        username: StrictStr | None = Field(default=None, description='The login. A domain before it (DOMAIN, then a backslash, then the user) is split off, as Windows writes it.')
        domain: StrictStr | None = Field(default=None, description="The login's domain, when not part of username.")
        backend: StrictStr | None = Field(default=None, description="smbclient | unc. Default: unc on Windows (the share's own path, after cmdkey), smbclient elsewhere.")
        min_protocol: StrictStr | None = Field(default=None, description="The oldest SMB dialect smbclient may speak to this share: NT1, SMB2, SMB2_02, SMB2_10, SMB3, SMB3_00, SMB3_02 or SMB3_11. NT1 for a Windows Server 2003 host, which speaks SMB1 only (Samba 4.x starts at SMB2 and times out). Absent keeps smbclient's own minimum; the unc backend ignores it.")
        io_timeout_seconds: Annotated[StrictInt, Field(ge=5, le=3600)] | None = Field(default=None, description="How long smbclient waits for each SMB request (its -t). Absent keeps smbclient's own 20 s; a slow link fails a large file with NT_STATUS_IO_TIMEOUT when one read outwaits it. The offload states it from the entry's offload_smb_timeout_seconds; the unc backend ignores it.")
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description='The whole call. Default 600 for a listing or a delete, 3600 for one file.')
        paths: list[StrictStr] | None = Field(default=None, description='The ONE file to delete, under the share - a list of exactly one path, never a pattern or a folder; two or more are refused.')
        force: StrictBool | None = Field(default=None, description='Must be true - a share has no host to hash a file on, so this is the forced delete of one stray file.')
    return McpDeleteFilesShareFileRequest


def _McpCheckInstanceRestoreRequest() -> type[Declared]:
    class McpCheckInstanceRestoreRequest(Declared):
        "What check-instance restore takes over MCP: the restore entry whose plan is read, and the moment - nothing is restored. What is restored, from where, onto which host and under which names is the entry's in restore_config.json - it takes no server_id; an incident restore is an entry of its own: register it inactive and run it by its restore_id."

        object_name = 'input_mcp_check_instance_restore'
        check: Literal['restore'] = Field(description='Which operation: restore.')
        restore_id: Annotated[StrictStr, NOT_BLANK] = Field(description="The restore entry of the node's restore_config.json - what is restored, from where, onto which target, under which names; the node's admin lists them (`dbabrain backup-restore list-restores`). An incident restore is an entry of its own.")
        point_in_time: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description="Restore to this moment, 'YYYY-MM-DD HH:MM:SS +HH:MM'. Absent: the latest the chain reaches.")
    return McpCheckInstanceRestoreRequest


def _McpRunRestoreEntryRequest() -> type[Declared]:
    class McpRunRestoreEntryRequest(Declared):
        "What run-restore entry takes over MCP: the restore entry to run, the moment, and whether only its plan is read. What is restored, from where, onto which host and under which names is the entry's in restore_config.json - it takes no server_id; an incident restore is an entry of its own: register it inactive and run it by its restore_id."

        object_name = 'input_mcp_run_restore_entry'
        operation: Literal['entry'] = Field(description='Which operation: entry.')
        restore_id: Annotated[StrictStr, NOT_BLANK] = Field(description="The restore entry of the node's restore_config.json - what is restored, from where, onto which target, under which names; the node's admin lists them (`dbabrain backup-restore list-restores`). An incident restore is an entry of its own.")
        point_in_time: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description="Restore to this moment, 'YYYY-MM-DD HH:MM:SS +HH:MM'. Absent: the latest the chain reaches.")
        dry_run: StrictBool = Field(description='true: the plan only - nothing copied or restored; false: start the restore on the node, as the schedule starts it, and answer at once with how to follow it.')
        confirm_target: Annotated[StrictStr, NOT_BLANK] | None = Field(default=None, description='The server_id of the target, as the person who asks for this restore says it. Asked for the first time an entry with overwrite_existing: true restores onto its target, since it may replace databases there. Never filled in from the entry or from a refusal: ask the person.')
    return McpRunRestoreEntryRequest


def _McpReadStoreSchemaRequest() -> type[Declared]:
    class McpReadStoreSchemaRequest(Declared):
        "What read-store schema takes over MCP: the tables, or one table's columns."

        object_name = 'input_mcp_read_store_schema'
        view: Literal['schema'] = Field(description='Which operation: schema.')
        table: StrictStr | None = Field(default=None, description='One table: its columns. Absent or empty: the tables the caller may read.')
    return McpReadStoreSchemaRequest


def _McpReadStoreQueryRequest() -> type[Declared]:
    class McpReadStoreQueryRequest(Declared):
        "What read-store query takes over MCP: one read-only SELECT on the node's store."

        object_name = 'input_mcp_read_store_query'
        view: Literal['query'] = Field(description='Which operation: query.')
        sql: Annotated[StrictStr, NOT_BLANK] = Field(description='One read-only SELECT on the store; every stored moment is UTC text.')
        max_rows: Annotated[StrictInt, Field(ge=0)] | None = Field(default=None, description="The most rows answered - at most the node's store_query_max_rows, which is also the default (0 or absent).")
    return McpReadStoreQueryRequest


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
        authorization: dict[str, Any] = None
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
        left_inside_words: list[Any] | None = None
        names_by_kind: dict[str, Any] | None = None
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
        not_counted: list[Any] | None = None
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
        destination: CopySchemaDestinationAnswer | None = None
        applied: dict[str, Any] | None = None
        verification: dict[str, Any] | None = None
        message: StrictStr | None = None
        duration_ms: Annotated[StrictInt, Field(ge=0)] | None = None
    return CopySchemaAnswer


def _CopySchemaDestinationAnswer() -> type[Declared]:
    class CopySchemaDestinationAnswer(Declared):
        'The instance a schema was copied to, as it named itself.'

        object_name = 'output_copy_schema_destination'
        server_name: StrictStr | None = None
        database_name: StrictStr | None = None
        edition: StrictStr | None = None
        product_version: StrictStr | None = None
        version: StrictStr | None = None
        warning: StrictStr | None = None
    return CopySchemaDestinationAnswer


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
        services: list[StrictStr] | None = None
        wait: MaintenanceSettings | None = None
        window: MaintenanceWindowRequest | None = None
        ignore_window: StrictBool | None = None
        overrides: list[StrictStr] | None = None
        evidence: StrictStr | StrictBool | None = None
        sudo: StrictBool | None = None
        dry_run: StrictBool | None = None
        confirm: StrictBool | Literal['yes'] | None = None
        assume_yes: StrictBool | None = None
        authorized_by: AuthorizedByRequest | None = None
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
        authorized_by: AuthorizedByRequest | None = None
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
        window: MaintenanceWindowRequest | None = None
        ignore_window: StrictBool | None = None
        dry_run: StrictBool | None = None
        confirm: StrictBool | Literal['yes'] | None = None
        assume_yes: StrictBool | None = None
        authorized_by: AuthorizedByRequest | None = None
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
        include: list[StrictStr] | None = None
        phase: StrictStr | None = None
        overrides: list[StrictStr] | None = None
        secret_prefix: StrictStr | None = None
        on_missing_secret: StrictStr | None = None
        on_unsupported: StrictStr | None = None
        dry_run: StrictBool | None = None
        confirm: StrictBool | Literal['yes'] | None = None
        assume_yes: StrictBool | None = None
        authorized_by: AuthorizedByRequest | None = None
        reason: StrictStr | None = None
        connection: dict[str, Any] | None = None
        policy: dict[str, Any] | None = None
        secrets: dict[str, Any] | None = None
        rules: dict[str, Any] | None = None
        confirm_target: StrictStr | None = None
        database_mappings: list[Any] | None = None
        agent_jobs_enabled: StrictBool | None = None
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
        files: list[StrictStr] | None = None
        folder: StrictStr | None = None
        include: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        archive_path: StrictStr | None = None
        checksum_files: StrictBool | None = None
        source: RelaySideRequest | None = None
        destination: RelaySideRequest | None = None
    return FileTransferRequest


def _BackupPackRequest() -> type[Declared]:
    class BackupPackRequest(Declared):
        'A backup folder packed, or one file pulled or pushed, with checksums.'

        object_name = 'input_backup_pack'
        host: HostBlockRequest | None = None
        folder: StrictStr | None = None
        files: list[StrictStr] | None = None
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
        host: HostBlockRequest | None = None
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
        files: list[CopyFileRequest] | None = None
        overwrite: StrictBool
        source: FileLoginRequest | None = None
        source_share: ShareLoginRequest | None = None
        target: FileLoginRequest | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)]
        stall_seconds: Annotated[StrictInt, Field(ge=10)]
        transfer: Literal['cat', 'sftp']
        encrypt: CopyEncryptionRequest | None = None
    return CopyFilesRequest


def _BackupStopRequest() -> type[Declared]:
    class BackupStopRequest(Declared):
        'One running backup to stop on its host: its process tree first, then its sessions.'

        object_name = 'input_backup_stop'
        run_tag: StrictStr | None
        db_type: StrictStr | None
        host: HostBlockRequest | None = None
        env: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10, le=3600)]
    return BackupStopRequest


def _BackupFilesRequest() -> type[Declared]:
    class BackupFilesRequest(Declared):
        'Which backup files a directory holds, or which a retention rule would remove.'

        object_name = 'input_backup_files'
        db_type: StrictStr | None
        host: HostBlockRequest | None = None
        target: BackupInstanceRequest | None = None
        path: StrictStr | None
        database_name: StrictStr | None = None
        kinds: list[Literal['full', 'diff', 'log', 'controlfile']] | None = None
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
        host: HostBlockRequest | None = None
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
        host: HostBlockRequest | None = None
        folders: list[EmptyFolderRequest]
        dry_run: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10)]
    return FoldersDeleteEmptyRequest


def _ReadFileRequest() -> type[Declared]:
    class ReadFileRequest(Declared):
        'ONE small file read on its host, its bytes proven by size and sha256 (0.37.0).'

        object_name = 'input_read_file'
        host: HostBlockRequest | None = None
        path: Annotated[StrictStr, NOT_BLANK]
        max_bytes: Annotated[StrictInt, Field(ge=1)] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=10)] | None = None
    return ReadFileRequest


def _FileEncryptRequest() -> type[Declared]:
    class FileEncryptRequest(Declared):
        "ONE file encrypted with age where it lies on the repository, for a key's public half only (0.37.0)."

        object_name = 'input_file_encrypt'
        host: HostBlockRequest | None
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
        host: HostBlockRequest | None = None
        files: list[VerifiedFileRequest]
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
        max_unpacked_mb: Annotated[StrictInt, Field(ge=1)]
        max_rows: Annotated[StrictInt, Field(ge=0)] | None = None
        text_length: Annotated[StrictInt, Field(ge=0)] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        connection: dict[str, Any] | None = None
    return TableLoadRequest


def _DescribeObjectRequest() -> type[Declared]:
    class DescribeObjectRequest(Declared):
        'Which object, or which field of it, to describe.'

        object_name = 'input_describe_object'
        f_object: StrictStr | None = Field(default=None, alias='object', description='The object to describe, such as time_window. Left out, all are listed.')
        field: StrictStr | None = Field(default=None, description='One field of that object, instead of all.')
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
        'Which data/ folder to check against the reference.'

        object_name = 'input_config_check'
        data_dir: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
    return ConfigCheckRequest


def _CredentialsCheckRequest() -> type[Declared]:
    class CredentialsCheckRequest(Declared):
        "Which data/ folder's targets to check for logins that resolve, and of which servers."

        object_name = 'input_credentials_check'
        data_dir: StrictStr | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        server_ids: list[StrictStr] | None = None
    return CredentialsCheckRequest


def _ConfigMigrationRequest() -> type[Declared]:
    class ConfigMigrationRequest(Declared):
        "Which folder to move to this version's shapes, and whether to write."

        object_name = 'input_config_migration'
        data_dir: StrictStr | None = None
        dry_run: StrictBool | None = None
        file: StrictStr | None = None
        steps: list[StrictStr] | None = None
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
        source_jobs_enabled: StrictBool | None = None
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
        host: HostBlockRequest | None = None
        label: StrictStr | None = None
        level: StrictStr | None = None
        script: StrictStr | None = None
        script_path: StrictStr | None = None
        env: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool] | None = None
        server_metadata: dict[str, Any] | None = None
        timeout: Annotated[StrictInt, Field(ge=0)]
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
        own_backup_folder: StrictBool | None = None
        network_subnet: StrictStr | None = None
        data_host_dir: Annotated[StrictStr, NOT_BLANK] | None = None
        run_as: Annotated[StrictStr, NOT_BLANK] | None = None
        timezone: Annotated[StrictStr, NOT_BLANK] | None = None
        containers_dir: StrictStr | None
        worker_host: StrictStr | None = None
        remote: DockerHostRequest | None = None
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
        source: DockerHostRequest | None
        destination: DockerHostRequest | None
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
        host: SqlcmdHostRequest | None = None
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
        suffixes: list[StrictStr] | None = None
        remote_path: StrictStr | None = None
        local_path: StrictStr | None = None
        paths: list[StrictStr] | None = None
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
        run_as: Literal['login', 'root', 'administrator'] | None = None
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
        script_paths: list[StrictStr] | None = None
        final_script_paths: list[StrictStr] | None = None
        sql_text: StrictStr | None = None
        version_from: StrictStr | None = None
        version_to: StrictStr | None = None
        parameters: list[TaskParameterRequest] | None = None
        autocommit: StrictBool | None = None
        progress_per_file: StrictBool | None = None
        input_type: StrictStr | None = None
        f_input: TaskProgramRequest | None = Field(default=None, alias='input')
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
        credential_name: Annotated[StrictStr, NOT_BLANK]
        sql_access: dict[str, Any] | None = None
        time_window: TimeWindow | None = None
        manual_only: StrictBool | None = None
        notify: TaskNotifyRequest | None = None
        logging_on_run: StrictBool | None = None
        alert_on_error: StrictBool | None = None
        logging_chat: StrictStr | None = None
        logging_chat_id: StrictStr | None = None
        error_chat: StrictStr | None = None
        error_chat_id: StrictStr | None = None
        output: Output | None = None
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
        credential_name: Annotated[StrictStr, NOT_BLANK]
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
        severity_map: dict[str, Annotated[StrictStr, NOT_BLANK]] | None = None
        note: StrictStr | None = None
        items: list[SeverityRemapRequest] | None = None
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
        env: dict[str, Annotated[StrictStr, NOT_BLANK] | None]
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
        on_standby: StrictBool | None = None
        beside_another_node: StrictBool | None = None
        time_window: TimeWindow | None = None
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
        node: StrictStr | None = Field(default=None, description='How the key names this machine - shown on dbabrain.dev and in read-node key, never trusted.')
        server: Annotated[StrictStr, NOT_BLANK] = Field(description="dbabrain.dev's address, an https origin (https://host) - stated, never a default (2.3). The key it gives must name this very origin as its signed srv, or nothing is stored.")
        wait: StrictBool | None = Field(default=None, description="Wait for the approval with no terminal - when a person reads this command's output (worker-run). Without it and without a terminal the command is refused.")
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
        profile: TargetProfileRequest | None = None
        driver: StrictStr | None = None
        oracle_client_mode: StrictStr | None = None
        params: list[StrictStr | StrictInt | StrictFloat | StrictBool | list[StrictStr | StrictInt | StrictFloat | StrictBool | None] | None] | None = None
        define: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool] | None = None
        defines: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool] | None = None
        prelude: Annotated[StrictStr, NOT_BLANK] | None = None
        named_params: dict[str, StrictStr | StrictInt | StrictFloat | StrictBool | None] | None = None
        autocommit: StrictBool | None = None
        commit: StrictBool | None = None
        read_only: StrictBool | None = None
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
        profile: TargetProfileRequest | None = None
        command: StrictStr | None = None
        script: StrictStr | None = None
        stdin: StrictStr | None = None
        sudo: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        f_format: StrictStr | None = Field(default=None, alias='format')
        confirm: StrictBool | Literal['yes'] | None = None
        assume_yes: StrictBool | None = None
        authorized_by: AuthorizedByRequest | None = None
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
        database_names: list[StrictStr] | None = None
        connection: dict[str, Any] | None = None
        secrets: dict[str, Any] | None = None
    return DbStatusRequest


def _ProbeHostRequest() -> type[Declared]:
    class ProbeHostRequest(Declared):
        'A host to probe for its management ports.'

        object_name = 'input_probe_host'
        target: StrictStr | None = None
        server_id: StrictStr | None = None
        host: StrictStr | None = None
        ports: list[Annotated[StrictInt, Field(ge=1, le=65535)]] | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
    return ProbeHostRequest


def _ListingRequest() -> type[Declared]:
    class ListingRequest(Declared):
        'A listing that takes nothing but its format.'

        object_name = 'input_listing'
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (default) | txt.')
    return ListingRequest


def _SelfStatusRequest() -> type[Declared]:
    class SelfStatusRequest(Declared):
        'What this installation is - and, stated by the caller, when each app last ran.'

        object_name = 'input_self_status'
        f_format: StrictStr | None = Field(default=None, alias='format')
        last_runs: dict[str, LastRunRequest] | None = None
        store_error: StrictStr | None = None
    return SelfStatusRequest


def _InventorySummaryRequest() -> type[Declared]:
    class InventorySummaryRequest(Declared):
        'The inventory to summarise.'

        object_name = 'input_inventory_summary'
        inventory: StrictStr | None = Field(default=None, description="The inventory file. With an overlay it is written, the overlay's health blocks in it.")
        overlay: StrictStr | None = Field(default=None, description='A dated health overlay, merged into the inventory file first.')
        app_commands: StrictStr | None = Field(default=None, description='The app commands file.')
        date: StrictStr | None = Field(default=None, description="The stamp the page's file name opens with, YYYYMMDD or YYYYMMDD_HHMMSS; today's when it is left out.")
        output_dir: StrictStr | None = Field(default=None, description='Where the page goes.')
    return InventorySummaryRequest


def _CheckSecretRequest() -> type[Declared]:
    class CheckSecretRequest(Declared):
        'Which secret refs to prove by using them.'

        object_name = 'input_check_secret'
        refs: list[StrictStr] | None = None
        match: StrictStr | None = None
        server_ids: list[StrictStr] | None = None
        allow_name_host: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
    return CheckSecretRequest


def _RotatePasswordRequest() -> type[Declared]:
    class RotatePasswordRequest(Declared):
        'Which secret refs to rotate, and how.'

        object_name = 'input_rotate_password'
        refs: list[StrictStr] | None = None
        match: StrictStr | None = None
        allow_name_host: StrictBool | None = None
        host_overrides: dict[str, Annotated[StrictStr, NOT_BLANK]] | None = None
        password_length: Annotated[StrictInt, Field(ge=0)] | None = None
        passwords: dict[str, Any] | None = None
        plaintext_store: StrictStr | None = None
        dry_run: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=0)] | None = None
        confirm: StrictBool | Literal['yes'] | None = None
        confirm_target: StrictStr | None = None
        assume_yes: StrictBool | None = None
        reason: StrictStr | None = None
    return RotatePasswordRequest


def _IdentifierScanRequest() -> type[Declared]:
    class IdentifierScanRequest(Declared):
        "A tree to scan for this estate's identifiers."

        object_name = 'input_identifier_scan'
        root: StrictStr | None = None
        paths: list[StrictStr] | None = None
        allow: list[StrictStr] | None = None
        extensions: list[StrictStr] | None = None
        extra_terms: list[StrictStr] | None = None
        from_inventory: StrictBool | None = None
        max_examples: Annotated[StrictInt, Field(ge=0)] | None = None
    return IdentifierScanRequest


def _SecretLiteralsRequest() -> type[Declared]:
    class SecretLiteralsRequest(Declared):
        'A tree to scan for secret values.'

        object_name = 'input_secret_literals'
        root: StrictStr | None = None
        paths: list[StrictStr] | None = None
        store: StrictStr | None = None
    return SecretLiteralsRequest


def _ExampleLiftRequest() -> type[Declared]:
    class ExampleLiftRequest(Declared):
        'A config file to copy into an example.'

        object_name = 'input_example_lift'
        source: StrictStr | None
        destination: StrictStr | None = None
        blank_keys: list[StrictStr] | None = None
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
        allow: list[StrictStr] | None = None
        extra_terms: dict[str, Annotated[StrictStr, NOT_BLANK]] | None = None
        force: StrictBool | None = None
        verify: StrictBool | None = None
        notes: Any = Field(default=None)
    return ShowcaseRequest


def _CompareDatabasesRequest() -> type[Declared]:
    class CompareDatabasesRequest(Declared):
        'Two databases to compare side by side, read only.'

        object_name = 'input_compare_databases'
        source: DatabaseSideRequest | None = None
        destination: DatabaseSideRequest | None = None
        tables: list[StrictStr] | None = None
        exact: StrictBool | None = None
        run_source_code: StrictBool | None = None
        timeout_seconds: Annotated[StrictInt, Field(ge=1)] | None = None
    return CompareDatabasesRequest


def _CopySchemaRequest() -> type[Declared]:
    class CopySchemaRequest(Declared):
        'A schema to copy from one database into another.'

        object_name = 'input_copy_schema'
        source: SchemaSideRequest | None = None
        destination: SchemaSideRequest | None = None
        mode: StrictStr | None = None
        tables: list[StrictStr] | None = None
        include_tables: list[StrictStr] | None = None
        exclude_tables: list[StrictStr] | None = None
        modules: list[StrictStr] | None = None
        include_modules: list[StrictStr] | None = None
        exclude_modules: list[StrictStr] | None = None
        with_data: list[StrictStr] | None = None
        batch_size: Annotated[StrictInt, Field(ge=0)] | None = None
        create_schema: StrictBool | None = None
        skip_nonempty_tables: StrictBool | None = None
        map_filegroups: dict[str, Annotated[StrictStr, NOT_BLANK]] | None = None
        partition_boundaries: Literal['all', 'none'] | list[StrictStr | StrictInt | StrictFloat | StrictBool] | None = None
        module_passes: Annotated[StrictInt, Field(ge=0)] | None = None
        phases: list[Literal['partitions', 'change_tracking_database', 'tables', 'change_tracking_tables', 'indexes', 'checks', 'data', 'modules', 'foreign_keys']] | None = None
        plan: StrictBool | None = None
        verify: StrictBool | None = None
        keep_definer_rights: StrictBool | None = None
        run_source_code: StrictBool | None = None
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
        proxy_address: StrictStr | None = None
        min_level_view: Annotated[StrictInt, Field(ge=0, le=100)] = None
        min_level_read_config: Annotated[StrictInt, Field(ge=0, le=100)] = None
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
        "Which earlier results of dbabrain's own store a metric's collector is handed: a metric's results (2.1.0), the newest of each day (2.11) or the backups the catalog holds (2.2.0)."

        object_name = 'metric_store_reads'
        source: Literal['metric_results', 'metric_results_by_day', 'backup_catalog']
        metric_code: Annotated[StrictStr, NOT_BLANK] | None
        or_metric_code: Annotated[StrictStr, NOT_BLANK] | None = None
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
        batch_workers: Annotated[StrictInt, Field(ge=1)] = None
        batch_worker_max_batches: Annotated[StrictInt, Field(ge=1)] = None
        batch_worker_leave_seconds: Annotated[StrictInt, Field(ge=1)] = None
        collect_process_seconds: Annotated[StrictInt, Field(ge=1)] = None
        refused_login_sign_ins: Annotated[StrictInt, Field(ge=1)] = None
        store_reads_max_reads: Annotated[StrictInt, Field(ge=1)] | None = None
        note: StrictStr | None = None
    return MetricCollection


def _ReportsConfig() -> type[Declared]:
    class ReportsConfig(Declared):
        'Where the published reports live, and which ones are produced.'

        object_name = 'reports_config'
        report_base_url: StrictStr | None = None
        inventory_exclude_ip_prefixes: list[StrictStr] | None = None
        dated_pages_retention_seconds: Annotated[StrictInt, Field(ge=86400)] | None = None
        restart_notice_hours: Annotated[StrictFloat, Field(ge=0, le=720)] | None = None
        restart_notice_quiet_environments: list[StrictStr] | None = None
        repository_capacity: dict[str, Any] | None = None
        reports: list[dict[str, Any]]
        health_areas: list[dict[str, Any]] | None = None
        server_tables: list[dict[str, Any]] | None = None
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
        mcp_tools: list[StrictStr] | None = None
        one_of: list[list[StrictStr]] | None = None
        narrows: Annotated[StrictStr, NOT_BLANK] | None = None
        takes: list[StrictStr] | None = None
        requires: list[StrictStr] | None = None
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
        on_node: Literal['file', 'program', 'secret_store'] | None = None
        retired: Annotated[StrictStr, NOT_BLANK] | None = None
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
        kind: Literal['string', 'integer', 'number', 'boolean', 'array', 'object', 'json']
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
        item_constraint: ReferenceConstraint | None = None
        value_constraint: ReferenceConstraint | None = None
        free_form_reason: StrictStr | None = None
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
        web_min_level: Annotated[StrictInt, Field(ge=1, le=100)] | None
        web_answer_wait_seconds: Annotated[StrictInt, Field(ge=10, le=3600)]
        web_user_budget_usd_month: Annotated[StrictFloat, Field(ge=0)] | None
        web_feedback_per_hour: Annotated[StrictInt, Field(ge=1)]
        prices: list[Any]
        users: list[Any]
        web_users: list[Any]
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
        mcp_user_id: Annotated[StrictStr, NOT_BLANK] | None
        budget_usd_month: Annotated[StrictFloat, Field(ge=0)] | None
        budget_usd_day: Annotated[StrictFloat, Field(ge=0)] | None
        tokens_month: Annotated[StrictInt, Field(ge=0)] | None
        tokens_day: Annotated[StrictInt, Field(ge=0)] | None
        requests_day: Annotated[StrictInt, Field(ge=0)] | None
    return AiAssistUser


def _AiAssistWebUser() -> type[Declared]:
    class AiAssistWebUser(Declared):
        "Which MCP user of the node one console account is, when it asks the assistant in the report pages' box."

        object_name = 'ai_assist_web_user'
        username: Annotated[StrictStr, NOT_BLANK]
        mcp_user_id: Annotated[StrictStr, NOT_BLANK] | None
    return AiAssistWebUser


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
        security_level: Literal['account', 'signed']
        tunnel_key_seconds: Annotated[StrictInt, Field(ge=1)]
        invite_seconds: Annotated[StrictInt, Field(ge=1)]
        certificate_warn_days: Annotated[StrictInt, Field(ge=1)]
        pass_clock_slack_seconds: Annotated[StrictInt, Field(ge=0)]
        redirect_hosts: list[StrictStr]
        redirect_host_required: StrictBool
        unsigned_tools: list[StrictStr]
        signed_call_seconds: Annotated[StrictInt, Field(ge=1, le=3600)]
        accepted_accounts: list[StrictStr] | None
        service_skid: Annotated[StrictStr, NOT_BLANK] | None
        tools_listed: Literal['callable', 'all']
        notice_level: Annotated[StrictStr, NOT_BLANK]
        local_user_id: Annotated[StrictStr, NOT_BLANK] | None
        notice_tools: list[StrictStr] = None
        store_admin_only: StrictBool = None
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
        parameter: Literal['point_in_time', 'dry_run', 'confirm_target']
        argv: list[StrictStr]
    return McpRestoreConditionalArgs


def _InitRequest() -> type[Declared]:
    class InitRequest(Declared):
        'Create a tool root: the directory, the app name, and whether to overwrite.'

        object_name = 'input_init'
        root: StrictStr | None = Field(default=None, description='The directory to initialise; default the current one.')
        app_name: StrictStr | None = Field(default=None, description='The app name config.json carries; default dbabrain.')
        force: StrictBool | None = Field(default=None, description='Overwrite files that already exist.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (the envelope, default) or txt (the lines a person reads).')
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
        others_may_change: list[Any] | None = None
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
        bundle: StrictStr | None = Field(default=None, description='The bundle file to write. Required.')
        root: StrictStr | None = Field(default=None, description='The tool root to export; default the one resolved.')
        include_secrets: StrictBool | None = Field(default=None, description='Carry the encrypted secret store; default true.')
        include_assets: StrictBool | None = Field(default=None, description='Carry assets/ and data/ssh_keys/; default true.')
        force: StrictBool | None = Field(default=None, description='Overwrite an existing bundle file.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (the envelope, default) or txt (the lines a person reads).')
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
        bundle: StrictStr | None = Field(default=None, description='The bundle file to read. Required.')
        root: StrictStr | None = Field(default=None, description='The tool root to write into; default the one resolved.')
        plan_only: StrictBool | None = Field(default=None, description='Report what would be written and change nothing.')
        force: StrictBool | None = Field(default=None, description='Replace files that exist with different content.')
        include_secrets: StrictBool | None = Field(default=None, description='Write the secret store if the bundle carries one; default true.')
        include_assets: StrictBool | None = Field(default=None, description='Write assets/ and data/ssh_keys/; default true.')
        f_format: StrictStr | None = Field(default=None, alias='format', description='json (the envelope, default) or txt (the lines a person reads).')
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
        'The packaged step lists of every backup and restore kind, loaded into the backup catalog when the store holds an older revision (2.5.0).'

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
        "One step of one backup or restore run, as the backup catalog's run_steps row records it (2.5.0)."

        object_name = 'run_step'
        number: Annotated[StrictInt, Field(ge=0)]
        step: Annotated[StrictStr, NOT_BLANK]
        name: Annotated[StrictStr, NOT_BLANK]
        state: Literal['planned', 'running', 'done', 'failed', 'off', 'recovered', 'abandoned']
        recoverable: Literal['yes', 'no', 'by_correction']
    return RunStep


def _FlowStepsRequest() -> type[Declared]:
    class FlowStepsRequest(Declared):
        'What db.cli flow-steps does: list, show, set or retire a step list of the store (2.5.0).'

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
        'What db.cli flow-steps read, wrote or would write (2.5.0).'

        object_name = 'output_flow_steps'
        operation: Literal['list', 'show', 'set', 'retire']
        applied: StrictBool
        kinds: list[FlowKind]
        steps: list[FlowStep]
        changes: list[StrictStr]
    return FlowStepsAnswer


def _StepPlanAnswer() -> type[Declared]:
    class StepPlanAnswer(Declared):
        "What one step function's plan form answers at step 0: planned on its facts, off by the entry's config, or refused by name (2.5.0)."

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
        "The facts a step's plan names what it acts on by (2.5.0)."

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
        'What one step of a restore answers once it ran: its row of run_steps done, and what it did (2.5.0).'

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
    'sql_stored_result': ('SqlStoredResult', _SqlStoredResult, ()),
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
    'store_config': ('StoreConfig', _StoreConfig, ('store_sqlite', 'store_postgresql', 'store_certificate_vault', 'store_scheduler_lease')),
    'store_sqlite': ('StoreSqlite', _StoreSqlite, ()),
    'store_postgresql': ('StorePostgresql', _StorePostgresql, ()),
    'store_certificate_vault': ('StoreCertificateVault', _StoreCertificateVault, ()),
    'store_scheduler_lease': ('StoreSchedulerLease', _StoreSchedulerLease, ()),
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
    'input_list_files': ('ListFilesRequest', _ListFilesRequest, ('input_host_block',)),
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
    'output_backup_left_out': ('BackupLeftOutAnswer', _BackupLeftOutAnswer, ('output_backup_taken_database',)),
    'output_backup_taken_database': ('BackupTakenDatabaseAnswer', _BackupTakenDatabaseAnswer, ()),
    'output_backup_run_metadata': ('BackupRunMetadataAnswer', _BackupRunMetadataAnswer, ('output_backup_adopt', 'output_backup_stop', 'output_backup_catalogued', 'output_chain_gap', 'output_ransom_check', 'output_backup_scrub_counted', 'output_server_metadata_summary', 'output_backup_left_out')),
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
    'input_metric_batch': ('MetricBatchRequest', _MetricBatchRequest, ('input_metric_item',)),
    'output_metric_batch': ('MetricBatchAnswer', _MetricBatchAnswer, ()),
    'output_check_credentials': ('CheckCredentialsAnswer', _CheckCredentialsAnswer, ()),
    'output_run_sqlcmd': ('RunSqlcmdAnswer', _RunSqlcmdAnswer, ()),
    'input_backup_chain': ('BackupChainRequest', _BackupChainRequest, ()),
    'input_copy_backup_dir': ('CopyBackupDirRequest', _CopyBackupDirRequest, ('restore_space_check',)),
    'input_catalog_correct': ('CatalogCorrectRequest', _CatalogCorrectRequest, ()),
    'input_prepare_staging': ('PrepareStagingRequest', _PrepareStagingRequest, ('input_file_login', 'input_staging_chain', 'restore_space_check', 'input_incoming_file')),
    'input_staging_chain': ('StagingChainRequest', _StagingChainRequest, ()),
    'input_host_block': ('HostBlockRequest', _HostBlockRequest, ()),
    'input_mcp_host_block': ('McpHostBlockRequest', _McpHostBlockRequest, ()),
    'input_file_login': ('FileLoginRequest', _FileLoginRequest, ()),
    'input_mcp_copy_source': ('McpCopySourceRequest', _McpCopySourceRequest, ()),
    'input_mcp_ssh_host': ('McpSshHostRequest', _McpSshHostRequest, ()),
    'input_mcp_staging_target': ('McpStagingTargetRequest', _McpStagingTargetRequest, ()),
    'input_sqlcmd_host': ('SqlcmdHostRequest', _SqlcmdHostRequest, ()),
    'input_mcp_sqlcmd_host': ('McpSqlcmdHostRequest', _McpSqlcmdHostRequest, ()),
    'input_docker_host': ('DockerHostRequest', _DockerHostRequest, ()),
    'input_mcp_docker_host': ('McpDockerHostRequest', _McpDockerHostRequest, ()),
    'input_share_login': ('ShareLoginRequest', _ShareLoginRequest, ()),
    'input_mcp_share_login': ('McpShareLoginRequest', _McpShareLoginRequest, ()),
    'input_copy_file': ('CopyFileRequest', _CopyFileRequest, ()),
    'input_copy_encryption': ('CopyEncryptionRequest', _CopyEncryptionRequest, ()),
    'input_verified_file': ('VerifiedFileRequest', _VerifiedFileRequest, ()),
    'input_empty_folder': ('EmptyFolderRequest', _EmptyFolderRequest, ()),
    'input_staged_file': ('StagedFileRequest', _StagedFileRequest, ()),
    'input_incoming_file': ('IncomingFileRequest', _IncomingFileRequest, ()),
    'input_backup_instance': ('BackupInstanceRequest', _BackupInstanceRequest, ('input_host_block',)),
    'input_mcp_backup_instance': ('McpBackupInstanceRequest', _McpBackupInstanceRequest, ()),
    'input_authorized_by': ('AuthorizedByRequest', _AuthorizedByRequest, ()),
    'input_maintenance_window': ('MaintenanceWindowRequest', _MaintenanceWindowRequest, ()),
    'input_mcp_wait_facts': ('McpWaitFactsRequest', _McpWaitFactsRequest, ()),
    'input_mcp_wait_service': ('McpWaitServiceRequest', _McpWaitServiceRequest, ()),
    'input_mcp_wait_restart': ('McpWaitRestartRequest', _McpWaitRestartRequest, ()),
    'input_mcp_wait_updates': ('McpWaitUpdatesRequest', _McpWaitUpdatesRequest, ()),
    'input_target_profile': ('TargetProfileRequest', _TargetProfileRequest, ()),
    'input_last_run': ('LastRunRequest', _LastRunRequest, ()),
    'input_schema_side': ('SchemaSideRequest', _SchemaSideRequest, ()),
    'input_mcp_schema_side': ('McpSchemaSideRequest', _McpSchemaSideRequest, ()),
    'input_database_side': ('DatabaseSideRequest', _DatabaseSideRequest, ()),
    'input_mcp_database_side': ('McpDatabaseSideRequest', _McpDatabaseSideRequest, ()),
    'input_relay_side': ('RelaySideRequest', _RelaySideRequest, ()),
    'input_mcp_relay_side': ('McpRelaySideRequest', _McpRelaySideRequest, ()),
    'input_task_source': ('TaskSourceRequest', _TaskSourceRequest, ()),
    'input_task_program': ('TaskProgramRequest', _TaskProgramRequest, ('input_task_source',)),
    'input_task_parameter': ('TaskParameterRequest', _TaskParameterRequest, ()),
    'input_task_notify': ('TaskNotifyRequest', _TaskNotifyRequest, ('notify_rule',)),
    'input_metric_clock': ('MetricClockRequest', _MetricClockRequest, ()),
    'input_metric_item': ('MetricItemRequest', _MetricItemRequest, ('input_metric_clock',)),
    'input_severity_remap': ('SeverityRemapRequest', _SeverityRemapRequest, ()),
    'input_mcp_encrypt_file': ('McpEncryptFileRequest', _McpEncryptFileRequest, ('input_mcp_host_block',)),
    'input_mcp_build_showcase': ('McpBuildShowcaseRequest', _McpBuildShowcaseRequest, ()),
    'input_finish_staging': ('FinishStagingRequest', _FinishStagingRequest, ('input_file_login', 'input_staged_file')),
    'output_prepare_staging': ('PrepareStagingAnswer', _PrepareStagingAnswer, ()),
    'output_finish_staging': ('FinishStagingAnswer', _FinishStagingAnswer, ()),
    'input_prune_staged_backups': ('PruneStagedBackupsRequest', _PruneStagedBackupsRequest, ()),
    'output_refused_command': ('RefusedCommandAnswer', _RefusedCommandAnswer, ()),
    'output_registration': ('RegistrationAnswer', _RegistrationAnswer, ('output', 'output_replaced_field', 'output_login_at_new_address')),
    'output_login_at_new_address': ('LoginAtNewAddressAnswer', _LoginAtNewAddressAnswer, ()),
    'output_replaced_field': ('ReplacedFieldAnswer', _ReplacedFieldAnswer, ()),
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
    'output_mcp_answer': ('McpAnswerAnswer', _McpAnswerAnswer, ()),
    'input_mcp_run_select': ('McpRunSelectRequest', _McpRunSelectRequest, ()),
    'output_mcp_run_select': ('McpRunSelectAnswer', _McpRunSelectAnswer, ('output_mcp_run_select_data', 'output_mcp_run_select_metrics')),
    'output_mcp_run_select_data': ('McpRunSelectDataAnswer', _McpRunSelectDataAnswer, ('output_mcp_run_select_result_set',)),
    'output_mcp_run_select_result_set': ('McpRunSelectResultSetAnswer', _McpRunSelectResultSetAnswer, ()),
    'output_mcp_run_select_metrics': ('McpRunSelectMetricsAnswer', _McpRunSelectMetricsAnswer, ()),
    'output_mcp_run_select_rendered': ('McpRunSelectRenderedAnswer', _McpRunSelectRenderedAnswer, ('output_mcp_run_select_file',)),
    'output_mcp_run_select_file': ('McpRunSelectFileAnswer', _McpRunSelectFileAnswer, ()),
    'output_mcp_list_targets': ('McpListTargetsAnswer', _McpListTargetsAnswer, ('output_target_list',)),
    'output_mcp_list_objects_databases': ('McpListObjectsDatabasesAnswer', _McpListObjectsDatabasesAnswer, ('output_database_list',)),
    'output_mcp_list_objects_schemas': ('McpListObjectsSchemasAnswer', _McpListObjectsSchemasAnswer, ('output_schema_list',)),
    'output_mcp_list_objects_jobs': ('McpListObjectsJobsAnswer', _McpListObjectsJobsAnswer, ('output_job_list',)),
    'output_mcp_list_files_folder': ('McpListFilesFolderAnswer', _McpListFilesFolderAnswer, ('output_list_files',)),
    'output_mcp_list_files_share_folder': ('McpListFilesShareFolderAnswer', _McpListFilesShareFolderAnswer, ('output_smb_list',)),
    'output_mcp_list_files_backup_sets': ('McpListFilesBackupSetsAnswer', _McpListFilesBackupSetsAnswer, ('output_backup_file_list',)),
    'output_mcp_list_files_prune_plan': ('McpListFilesPrunePlanAnswer', _McpListFilesPrunePlanAnswer, ('output_backup_prune',)),
    'output_mcp_read_instance_status': ('McpReadInstanceStatusAnswer', _McpReadInstanceStatusAnswer, ('output_db_status',)),
    'output_mcp_read_instance_activity': ('McpReadInstanceActivityAnswer', _McpReadInstanceActivityAnswer, ('output_db_activity',)),
    'output_mcp_read_instance_transactions': ('McpReadInstanceTransactionsAnswer', _McpReadInstanceTransactionsAnswer, ('output_trace_session',)),
    'output_mcp_read_object_table': ('McpReadObjectTableAnswer', _McpReadObjectTableAnswer, ('output_table_info',)),
    'output_mcp_read_object_source': ('McpReadObjectSourceAnswer', _McpReadObjectSourceAnswer, ('output_object_source',)),
    'output_mcp_read_query_plan': ('McpReadQueryPlanAnswer', _McpReadQueryPlanAnswer, ('output_mcp_read_query_plan_data',)),
    'output_mcp_read_file_content': ('McpReadFileContentAnswer', _McpReadFileContentAnswer, ('output_read_file',)),
    'output_mcp_read_file_sha256': ('McpReadFileSha256Answer', _McpReadFileSha256Answer, ('output_file_checksum',)),
    'output_mcp_read_host_facts': ('McpReadHostFactsAnswer', _McpReadHostFactsAnswer, ('output_gate_report',)),
    'output_mcp_read_host_ports': ('McpReadHostPortsAnswer', _McpReadHostPortsAnswer, ('output_probe_host',)),
    'output_mcp_read_node_status': ('McpReadNodeStatusAnswer', _McpReadNodeStatusAnswer, ('output_self_status',)),
    'output_mcp_read_node_key': ('McpReadNodeKeyAnswer', _McpReadNodeKeyAnswer, ('output_key_status',)),
    'output_mcp_read_config_reference': ('McpReadConfigReferenceAnswer', _McpReadConfigReferenceAnswer, ('output_describe_object',)),
    'output_mcp_read_guide': ('McpReadGuideAnswer', _McpReadGuideAnswer, ('output_guide',)),
    'output_mcp_check_config_objects': ('McpCheckConfigObjectsAnswer', _McpCheckConfigObjectsAnswer, ('output_check_objects',)),
    'output_mcp_check_config_references': ('McpCheckConfigReferencesAnswer', _McpCheckConfigReferencesAnswer, ('output_check_references',)),
    'output_mcp_check_config_credentials': ('McpCheckConfigCredentialsAnswer', _McpCheckConfigCredentialsAnswer, ('output_check_credentials',)),
    'output_mcp_check_config_secrets': ('McpCheckConfigSecretsAnswer', _McpCheckConfigSecretsAnswer, ('output_secret_check',)),
    'output_mcp_check_config_secret_literals': ('McpCheckConfigSecretLiteralsAnswer', _McpCheckConfigSecretLiteralsAnswer, ('output_identifier_scan',)),
    'output_mcp_check_config_identifiers': ('McpCheckConfigIdentifiersAnswer', _McpCheckConfigIdentifiersAnswer, ('output_identifier_scan',)),
    'output_mcp_check_instance_metadata': ('McpCheckInstanceMetadataAnswer', _McpCheckInstanceMetadataAnswer, ('output_gate_report',)),
    'output_mcp_check_instance_patch_precheck': ('McpCheckInstancePatchPrecheckAnswer', _McpCheckInstancePatchPrecheckAnswer, ('output_gate_report',)),
    'output_mcp_check_instance_patch_build': ('McpCheckInstancePatchBuildAnswer', _McpCheckInstancePatchBuildAnswer, ('output_gate_report',)),
    'output_mcp_check_instance_compare_databases': ('McpCheckInstanceCompareDatabasesAnswer', _McpCheckInstanceCompareDatabasesAnswer, ('output_compare_databases',)),
    'output_mcp_run_sql_script': ('McpRunSqlScriptAnswer', _McpRunSqlScriptAnswer, ('output_run_sqlcmd',)),
    'output_mcp_run_cmd': ('McpRunCmdAnswer', _McpRunCmdAnswer, ('output_run_cmd',)),
    'output_mcp_run_backup_stop': ('McpRunBackupStopAnswer', _McpRunBackupStopAnswer, ('output_backup_stop',)),
    'output_mcp_run_backup_start': ('McpRunBackupStartAnswer', _McpRunBackupStartAnswer, ('output_backup_database',)),
    'output_mcp_manage_staging_finish': ('McpManageStagingFinishAnswer', _McpManageStagingFinishAnswer, ('output_finish_staging',)),
    'output_mcp_manage_staging_prepare': ('McpManageStagingPrepareAnswer', _McpManageStagingPrepareAnswer, ('output_prepare_staging',)),
    'output_mcp_manage_instance_remove': ('McpManageInstanceRemoveAnswer', _McpManageInstanceRemoveAnswer, ('output_instance_remove',)),
    'output_mcp_manage_instance_remove_from_report': ('McpManageInstanceRemoveFromReportAnswer', _McpManageInstanceRemoveFromReportAnswer, ('output_report_server_remove',)),
    'output_mcp_manage_instance_set_active': ('McpManageInstanceSetActiveAnswer', _McpManageInstanceSetActiveAnswer, ('output_config_edit',)),
    'output_mcp_manage_instance_add': ('McpManageInstanceAddAnswer', _McpManageInstanceAddAnswer, ('output_registration',)),
    'output_mcp_manage_credential_rotate_password': ('McpManageCredentialRotatePasswordAnswer', _McpManageCredentialRotatePasswordAnswer, ('output_secret_check',)),
    'output_mcp_manage_credential_remove': ('McpManageCredentialRemoveAnswer', _McpManageCredentialRemoveAnswer, ('output_credential_remove',)),
    'output_mcp_manage_credential_add_host_login': ('McpManageCredentialAddHostLoginAnswer', _McpManageCredentialAddHostLoginAnswer, ('output_registration',)),
    'output_mcp_manage_credential_add_share_login': ('McpManageCredentialAddShareLoginAnswer', _McpManageCredentialAddShareLoginAnswer, ('output_smb_credential',)),
    'output_mcp_manage_credential_seal_ssh_key': ('McpManageCredentialSealSshKeyAnswer', _McpManageCredentialSealSshKeyAnswer, ('output_seal_ssh_key',)),
    'output_mcp_manage_sql_task_add_command': ('McpManageSqlTaskAddCommandAnswer', _McpManageSqlTaskAddCommandAnswer, ('output_registration',)),
    'output_mcp_manage_sql_task_add_target': ('McpManageSqlTaskAddTargetAnswer', _McpManageSqlTaskAddTargetAnswer, ('output_registration',)),
    'output_mcp_manage_metric_switch': ('McpManageMetricSwitchAnswer', _McpManageMetricSwitchAnswer, ('output_config_edit',)),
    'output_mcp_manage_metric_set_severity': ('McpManageMetricSetSeverityAnswer', _McpManageMetricSetSeverityAnswer, ('output_config_edit',)),
    'output_mcp_manage_metric_set_env': ('McpManageMetricSetEnvAnswer', _McpManageMetricSetEnvAnswer, ('output_config_edit',)),
    'output_mcp_manage_app_command_set': ('McpManageAppCommandSetAnswer', _McpManageAppCommandSetAnswer, ('output_config_edit',)),
    'output_mcp_manage_config_remove_entry': ('McpManageConfigRemoveEntryAnswer', _McpManageConfigRemoveEntryAnswer, ('output_entry_remove',)),
    'output_mcp_manage_config_upgrade': ('McpManageConfigUpgradeAnswer', _McpManageConfigUpgradeAnswer, ('output_config_migration',)),
    'output_mcp_manage_config_standardize_names': ('McpManageConfigStandardizeNamesAnswer', _McpManageConfigStandardizeNamesAnswer, ('output_config_migration',)),
    'output_mcp_manage_config_lift_example': ('McpManageConfigLiftExampleAnswer', _McpManageConfigLiftExampleAnswer, ('output_example_lift',)),
    'output_mcp_manage_config_encrypt_secrets': ('McpManageConfigEncryptSecretsAnswer', _McpManageConfigEncryptSecretsAnswer, ('output_encrypt_secret',)),
    'output_mcp_manage_host_restart_host': ('McpManageHostRestartHostAnswer', _McpManageHostRestartHostAnswer, ('output_gate_report',)),
    'output_mcp_manage_host_install_updates': ('McpManageHostInstallUpdatesAnswer', _McpManageHostInstallUpdatesAnswer, ('output_gate_report',)),
    'output_mcp_manage_host_service': ('McpManageHostServiceAnswer', _McpManageHostServiceAnswer, ('output_gate_report',)),
    'output_mcp_manage_job_disable': ('McpManageJobDisableAnswer', _McpManageJobDisableAnswer, ('output_gate_report',)),
    'output_mcp_manage_job_start': ('McpManageJobStartAnswer', _McpManageJobStartAnswer, ('output_gate_report',)),
    'output_mcp_manage_lab_database_move': ('McpManageLabDatabaseMoveAnswer', _McpManageLabDatabaseMoveAnswer, ('output_move_db_docker',)),
    'output_mcp_manage_lab_database_create': ('McpManageLabDatabaseCreateAnswer', _McpManageLabDatabaseCreateAnswer, ('output_create_db_docker',)),
    'output_mcp_kill_session': ('McpKillSessionAnswer', _McpKillSessionAnswer, ('output_gate_report',)),
    'output_mcp_shrink_log': ('McpShrinkLogAnswer', _McpShrinkLogAnswer, ('output_gate_report',)),
    'output_mcp_apply_patch': ('McpApplyPatchAnswer', _McpApplyPatchAnswer, ('output_gate_report',)),
    'output_mcp_copy_schema': ('McpCopySchemaAnswer', _McpCopySchemaAnswer, ('output_copy_schema',)),
    'output_mcp_copy_instance_metadata_replay': ('McpCopyInstanceMetadataReplayAnswer', _McpCopyInstanceMetadataReplayAnswer, ('output_gate_report',)),
    'output_mcp_copy_instance_metadata_export': ('McpCopyInstanceMetadataExportAnswer', _McpCopyInstanceMetadataExportAnswer, ('output_gate_report',)),
    'output_mcp_copy_files_direct': ('McpCopyFilesDirectAnswer', _McpCopyFilesDirectAnswer, ('output_copy_files',)),
    'output_mcp_copy_files_relay': ('McpCopyFilesRelayAnswer', _McpCopyFilesRelayAnswer, ('output_file_relay',)),
    'output_mcp_send_file_file': ('McpSendFileFileAnswer', _McpSendFileFileAnswer, ('output_file_copy',)),
    'output_mcp_send_file_archive': ('McpSendFileArchiveAnswer', _McpSendFileArchiveAnswer, ('output_file_pull_push',)),
    'output_mcp_delete_files_stray_file': ('McpDeleteFilesStrayFileAnswer', _McpDeleteFilesStrayFileAnswer, ('output_file_delete',)),
    'output_mcp_delete_files_verified': ('McpDeleteFilesVerifiedAnswer', _McpDeleteFilesVerifiedAnswer, ('output_files_delete_verified',)),
    'output_mcp_delete_files_empty_folders': ('McpDeleteFilesEmptyFoldersAnswer', _McpDeleteFilesEmptyFoldersAnswer, ('output_folders_delete_empty',)),
    'output_mcp_delete_files_share_file': ('McpDeleteFilesShareFileAnswer', _McpDeleteFilesShareFileAnswer, ('output_smb_delete',)),
    'output_mcp_encrypt_file': ('McpEncryptFileAnswer', _McpEncryptFileAnswer, ('output_file_encrypt',)),
    'output_mcp_request_key': ('McpRequestKeyAnswer', _McpRequestKeyAnswer, ('output_key_request',)),
    'output_mcp_create_tool_root': ('McpCreateToolRootAnswer', _McpCreateToolRootAnswer, ('output_init',)),
    'output_mcp_export_config': ('McpExportConfigAnswer', _McpExportConfigAnswer, ('output_export_data',)),
    'output_mcp_import_config': ('McpImportConfigAnswer', _McpImportConfigAnswer, ('output_import_data',)),
    'output_mcp_build_showcase': ('McpBuildShowcaseAnswer', _McpBuildShowcaseAnswer, ('output_showcase',)),
    'output_mcp_build_inventory_summary': ('McpBuildInventorySummaryAnswer', _McpBuildInventorySummaryAnswer, ('output_inventory_summary',)),
    'output_mcp_read_query_plan_data': ('McpReadQueryPlanDataAnswer', _McpReadQueryPlanDataAnswer, ()),
    'output_mcp_run_sql_write': ('McpRunSqlWriteAnswer', _McpRunSqlWriteAnswer, ('output_mcp_run_select_data',)),
    'output_mcp_run_sql_write_rendered': ('McpRunSqlWriteRenderedAnswer', _McpRunSqlWriteRenderedAnswer, ('output_mcp_run_select_file',)),
    'output_mcp_check_instance_restore': ('McpCheckInstanceRestoreAnswer', _McpCheckInstanceRestoreAnswer, ()),
    'output_mcp_run_restore_entry_plan': ('McpRunRestoreEntryPlanAnswer', _McpRunRestoreEntryPlanAnswer, ()),
    'output_mcp_run_restore_entry_started': ('McpRunRestoreEntryStartedAnswer', _McpRunRestoreEntryStartedAnswer, ()),
    'output_mcp_read_store_schema': ('McpReadStoreSchemaAnswer', _McpReadStoreSchemaAnswer, ()),
    'output_mcp_read_store_query': ('McpReadStoreQueryAnswer', _McpReadStoreQueryAnswer, ()),
    'output_mcp_printed_text': ('McpPrintedTextAnswer', _McpPrintedTextAnswer, ()),
    'input_mcp_list_objects_databases': ('McpListObjectsDatabasesRequest', _McpListObjectsDatabasesRequest, ()),
    'input_mcp_list_objects_schemas': ('McpListObjectsSchemasRequest', _McpListObjectsSchemasRequest, ()),
    'input_mcp_list_objects_jobs': ('McpListObjectsJobsRequest', _McpListObjectsJobsRequest, ()),
    'input_mcp_list_files_folder': ('McpListFilesFolderRequest', _McpListFilesFolderRequest, ('input_mcp_host_block',)),
    'input_mcp_list_files_share_folder': ('McpListFilesShareFolderRequest', _McpListFilesShareFolderRequest, ()),
    'input_mcp_list_files_backup_sets': ('McpListFilesBackupSetsRequest', _McpListFilesBackupSetsRequest, ('input_mcp_host_block', 'input_mcp_backup_instance')),
    'input_mcp_list_files_prune_plan': ('McpListFilesPrunePlanRequest', _McpListFilesPrunePlanRequest, ('input_mcp_host_block', 'input_mcp_backup_instance')),
    'input_mcp_read_instance_status': ('McpReadInstanceStatusRequest', _McpReadInstanceStatusRequest, ()),
    'input_mcp_read_instance_requests': ('McpReadInstanceRequestsRequest', _McpReadInstanceRequestsRequest, ()),
    'input_mcp_read_instance_blocking': ('McpReadInstanceBlockingRequest', _McpReadInstanceBlockingRequest, ()),
    'input_mcp_read_instance_waits': ('McpReadInstanceWaitsRequest', _McpReadInstanceWaitsRequest, ()),
    'input_mcp_read_instance_top_queries': ('McpReadInstanceTopQueriesRequest', _McpReadInstanceTopQueriesRequest, ()),
    'input_mcp_read_instance_deadlocks': ('McpReadInstanceDeadlocksRequest', _McpReadInstanceDeadlocksRequest, ()),
    'input_mcp_read_instance_errorlog': ('McpReadInstanceErrorlogRequest', _McpReadInstanceErrorlogRequest, ()),
    'input_mcp_read_instance_transactions': ('McpReadInstanceTransactionsRequest', _McpReadInstanceTransactionsRequest, ()),
    'input_mcp_read_object_table': ('McpReadObjectTableRequest', _McpReadObjectTableRequest, ()),
    'input_mcp_read_object_source': ('McpReadObjectSourceRequest', _McpReadObjectSourceRequest, ()),
    'input_mcp_read_query_plan': ('McpReadQueryPlanRequest', _McpReadQueryPlanRequest, ()),
    'input_mcp_read_file_content': ('McpReadFileContentRequest', _McpReadFileContentRequest, ('input_mcp_host_block',)),
    'input_mcp_read_file_sha256': ('McpReadFileSha256Request', _McpReadFileSha256Request, ('input_mcp_host_block',)),
    'input_mcp_read_host_facts': ('McpReadHostFactsRequest', _McpReadHostFactsRequest, ('input_mcp_wait_facts',)),
    'input_mcp_read_host_ports': ('McpReadHostPortsRequest', _McpReadHostPortsRequest, ()),
    'input_mcp_read_node_status': ('McpReadNodeStatusRequest', _McpReadNodeStatusRequest, ('input_last_run',)),
    'input_mcp_read_node_key': ('McpReadNodeKeyRequest', _McpReadNodeKeyRequest, ()),
    'input_mcp_check_config_objects': ('McpCheckConfigObjectsRequest', _McpCheckConfigObjectsRequest, ()),
    'input_mcp_check_config_references': ('McpCheckConfigReferencesRequest', _McpCheckConfigReferencesRequest, ()),
    'input_mcp_check_config_credentials': ('McpCheckConfigCredentialsRequest', _McpCheckConfigCredentialsRequest, ()),
    'input_mcp_check_config_secrets': ('McpCheckConfigSecretsRequest', _McpCheckConfigSecretsRequest, ()),
    'input_mcp_check_config_secret_literals': ('McpCheckConfigSecretLiteralsRequest', _McpCheckConfigSecretLiteralsRequest, ()),
    'input_mcp_check_config_identifiers': ('McpCheckConfigIdentifiersRequest', _McpCheckConfigIdentifiersRequest, ()),
    'input_mcp_check_instance_metadata': ('McpCheckInstanceMetadataRequest', _McpCheckInstanceMetadataRequest, ()),
    'input_mcp_check_instance_patch_precheck': ('McpCheckInstancePatchPrecheckRequest', _McpCheckInstancePatchPrecheckRequest, ('input_maintenance_window',)),
    'input_mcp_check_instance_patch_build': ('McpCheckInstancePatchBuildRequest', _McpCheckInstancePatchBuildRequest, ()),
    'input_mcp_check_instance_compare_databases': ('McpCheckInstanceCompareDatabasesRequest', _McpCheckInstanceCompareDatabasesRequest, ('input_mcp_database_side',)),
    'input_mcp_run_sql_write': ('McpRunSqlWriteRequest', _McpRunSqlWriteRequest, ('input_target_profile',)),
    'input_mcp_run_sql_script': ('McpRunSqlScriptRequest', _McpRunSqlScriptRequest, ('input_mcp_sqlcmd_host',)),
    'input_mcp_run_cmd': ('McpRunCmdRequest', _McpRunCmdRequest, ('input_target_profile', 'input_authorized_by')),
    'input_mcp_run_backup_stop': ('McpRunBackupStopRequest', _McpRunBackupStopRequest, ('input_mcp_host_block',)),
    'input_mcp_run_backup_start': ('McpRunBackupStartRequest', _McpRunBackupStartRequest, ('input_mcp_host_block',)),
    'input_mcp_manage_staging_finish': ('McpManageStagingFinishRequest', _McpManageStagingFinishRequest, ('input_mcp_staging_target', 'input_staged_file')),
    'input_mcp_manage_staging_prepare': ('McpManageStagingPrepareRequest', _McpManageStagingPrepareRequest, ('input_mcp_ssh_host', 'input_mcp_staging_target', 'input_staging_chain', 'restore_space_check', 'input_incoming_file')),
    'input_mcp_manage_instance_remove': ('McpManageInstanceRemoveRequest', _McpManageInstanceRemoveRequest, ()),
    'input_mcp_manage_instance_remove_from_report': ('McpManageInstanceRemoveFromReportRequest', _McpManageInstanceRemoveFromReportRequest, ()),
    'input_mcp_manage_instance_set_active': ('McpManageInstanceSetActiveRequest', _McpManageInstanceSetActiveRequest, ()),
    'input_mcp_manage_instance_add': ('McpManageInstanceAddRequest', _McpManageInstanceAddRequest, ()),
    'input_mcp_manage_credential_rotate_password': ('McpManageCredentialRotatePasswordRequest', _McpManageCredentialRotatePasswordRequest, ()),
    'input_mcp_manage_credential_remove': ('McpManageCredentialRemoveRequest', _McpManageCredentialRemoveRequest, ()),
    'input_mcp_manage_credential_add_host_login': ('McpManageCredentialAddHostLoginRequest', _McpManageCredentialAddHostLoginRequest, ()),
    'input_mcp_manage_credential_add_share_login': ('McpManageCredentialAddShareLoginRequest', _McpManageCredentialAddShareLoginRequest, ()),
    'input_mcp_manage_credential_seal_ssh_key': ('McpManageCredentialSealSshKeyRequest', _McpManageCredentialSealSshKeyRequest, ()),
    'input_mcp_manage_sql_task_add_command': ('McpManageSqlTaskAddCommandRequest', _McpManageSqlTaskAddCommandRequest, ('input_task_parameter', 'input_task_program')),
    'input_mcp_manage_sql_task_add_target': ('McpManageSqlTaskAddTargetRequest', _McpManageSqlTaskAddTargetRequest, ('time_window', 'input_task_notify', 'output')),
    'input_mcp_manage_metric_switch': ('McpManageMetricSwitchRequest', _McpManageMetricSwitchRequest, ()),
    'input_mcp_manage_metric_set_severity': ('McpManageMetricSetSeverityRequest', _McpManageMetricSetSeverityRequest, ('input_severity_remap',)),
    'input_mcp_manage_metric_set_env': ('McpManageMetricSetEnvRequest', _McpManageMetricSetEnvRequest, ()),
    'input_mcp_manage_app_command_set': ('McpManageAppCommandSetRequest', _McpManageAppCommandSetRequest, ('time_window',)),
    'input_mcp_manage_config_remove_entry': ('McpManageConfigRemoveEntryRequest', _McpManageConfigRemoveEntryRequest, ()),
    'input_mcp_manage_config_upgrade': ('McpManageConfigUpgradeRequest', _McpManageConfigUpgradeRequest, ()),
    'input_mcp_manage_config_standardize_names': ('McpManageConfigStandardizeNamesRequest', _McpManageConfigStandardizeNamesRequest, ()),
    'input_mcp_manage_config_lift_example': ('McpManageConfigLiftExampleRequest', _McpManageConfigLiftExampleRequest, ()),
    'input_mcp_manage_config_encrypt_secrets': ('McpManageConfigEncryptSecretsRequest', _McpManageConfigEncryptSecretsRequest, ()),
    'input_mcp_manage_host_restart_host': ('McpManageHostRestartHostRequest', _McpManageHostRestartHostRequest, ('input_mcp_wait_restart', 'input_maintenance_window', 'input_authorized_by')),
    'input_mcp_manage_host_install_updates': ('McpManageHostInstallUpdatesRequest', _McpManageHostInstallUpdatesRequest, ('input_mcp_wait_updates', 'input_maintenance_window', 'input_authorized_by')),
    'input_mcp_manage_host_stop_service': ('McpManageHostStopServiceRequest', _McpManageHostStopServiceRequest, ('input_mcp_wait_service', 'input_authorized_by')),
    'input_mcp_manage_host_restart_service': ('McpManageHostRestartServiceRequest', _McpManageHostRestartServiceRequest, ('input_mcp_wait_service', 'input_authorized_by')),
    'input_mcp_manage_host_start_service': ('McpManageHostStartServiceRequest', _McpManageHostStartServiceRequest, ('input_mcp_wait_service', 'input_authorized_by')),
    'input_mcp_manage_job_disable': ('McpManageJobDisableRequest', _McpManageJobDisableRequest, ('input_authorized_by',)),
    'input_mcp_manage_job_start': ('McpManageJobStartRequest', _McpManageJobStartRequest, ('input_authorized_by',)),
    'input_mcp_manage_lab_database_move': ('McpManageLabDatabaseMoveRequest', _McpManageLabDatabaseMoveRequest, ('input_mcp_docker_host',)),
    'input_mcp_manage_lab_database_create': ('McpManageLabDatabaseCreateRequest', _McpManageLabDatabaseCreateRequest, ('input_mcp_docker_host',)),
    'input_mcp_kill_session': ('McpKillSessionRequest', _McpKillSessionRequest, ('input_authorized_by',)),
    'input_mcp_shrink_log': ('McpShrinkLogRequest', _McpShrinkLogRequest, ('input_authorized_by',)),
    'input_mcp_apply_patch': ('McpApplyPatchRequest', _McpApplyPatchRequest, ('input_maintenance_window', 'input_authorized_by')),
    'input_mcp_copy_schema': ('McpCopySchemaRequest', _McpCopySchemaRequest, ('input_mcp_schema_side',)),
    'input_mcp_copy_instance_metadata_replay': ('McpCopyInstanceMetadataReplayRequest', _McpCopyInstanceMetadataReplayRequest, ('input_authorized_by',)),
    'input_mcp_copy_instance_metadata_export': ('McpCopyInstanceMetadataExportRequest', _McpCopyInstanceMetadataExportRequest, ()),
    'input_mcp_copy_files_direct': ('McpCopyFilesDirectRequest', _McpCopyFilesDirectRequest, ('input_mcp_copy_source', 'input_mcp_ssh_host', 'input_mcp_share_login', 'input_copy_file', 'input_copy_encryption')),
    'input_mcp_copy_files_relay': ('McpCopyFilesRelayRequest', _McpCopyFilesRelayRequest, ('input_mcp_relay_side',)),
    'input_mcp_copy_one_file': ('McpCopyOneFileRequest', _McpCopyOneFileRequest, ()),
    'input_mcp_copy_archive': ('McpCopyArchiveRequest', _McpCopyArchiveRequest, ('input_mcp_host_block',)),
    'input_mcp_delete_files_stray_file': ('McpDeleteFilesStrayFileRequest', _McpDeleteFilesStrayFileRequest, ('input_mcp_host_block',)),
    'input_mcp_delete_files_verified': ('McpDeleteFilesVerifiedRequest', _McpDeleteFilesVerifiedRequest, ('input_mcp_host_block', 'input_verified_file')),
    'input_mcp_delete_files_empty_folders': ('McpDeleteFilesEmptyFoldersRequest', _McpDeleteFilesEmptyFoldersRequest, ('input_mcp_host_block', 'input_empty_folder')),
    'input_mcp_delete_files_share_file': ('McpDeleteFilesShareFileRequest', _McpDeleteFilesShareFileRequest, ()),
    'input_mcp_check_instance_restore': ('McpCheckInstanceRestoreRequest', _McpCheckInstanceRestoreRequest, ()),
    'input_mcp_run_restore_entry': ('McpRunRestoreEntryRequest', _McpRunRestoreEntryRequest, ()),
    'input_mcp_read_store_schema': ('McpReadStoreSchemaRequest', _McpReadStoreSchemaRequest, ()),
    'input_mcp_read_store_query': ('McpReadStoreQueryRequest', _McpReadStoreQueryRequest, ()),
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
    'output_copy_schema': ('CopySchemaAnswer', _CopySchemaAnswer, ('output_copy_schema_destination',)),
    'output_copy_schema_destination': ('CopySchemaDestinationAnswer', _CopySchemaDestinationAnswer, ()),
    'input_authorize': ('AuthorizeRequest', _AuthorizeRequest, ()),
    'input_ask': ('AskRequest', _AskRequest, ()),
    'input_host_operation': ('HostOperationRequest', _HostOperationRequest, ('maintenance_settings', 'input_maintenance_window', 'input_authorized_by')),
    'input_sqlserver_emergency': ('SqlserverEmergencyRequest', _SqlserverEmergencyRequest, ('input_authorized_by',)),
    'input_sqlserver_patch': ('SqlserverPatchRequest', _SqlserverPatchRequest, ('input_maintenance_window', 'input_authorized_by')),
    'input_sqlserver_instance': ('SqlserverInstanceRequest', _SqlserverInstanceRequest, ('input_authorized_by',)),
    'input_file_transfer': ('FileTransferRequest', _FileTransferRequest, ('input_relay_side',)),
    'input_backup_pack': ('BackupPackRequest', _BackupPackRequest, ('input_host_block',)),
    'input_build_digest': ('BuildDigestRequest', _BuildDigestRequest, ()),
    'input_file_checksum': ('FileChecksumRequest', _FileChecksumRequest, ('input_host_block',)),
    'input_copy_files': ('CopyFilesRequest', _CopyFilesRequest, ('input_copy_file', 'input_file_login', 'input_share_login', 'input_copy_encryption')),
    'input_backup_stop': ('BackupStopRequest', _BackupStopRequest, ('input_host_block',)),
    'input_backup_files': ('BackupFilesRequest', _BackupFilesRequest, ('input_host_block', 'input_backup_instance')),
    'input_file_delete': ('FileDeleteRequest', _FileDeleteRequest, ('input_host_block',)),
    'input_folder_delete_empty': ('FolderDeleteEmptyRequest', _FolderDeleteEmptyRequest, ()),
    'input_folders_delete_empty': ('FoldersDeleteEmptyRequest', _FoldersDeleteEmptyRequest, ('input_host_block', 'input_empty_folder')),
    'input_read_file': ('ReadFileRequest', _ReadFileRequest, ('input_host_block',)),
    'input_file_encrypt': ('FileEncryptRequest', _FileEncryptRequest, ('input_host_block',)),
    'input_file_verify_encrypted': ('FileVerifyEncryptedRequest', _FileVerifyEncryptedRequest, ()),
    'input_file_fetch_decrypted': ('FileFetchDecryptedRequest', _FileFetchDecryptedRequest, ()),
    'input_file_decrypt_on_host': ('FileDecryptOnHostRequest', _FileDecryptOnHostRequest, ()),
    'input_file_delete_verified': ('FileDeleteVerifiedRequest', _FileDeleteVerifiedRequest, ()),
    'input_files_delete_verified': ('FilesDeleteVerifiedRequest', _FilesDeleteVerifiedRequest, ('input_host_block', 'input_verified_file')),
    'input_catalog': ('CatalogRequest', _CatalogRequest, ()),
    'input_table_load': ('TableLoadRequest', _TableLoadRequest, ()),
    'input_describe_object': ('DescribeObjectRequest', _DescribeObjectRequest, ()),
    'input_due_check': ('DueCheckRequest', _DueCheckRequest, ()),
    'input_config_check': ('ConfigCheckRequest', _ConfigCheckRequest, ()),
    'input_credentials_check': ('CredentialsCheckRequest', _CredentialsCheckRequest, ()),
    'input_config_migration': ('ConfigMigrationRequest', _ConfigMigrationRequest, ()),
    'input_restore_step': ('RestoreStepRequest', _RestoreStepRequest, ()),
    'input_remote_target': ('RemoteTargetRequest', _RemoteTargetRequest, ()),
    'input_restore_key': ('RestoreKeyRequest', _RestoreKeyRequest, ()),
    'input_restore_metadata': ('RestoreMetadataRequest', _RestoreMetadataRequest, ()),
    'input_verify_restore': ('VerifyRestoreRequest', _VerifyRestoreRequest, ()),
    'input_backup_database': ('BackupDatabaseRequest', _BackupDatabaseRequest, ('input_host_block',)),
    'input_create_db_docker': ('CreateDbDockerRequest', _CreateDbDockerRequest, ('input_docker_host',)),
    'input_move_db_docker': ('MoveDbDockerRequest', _MoveDbDockerRequest, ('input_docker_host',)),
    'input_run_sqlcmd': ('RunSqlcmdRequest', _RunSqlcmdRequest, ('input_sqlcmd_host',)),
    'input_smb': ('SmbRequest', _SmbRequest, ()),
    'output_smb_list': ('SmbListAnswer', _SmbListAnswer, ()),
    'output_smb_get': ('SmbGetAnswer', _SmbGetAnswer, ()),
    'output_smb_delete': ('SmbDeleteAnswer', _SmbDeleteAnswer, ()),
    'output_smb_credential': ('SmbCredentialAnswer', _SmbCredentialAnswer, ()),
    'input_instance_add': ('InstanceAddRequest', _InstanceAddRequest, ()),
    'input_remote_credential_add': ('RemoteCredentialAddRequest', _RemoteCredentialAddRequest, ()),
    'input_sql_command_add': ('SqlCommandAddRequest', _SqlCommandAddRequest, ('input_task_parameter', 'input_task_program')),
    'input_sql_target_add': ('SqlTargetAddRequest', _SqlTargetAddRequest, ('time_window', 'input_task_notify', 'output')),
    'input_add_sql': ('AddSqlRequest', _AddSqlRequest, ()),
    'input_metric_toggle': ('MetricToggleRequest', _MetricToggleRequest, ()),
    'input_metric_severity': ('MetricSeverityRequest', _MetricSeverityRequest, ('input_severity_remap',)),
    'input_instance_active': ('InstanceActiveRequest', _InstanceActiveRequest, ()),
    'input_metric_env': ('MetricEnvRequest', _MetricEnvRequest, ()),
    'input_app_command_set': ('AppCommandSetRequest', _AppCommandSetRequest, ('time_window',)),
    'input_secret_set': ('SecretSetRequest', _SecretSetRequest, ()),
    'input_secret_remove': ('SecretRemoveRequest', _SecretRemoveRequest, ()),
    'input_seal_ssh_key': ('SealSshKeyRequest', _SealSshKeyRequest, ()),
    'input_sealed_file': ('SealedFileRequest', _SealedFileRequest, ()),
    'input_ai_key': ('AiKeyRequest', _AiKeyRequest, ()),
    'input_key_request': ('KeyRequestRequest', _KeyRequestRequest, ()),
    'input_key_status': ('KeyStatusRequest', _KeyStatusRequest, ()),
    'input_run_sql': ('RunSqlRequest', _RunSqlRequest, ('input_target_profile',)),
    'input_run_cmd': ('RunCmdRequest', _RunCmdRequest, ('input_target_profile', 'input_authorized_by')),
    'input_trace_session': ('TraceSessionRequest', _TraceSessionRequest, ()),
    'input_db_status': ('DbStatusRequest', _DbStatusRequest, ()),
    'input_probe_host': ('ProbeHostRequest', _ProbeHostRequest, ()),
    'input_listing': ('ListingRequest', _ListingRequest, ()),
    'input_self_status': ('SelfStatusRequest', _SelfStatusRequest, ('input_last_run',)),
    'input_inventory_summary': ('InventorySummaryRequest', _InventorySummaryRequest, ()),
    'input_check_secret': ('CheckSecretRequest', _CheckSecretRequest, ()),
    'input_rotate_password': ('RotatePasswordRequest', _RotatePasswordRequest, ()),
    'input_identifier_scan': ('IdentifierScanRequest', _IdentifierScanRequest, ()),
    'input_secret_literals': ('SecretLiteralsRequest', _SecretLiteralsRequest, ()),
    'input_example_lift': ('ExampleLiftRequest', _ExampleLiftRequest, ()),
    'input_showcase': ('ShowcaseRequest', _ShowcaseRequest, ()),
    'input_compare_databases': ('CompareDatabasesRequest', _CompareDatabasesRequest, ('input_database_side',)),
    'input_copy_schema': ('CopySchemaRequest', _CopySchemaRequest, ('input_schema_side',)),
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
    'reference_constraint': ('ReferenceConstraint', _ReferenceConstraint, ('reference_constraint',)),
    'ai_assist_settings': ('AiAssistSettings', _AiAssistSettings, ()),
    'ai_assist_price': ('AiAssistPrice', _AiAssistPrice, ()),
    'ai_assist_user': ('AiAssistUser', _AiAssistUser, ()),
    'ai_assist_web_user': ('AiAssistWebUser', _AiAssistWebUser, ()),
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
    'check-credentials': 'input_credentials_check',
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
#: An MCP tool's own request and answer, where the reference declares one (``mcp_tools``).
MCP_REQUESTS: dict[str, str] = {
    'apply-patch': 'input_mcp_apply_patch',
    'build-inventory-summary': 'input_inventory_summary',
    'build-showcase': 'input_mcp_build_showcase',
    'check-config credentials': 'input_mcp_check_config_credentials',
    'check-config identifiers': 'input_mcp_check_config_identifiers',
    'check-config objects': 'input_mcp_check_config_objects',
    'check-config references': 'input_mcp_check_config_references',
    'check-config secret-literals': 'input_mcp_check_config_secret_literals',
    'check-config secrets': 'input_mcp_check_config_secrets',
    'check-instance compare-databases': 'input_mcp_check_instance_compare_databases',
    'check-instance metadata': 'input_mcp_check_instance_metadata',
    'check-instance patch-build': 'input_mcp_check_instance_patch_build',
    'check-instance patch-precheck': 'input_mcp_check_instance_patch_precheck',
    'check-instance restore': 'input_mcp_check_instance_restore',
    'copy-files direct': 'input_mcp_copy_files_direct',
    'copy-files relay': 'input_mcp_copy_files_relay',
    'copy-instance-metadata export': 'input_mcp_copy_instance_metadata_export',
    'copy-instance-metadata replay': 'input_mcp_copy_instance_metadata_replay',
    'copy-schema': 'input_mcp_copy_schema',
    'create-tool-root': 'input_init',
    'delete-files empty-folders': 'input_mcp_delete_files_empty_folders',
    'delete-files share-file': 'input_mcp_delete_files_share_file',
    'delete-files stray-file': 'input_mcp_delete_files_stray_file',
    'delete-files verified': 'input_mcp_delete_files_verified',
    'encrypt-file': 'input_mcp_encrypt_file',
    'export-config': 'input_export_data',
    'import-config': 'input_import_data',
    'kill-session': 'input_mcp_kill_session',
    'list-files backup-sets': 'input_mcp_list_files_backup_sets',
    'list-files folder': 'input_mcp_list_files_folder',
    'list-files prune-plan': 'input_mcp_list_files_prune_plan',
    'list-files share-folder': 'input_mcp_list_files_share_folder',
    'list-objects databases': 'input_mcp_list_objects_databases',
    'list-objects jobs': 'input_mcp_list_objects_jobs',
    'list-objects schemas': 'input_mcp_list_objects_schemas',
    'list-targets': 'input_listing',
    'manage-app-command set': 'input_mcp_manage_app_command_set',
    'manage-config encrypt-secrets': 'input_mcp_manage_config_encrypt_secrets',
    'manage-config lift-example': 'input_mcp_manage_config_lift_example',
    'manage-config remove-entry': 'input_mcp_manage_config_remove_entry',
    'manage-config standardize-names': 'input_mcp_manage_config_standardize_names',
    'manage-config upgrade': 'input_mcp_manage_config_upgrade',
    'manage-credential add-host-login': 'input_mcp_manage_credential_add_host_login',
    'manage-credential add-share-login': 'input_mcp_manage_credential_add_share_login',
    'manage-credential remove': 'input_mcp_manage_credential_remove',
    'manage-credential rotate-password': 'input_mcp_manage_credential_rotate_password',
    'manage-credential seal-ssh-key': 'input_mcp_manage_credential_seal_ssh_key',
    'manage-host install-updates': 'input_mcp_manage_host_install_updates',
    'manage-host restart-host': 'input_mcp_manage_host_restart_host',
    'manage-host restart-service': 'input_mcp_manage_host_restart_service',
    'manage-host start-service': 'input_mcp_manage_host_start_service',
    'manage-host stop-service': 'input_mcp_manage_host_stop_service',
    'manage-instance add': 'input_mcp_manage_instance_add',
    'manage-instance remove': 'input_mcp_manage_instance_remove',
    'manage-instance remove-from-report': 'input_mcp_manage_instance_remove_from_report',
    'manage-instance set-active': 'input_mcp_manage_instance_set_active',
    'manage-job disable': 'input_mcp_manage_job_disable',
    'manage-job start': 'input_mcp_manage_job_start',
    'manage-lab-database create': 'input_mcp_manage_lab_database_create',
    'manage-lab-database move': 'input_mcp_manage_lab_database_move',
    'manage-metric set-env': 'input_mcp_manage_metric_set_env',
    'manage-metric set-severity': 'input_mcp_manage_metric_set_severity',
    'manage-metric switch': 'input_mcp_manage_metric_switch',
    'manage-sql-task add-command': 'input_mcp_manage_sql_task_add_command',
    'manage-sql-task add-target': 'input_mcp_manage_sql_task_add_target',
    'manage-staging finish': 'input_mcp_manage_staging_finish',
    'manage-staging prepare': 'input_mcp_manage_staging_prepare',
    'read-config-reference': 'input_describe_object',
    'read-file content': 'input_mcp_read_file_content',
    'read-file sha256': 'input_mcp_read_file_sha256',
    'read-guide': 'input_listing',
    'read-host facts': 'input_mcp_read_host_facts',
    'read-host ports': 'input_mcp_read_host_ports',
    'read-instance blocking': 'input_mcp_read_instance_blocking',
    'read-instance deadlocks': 'input_mcp_read_instance_deadlocks',
    'read-instance errorlog': 'input_mcp_read_instance_errorlog',
    'read-instance requests': 'input_mcp_read_instance_requests',
    'read-instance status': 'input_mcp_read_instance_status',
    'read-instance top-queries': 'input_mcp_read_instance_top_queries',
    'read-instance transactions': 'input_mcp_read_instance_transactions',
    'read-instance waits': 'input_mcp_read_instance_waits',
    'read-node key': 'input_mcp_read_node_key',
    'read-node status': 'input_mcp_read_node_status',
    'read-object source': 'input_mcp_read_object_source',
    'read-object table': 'input_mcp_read_object_table',
    'read-query-plan': 'input_mcp_read_query_plan',
    'read-store query': 'input_mcp_read_store_query',
    'read-store schema': 'input_mcp_read_store_schema',
    'request-key': 'input_key_request',
    'run-backup start': 'input_mcp_run_backup_start',
    'run-backup stop': 'input_mcp_run_backup_stop',
    'run-cmd': 'input_mcp_run_cmd',
    'run-restore entry': 'input_mcp_run_restore_entry',
    'run-select': 'input_mcp_run_select',
    'run-sql-script': 'input_mcp_run_sql_script',
    'run-sql-write': 'input_mcp_run_sql_write',
    'send-file archive': 'input_mcp_copy_archive',
    'send-file file': 'input_mcp_copy_one_file',
    'shrink-log': 'input_mcp_shrink_log',
}
MCP_ANSWERS: dict[str, tuple[str, ...]] = {
    'apply-patch': ('output_mcp_apply_patch',),
    'build-inventory-summary': ('output_mcp_build_inventory_summary',),
    'build-showcase': ('output_mcp_build_showcase',),
    'check-config credentials': ('output_mcp_check_config_credentials', 'output_mcp_printed_text'),
    'check-config identifiers': ('output_mcp_check_config_identifiers',),
    'check-config objects': ('output_mcp_check_config_objects', 'output_mcp_printed_text'),
    'check-config references': ('output_mcp_check_config_references', 'output_mcp_printed_text'),
    'check-config secret-literals': ('output_mcp_check_config_secret_literals',),
    'check-config secrets': ('output_mcp_check_config_secrets',),
    'check-instance compare-databases': ('output_mcp_check_instance_compare_databases',),
    'check-instance metadata': ('output_mcp_check_instance_metadata',),
    'check-instance patch-build': ('output_mcp_check_instance_patch_build',),
    'check-instance patch-precheck': ('output_mcp_check_instance_patch_precheck',),
    'check-instance restore': ('output_mcp_check_instance_restore',),
    'copy-files direct': ('output_mcp_copy_files_direct',),
    'copy-files relay': ('output_mcp_copy_files_relay',),
    'copy-instance-metadata export': ('output_mcp_copy_instance_metadata_export',),
    'copy-instance-metadata replay': ('output_mcp_copy_instance_metadata_replay',),
    'copy-schema': ('output_mcp_copy_schema',),
    'create-tool-root': ('output_mcp_create_tool_root', 'output_mcp_printed_text'),
    'delete-files empty-folders': ('output_mcp_delete_files_empty_folders',),
    'delete-files share-file': ('output_mcp_delete_files_share_file',),
    'delete-files stray-file': ('output_mcp_delete_files_stray_file',),
    'delete-files verified': ('output_mcp_delete_files_verified',),
    'encrypt-file': ('output_mcp_encrypt_file',),
    'export-config': ('output_mcp_export_config', 'output_mcp_printed_text'),
    'import-config': ('output_mcp_import_config', 'output_mcp_printed_text'),
    'kill-session': ('output_mcp_kill_session',),
    'list-files backup-sets': ('output_mcp_list_files_backup_sets',),
    'list-files folder': ('output_mcp_list_files_folder',),
    'list-files prune-plan': ('output_mcp_list_files_prune_plan',),
    'list-files share-folder': ('output_mcp_list_files_share_folder',),
    'list-objects databases': ('output_mcp_list_objects_databases',),
    'list-objects jobs': ('output_mcp_list_objects_jobs',),
    'list-objects schemas': ('output_mcp_list_objects_schemas',),
    'list-targets': ('output_mcp_list_targets', 'output_mcp_printed_text'),
    'manage-app-command set': ('output_mcp_manage_app_command_set',),
    'manage-config encrypt-secrets': ('output_mcp_manage_config_encrypt_secrets', 'output_mcp_printed_text'),
    'manage-config lift-example': ('output_mcp_manage_config_lift_example',),
    'manage-config remove-entry': ('output_mcp_manage_config_remove_entry',),
    'manage-config standardize-names': ('output_mcp_manage_config_standardize_names',),
    'manage-config upgrade': ('output_mcp_manage_config_upgrade',),
    'manage-credential add-host-login': ('output_mcp_manage_credential_add_host_login',),
    'manage-credential add-share-login': ('output_mcp_manage_credential_add_share_login',),
    'manage-credential remove': ('output_mcp_manage_credential_remove',),
    'manage-credential rotate-password': ('output_mcp_manage_credential_rotate_password',),
    'manage-credential seal-ssh-key': ('output_mcp_manage_credential_seal_ssh_key',),
    'manage-host install-updates': ('output_mcp_manage_host_install_updates',),
    'manage-host restart-host': ('output_mcp_manage_host_restart_host',),
    'manage-host restart-service': ('output_mcp_manage_host_service',),
    'manage-host start-service': ('output_mcp_manage_host_service',),
    'manage-host stop-service': ('output_mcp_manage_host_service',),
    'manage-instance add': ('output_mcp_manage_instance_add',),
    'manage-instance remove': ('output_mcp_manage_instance_remove',),
    'manage-instance remove-from-report': ('output_mcp_manage_instance_remove_from_report',),
    'manage-instance set-active': ('output_mcp_manage_instance_set_active',),
    'manage-job disable': ('output_mcp_manage_job_disable',),
    'manage-job start': ('output_mcp_manage_job_start',),
    'manage-lab-database create': ('output_mcp_manage_lab_database_create',),
    'manage-lab-database move': ('output_mcp_manage_lab_database_move',),
    'manage-metric set-env': ('output_mcp_manage_metric_set_env',),
    'manage-metric set-severity': ('output_mcp_manage_metric_set_severity',),
    'manage-metric switch': ('output_mcp_manage_metric_switch',),
    'manage-sql-task add-command': ('output_mcp_manage_sql_task_add_command',),
    'manage-sql-task add-target': ('output_mcp_manage_sql_task_add_target',),
    'manage-staging finish': ('output_mcp_manage_staging_finish',),
    'manage-staging prepare': ('output_mcp_manage_staging_prepare',),
    'read-config-reference': ('output_mcp_read_config_reference',),
    'read-file content': ('output_mcp_read_file_content',),
    'read-file sha256': ('output_mcp_read_file_sha256',),
    'read-guide': ('output_mcp_read_guide', 'output_mcp_printed_text'),
    'read-host facts': ('output_mcp_read_host_facts',),
    'read-host ports': ('output_mcp_read_host_ports',),
    'read-instance blocking': ('output_mcp_read_instance_activity',),
    'read-instance deadlocks': ('output_mcp_read_instance_activity',),
    'read-instance errorlog': ('output_mcp_read_instance_activity',),
    'read-instance requests': ('output_mcp_read_instance_activity',),
    'read-instance status': ('output_mcp_read_instance_status',),
    'read-instance top-queries': ('output_mcp_read_instance_activity',),
    'read-instance transactions': ('output_mcp_read_instance_transactions',),
    'read-instance waits': ('output_mcp_read_instance_activity',),
    'read-node key': ('output_mcp_read_node_key',),
    'read-node status': ('output_mcp_read_node_status', 'output_mcp_printed_text'),
    'read-object source': ('output_mcp_read_object_source',),
    'read-object table': ('output_mcp_read_object_table',),
    'read-query-plan': ('output_mcp_read_query_plan',),
    'read-store query': ('output_mcp_read_store_query',),
    'read-store schema': ('output_mcp_read_store_schema',),
    'request-key': ('output_mcp_request_key',),
    'run-backup start': ('output_mcp_run_backup_start',),
    'run-backup stop': ('output_mcp_run_backup_stop',),
    'run-cmd': ('output_mcp_run_cmd', 'output_mcp_printed_text'),
    'run-restore entry': ('output_mcp_run_restore_entry_plan', 'output_mcp_run_restore_entry_started'),
    'run-select': ('output_mcp_run_select', 'output_mcp_run_select_rendered'),
    'run-sql-script': ('output_mcp_run_sql_script',),
    'run-sql-write': ('output_mcp_run_sql_write', 'output_mcp_run_sql_write_rendered'),
    'send-file archive': ('output_mcp_send_file_archive',),
    'send-file file': ('output_mcp_send_file_file',),
    'shrink-log': ('output_mcp_shrink_log',),
}

MODELS: Mapping[str, type[Declared]] = Models(_FACTORIES, globals())
