"""Every ``common.cli`` request and answer as a ``TypedDict`` - GENERATED, do not edit.

Rendered from ``shared_config_objects.json`` by ``dbabrain.lib.request_types.render`` and held to it by
``tests/control/test_cli_types_match_the_reference.py``. Change the reference, then write this file again
with ``python -m dbabrain.control.cli request-types --write``.

``<Command>Request`` is a command's request (an ``input_*`` entry), ``<Command>Answer`` what it
answers under ``data`` (an ``output_*`` entry). Every key is optional unless the reference says the
field is required; a field the reference says may be null is ``... | None``.
"""

from __future__ import annotations

from typing import Any, Required, TypedDict



#: A gated operation's report: every gate, what blocked it, and the facts it decided from. (authorize, host-facts, host-service, host-restart, host-updates, shrink-log, kill-spid, start-job, disable-job, sqlserver-precheck, sqlserver-apply-cu, sqlserver-verify-build, sqlserver-export-instance, sqlserver-replay-instance, sqlserver-verify-instance)
GateReportAnswer = TypedDict('GateReportAnswer', {
    'ok': bool | None,
    'operation': str | None,
    'target': str | None,
    'run_id': str | None,
    'started_at': str | None,
    'status': str | None,
    'counts': dict[str, Any] | None,
    'overrides': list[Any] | None,
    'blockers': list[Any] | None,
    'gates': list[Any] | None,
    'facts': dict[str, Any] | None,
    'evidence_file': str | None,
    'local_elapsed_minutes': float | None,
}, total=False)


#: What the terminal answered, or that there was nobody to ask. (ask)
AskAnswer = TypedDict('AskAnswer', {
    'interactive': bool | None,
    'answer': str | None,
    'source': str | None,
}, total=False)


#: One gate of a gated operation.
GateAnswer = TypedDict('GateAnswer', {
    'name': str | None,
    'status': str | None,
    'detail': str | None,
    'blocking': bool | None,
    'override': str | None,
    'data': dict[str, Any] | None,
}, total=False)


#: One file fetched from or sent to a host. (fetch-file, send-file)
FileCopyAnswer = TypedDict('FileCopyAnswer', {
    'ok': bool | None,
    'direction': str | None,
    'status': str | None,
    'server_id': str | None,
    'host': str | None,
    'remote_path': str | None,
    'local_path': str | None,
    'size_bytes': int | None,
    'duration_ms': int | None,
    'replace_mode': str | None,
}, total=False)


#: An archive packed on a host (or here) from named files. (pack-files)
FilePackAnswer = TypedDict('FilePackAnswer', {
    'ok': bool | None,
    'packed_on': str | None,
    'server_id': str | None,
    'archive_path': str | None,
    'format': str | None,
    'size_bytes': int | None,
    'sha256': str | None,
    'file_count': int | None,
    'files': list[Any] | None,
    'duration_ms': int | None,
}, total=False)


#: One file moved from one host to another through this node. (relay-file)
FileRelayAnswer = TypedDict('FileRelayAnswer', {
    'ok': bool | None,
    'direction': str | None,
    'status': str | None,
    'source': dict[str, Any] | None,
    'destination': dict[str, Any] | None,
    'size_bytes': int | None,
    'sha256': str | None,
    'verified': bool | None,
    'duration_ms': int | None,
    'replace_mode': str | None,
}, total=False)


#: A backup folder packed into one archive on its host. (pack-backup)
BackupPackAnswer = TypedDict('BackupPackAnswer', {
    'archive_path': str | None,
    'format': str | None,
    'sha256': str | None,
    'size_bytes': int | None,
    'file_count': int | None,
    'folder': str | None,
}, total=False)


#: One file pulled from or pushed to a host, with its checksum. (pull-file, push-file)
FilePullPushAnswer = TypedDict('FilePullPushAnswer', {
    'remote_path': str | None,
    'local_path': str | None,
    'sha256': str | None,
    'size_bytes': int | None,
    'verified': bool | None,
}, total=False)


#: A build of dbabrain, measured: the dbabrain-build/1 digest of its package's files. (build-digest)
BuildDigestAnswer = TypedDict('BuildDigestAnswer', {
    'digest': str | None,
    'version': str | None,
    'file_count': int | None,
    'package_dir': str | None,
    'files': list[Any] | None,
}, total=False)


#: One sha256 per file, taken where the file is; the files that were not there, and the ones opened whose bytes could not be read. (file-checksum)
FileChecksumAnswer = TypedDict('FileChecksumAnswer', {
    'algorithm': str | None,
    'host': str | None,
    'files': list[Any],
    'missing': list[str] | None,
    'unreadable': list[Any],
    'file_count': int | None,
    'bytes_total': int | None,
    'folder': str | None,
    'host_folder': str | None,
    'folder_found': bool | None,
    'listed': int | None,
    'truncated': bool | None,
}, total=False)


#: One line per file copied or not, with the bytes that arrived. (copy-files)
CopyFilesAnswer = TypedDict('CopyFilesAnswer', {
    'source_kind': str | None,
    'files': list[Any],
    'copied': int | None,
    'failed': int | None,
    'bytes_copied': int | None,
    'transfer': str | None,
    'encrypted': bool | None,
}, total=False)


#: What one backup stop ended on the host, and what is left. (backup-stop)
BackupStopAnswer = TypedDict('BackupStopAnswer', {
    'run_tag': str | None,
    'db_type': str | None,
    'host': str | None,
    'platform': str | None,
    'pid': int | None,
    'pid_file': str | None,
    'process_alive': bool | None,
    'killed': list[int] | None,
    'sessions_killed': list[Any],
    'sessions_left': list[Any],
    'stopped': bool | None,
    'exit_code': int | None,
    'duration_ms': int | None,
    'error': str | None,
    'problems': list[str],
}, total=False)


#: The backup files a directory holds, one row each. (list-backup-files)
BackupFileListAnswer = TypedDict('BackupFileListAnswer', {
    'files': list[Any],
    'counts': dict[str, Any] | None,
    'newest_finished_at': str | None,
    'unreadable': list[Any] | None,
}, total=False)


#: One file a backup run wrote, read from its script's FILE line (lib.integrity.parse_file_lines).
BackupFileAnswer = TypedDict('BackupFileAnswer', {
    'path': Required[str],
    'file_name': Required[str],
    'file_folder': Required[str],
    'database_name': Required[str],
    'host_path': Required[str],
    'container_name': Required[str],
    'file_type': Required[str],
    'size_bytes': Required[int | None],
    'sha256': Required[str | None],
    'engine_verify': Required[str],
    'engine_verify_text': Required[str],
    'encrypted': Required[bool | None],
    'backup_started_at': Required[str | None],
    'mtime_utc': str | None,
    'chain_first': str,
    'chain_last': str,
    'chain_checkpoint': str,
    'chain_base': str,
    'chain_diff_base': str,
    'chain_timeline': str,
    'chain_sequence_first': str,
    'chain_sequence_last': str,
}, total=False)


#: Which backup files a retention rule keeps and which it would delete. (prune-backup-files)
BackupPruneAnswer = TypedDict('BackupPruneAnswer', {
    'mode': str | None,
    'retention_days': int | None,
    'retention_seconds': int | None,
    'window': str | None,
    'cutoff': str | None,
    'keep': list[Any] | None,
    'obsolete': list[Any] | None,
    'obsolete_paths': list[str] | None,
    'counts': dict[str, Any] | None,
    'total': int | None,
    'reclaimable_bytes': int | None,
    'sizes_known': bool | None,
    'windows': dict[str, Any] | None,
    'level_cutoffs': dict[str, Any] | None,
    'deleted': dict[str, Any] | None,
    'refused': str | None,
}, total=False)


#: The one stray file a forced delete removed, with the bytes and sha256 the host measured. (delete-file)
FileDeleteAnswer = TypedDict('FileDeleteAnswer', {
    'file': dict[str, Any] | None,
    'deleted': bool | None,
    'dry_run': bool | None,
    'forced': bool | None,
}, total=False)


#: The one folder: how many entries it held, and whether it is gone. (delete-empty-folder)
FolderDeleteEmptyAnswer = TypedDict('FolderDeleteEmptyAnswer', {
    'folder': dict[str, Any] | None,
    'deleted': bool | None,
    'dry_run': bool | None,
}, total=False)


#: Each folder's row (as delete-empty-folder answers it) and the count of each outcome. (delete-empty-folders)
FoldersDeleteEmptyAnswer = TypedDict('FoldersDeleteEmptyAnswer', {
    'folders': list[Any] | None,
    'deleted': int | None,
    'not_found': int | None,
    'skipped': int | None,
    'not_attempted': int | None,
    'complete': bool | None,
    'stopped_at': dict[str, Any] | None,
    'dry_run': bool | None,
}, total=False)


#: The file's bytes as the host stated them, proven on arrival. (read-file)
ReadFileAnswer = TypedDict('ReadFileAnswer', {
    'path': str | None,
    'file_name': str | None,
    'size_bytes': int | None,
    'sha256': str | None,
    'base64': str | None,
}, total=False)


#: Every entry under a folder - kind, bytes, time - without hashing (0.37.0). (list-files)
ListFilesRequest = TypedDict('ListFilesRequest', {
    'host': dict[str, Any] | None,
    'folder': Required[str],
    'max_files': int | None,
    'timeout_seconds': Required[int],
    'with_folders': bool | None,
}, total=False)


#: The folder's entries, each with its kind, bytes and time. (list-files)
ListFilesAnswer = TypedDict('ListFilesAnswer', {
    'folder': str | None,
    'folder_found': bool | None,
    'files': list[Any],
    'listed': int | None,
    'truncated': bool | None,
    'folders': list[Any] | None,
}, total=False)


#: The plain file and the .age file, each measured. (encrypt-file)
FileEncryptAnswer = TypedDict('FileEncryptAnswer', {
    'path': str | None,
    'encrypted_path': str | None,
    'size_bytes': int | None,
    'sha256': str | None,
    'encrypted_size_bytes': int | None,
    'encrypted_sha256': str | None,
    'key_id': int | None,
    'age_version': str | None,
}, total=False)


#: The .age file proven against both sets of facts. (verify-encrypted-file)
FileVerifyEncryptedAnswer = TypedDict('FileVerifyEncryptedAnswer', {
    'path': str | None,
    'size_bytes': int | None,
    'sha256': str | None,
    'plain_size_bytes': int | None,
    'plain_sha256': str | None,
    'proven': bool | None,
}, total=False)


#: The file restored, each set of facts proven. (fetch-decrypted-file)
FileFetchDecryptedAnswer = TypedDict('FileFetchDecryptedAnswer', {
    'path': str | None,
    'target_path': str | None,
    'file_name': str | None,
    'size_bytes': int | None,
    'sha256': str | None,
    'plain_size_bytes': int | None,
    'plain_sha256': str | None,
    'transfer': str | None,
    'restored': bool | None,
}, total=False)


#: The .age file and the decrypted file's facts, held to the request. (decrypt-on-host)
FileDecryptOnHostAnswer = TypedDict('FileDecryptOnHostAnswer', {
    'path': str | None,
    'target_path': str | None,
    'file_name': str | None,
    'size_bytes': int | None,
    'sha256': str | None,
    'plain_size_bytes': int | None,
    'plain_sha256': str | None,
    'restored': bool | None,
    'already_there': bool | None,
}, total=False)


#: The one file: what was stated, what the host found, and whether it is gone. (delete-verified-file)
FileDeleteVerifiedAnswer = TypedDict('FileDeleteVerifiedAnswer', {
    'file': dict[str, Any] | None,
    'deleted': bool | None,
    'dry_run': bool | None,
}, total=False)


#: Each file's row (as delete-verified-file answers it) and the count of each outcome. (delete-verified-files)
FilesDeleteVerifiedAnswer = TypedDict('FilesDeleteVerifiedAnswer', {
    'files': list[Any] | None,
    'deleted': int | None,
    'not_found': int | None,
    'skipped': int | None,
    'not_attempted': int | None,
    'complete': bool | None,
    'stopped_at': dict[str, Any] | None,
    'dry_run': bool | None,
}, total=False)


#: The databases on one instance. (list-databases)
DatabaseListAnswer = TypedDict('DatabaseListAnswer', {
    'server_id': str | None,
    'db_type': str | None,
    'ip': str | None,
    'port': int | None,
    'credential_name': str | None,
    'username': str | None,
    'databases': list[Any] | None,
    'count': int | None,
    'system_hidden': int | None,
    'container_type': str | None,
    'note': str | None,
}, total=False)


#: The schemas in one database. (list-schemas)
SchemaListAnswer = TypedDict('SchemaListAnswer', {
    'server_id': str | None,
    'db_type': str | None,
    'database_name': str | None,
    'credential_name': str | None,
    'username': str | None,
    'schemas': list[Any] | None,
    'count': int | None,
    'system_hidden': int | None,
    'note': str | None,
}, total=False)


#: One database object or the server's activity read: a table, a definition, what runs now, a plan. (table-info, object-source, db-activity, query-plan)
DbInspectRequest = TypedDict('DbInspectRequest', {
    'target': str | None,
    'server_id': str | None,
    'credential_name': str | None,
    'sql_access': dict[str, Any] | None,
    'database_name': str | None,
    'object': str | None,
    'view': str | None,
    'sql_text': str | None,
    'max_rows': int | None,
    'log_number': int | None,
    'search': str | None,
    'timeout_seconds': int | None,
    'connection': dict[str, Any] | None,
    'secrets': dict[str, Any] | None,
}, total=False)


#: One table's columns, indexes, rows and size. (table-info)
TableInfoAnswer = TypedDict('TableInfoAnswer', {
    'server_id': str | None,
    'db_type': str | None,
    'database_name': str | None,
    'credential_name': str | None,
    'username': str | None,
    'object': str | None,
    'columns': list[Any] | None,
    'indexes': list[Any] | None,
    'column_count': int | None,
    'index_count': int | None,
    'row_count': int | None,
    'reserved_mb': float | None,
}, total=False)


#: The text of one procedure, function, view or trigger. (object-source)
ObjectSourceAnswer = TypedDict('ObjectSourceAnswer', {
    'server_id': str | None,
    'db_type': str | None,
    'database_name': str | None,
    'credential_name': str | None,
    'username': str | None,
    'object': str | None,
    'objects': list[Any] | None,
    'count': int | None,
}, total=False)


#: What the server is doing now, one view of it. (db-activity)
DbActivityAnswer = TypedDict('DbActivityAnswer', {
    'server_id': str | None,
    'db_type': str | None,
    'database_name': str | None,
    'credential_name': str | None,
    'username': str | None,
    'view': str | None,
    'rows': list[Any] | None,
    'count': int | None,
    'log_number': int | None,
    'search': str | None,
    'note': str | None,
}, total=False)


#: The estimated plan of one statement, compiled and never run. (query-plan)
QueryPlanAnswer = TypedDict('QueryPlanAnswer', {
    'server_id': str | None,
    'db_type': str | None,
    'database_name': str | None,
    'credential_name': str | None,
    'username': str | None,
    'format': str | None,
    'plan': str | None,
    'plan_truncated': bool | None,
    'estimated_cost': float | None,
    'estimated_rows': float | None,
    'top_operators': list[Any] | None,
    'missing_indexes': list[Any] | None,
}, total=False)


#: The scheduled jobs on one instance. (list-jobs)
JobListAnswer = TypedDict('JobListAnswer', {
    'server_id': str | None,
    'db_type': str | None,
    'ip': str | None,
    'credential_name': str | None,
    'jobs': list[Any] | None,
    'count': int | None,
    'enabled_count': int | None,
    'disabled_hidden': int | None,
    'note': str | None,
}, total=False)


#: A spreadsheet loaded into a new table. (create-table-from-xlsx)
TableLoadAnswer = TypedDict('TableLoadAnswer', {
    'server_id': str | None,
    'db_type': str | None,
    'database_name': str | None,
    'schema': str | None,
    'table_name': str | None,
    'qualified_name': str | None,
    'credential_name': str | None,
    'username': str | None,
    'columns': list[Any] | None,
    'column_count': int | None,
    'column_type': str | None,
    'created': bool | None,
    'dropped_existing': bool | None,
    'rows_in_sheet': int | None,
    'rows_inserted': int | None,
    'sheet_truncated': bool | None,
    'source_format': str | None,
    'source_delimiter': str | None,
    'source_encoding': str | None,
    'ddl_transactional': bool | None,
    'duration_ms': int | None,
}, total=False)


#: What a config object's fields mean. (describe-object)
DescribeObjectAnswer = TypedDict('DescribeObjectAnswer', {
    'objects': list[Any] | None,
    'reference': str | None,
    'object': dict[str, Any] | None,
    'field': dict[str, Any] | None,
}, total=False)


#: Whether a schedule would run now, and why not. (due-check)
DueCheckAnswer = TypedDict('DueCheckAnswer', {
    'due': bool | None,
    'reason': str | None,
    'last_run': str | None,
    'next_due_at': str | None,
}, total=False)


#: This node's data/ held to the reference. (check-objects)
CheckObjectsAnswer = TypedDict('CheckObjectsAnswer', {
    'data_dir': str | None,
    'records_walked': int | None,
    'objects_checked': int | None,
    'violations': list[Any] | None,
    'notices': list[Any] | None,
    'deprecated': list[Any] | None,
    'unlisted': list[Any] | None,
    'files_missing': list[Any] | None,
    'ok': bool | None,
}, total=False)


#: Every pointer from one config file into another, and the ones that land nowhere. (check-references)
CheckReferencesAnswer = TypedDict('CheckReferencesAnswer', {
    'data_dir': str | None,
    'pointers_checked': int | None,
    'dangling': list[Any] | None,
    'inactive': list[Any] | None,
    'not_configured': list[Any] | None,
    'unreadable': list[Any] | None,
    'ok': bool | None,
}, total=False)


#: Config files moved to this version's shapes. (standardize-field-names, upgrade-config)
ConfigMigrationAnswer = TypedDict('ConfigMigrationAnswer', {
    'dry_run': bool | None,
    'data_dir': str | None,
    'files': list[Any] | None,
    'steps': list[Any] | None,
    'records_changed': int | None,
    'conflicts': int | None,
    'backup_dir': str | None,
    'backed_up': list[Any] | None,
    'check_objects': dict[str, Any] | None,
    'check_references': dict[str, Any] | None,
}, total=False)


#: Whether a PostgreSQL cluster has left recovery, as the server answered it (2.2).
PostgresqlRecoveryAnswer = TypedDict('PostgresqlRecoveryAnswer', {
    'in_recovery': Required[bool],
    'replay_paused': Required[bool],
    'databases': Required[int],
    'server_warning': str | None,
}, total=False)


#: A Docker container's state as docker inspect answers it (2.2).
ContainerStateAnswer = TypedDict('ContainerStateAnswer', {
    'status': Required[str],
    'restart_count': Required[int],
}, total=False)


#: An Oracle instance as v$instance says it is, after a restore step (2.2).
OracleInstanceStateAnswer = TypedDict('OracleInstanceStateAnswer', {
    'instance_name': Required[str],
    'status': Required[str],
}, total=False)


#: An Oracle database as v$database says it is, after a restore step (2.2); none in NOMOUNT.
OracleDatabaseStateAnswer = TypedDict('OracleDatabaseStateAnswer', {
    'name': Required[str],
    'open_mode': Required[str],
    'database_role': Required[str],
    'dbid': Required[int],
}, total=False)


#: The SCN the newest archived-log backup under a folder reaches, as the source database answers it (2.2).
OracleNewestLogScnAnswer = TypedDict('OracleNewestLogScnAnswer', {
    'next_change': Required[int | None],
}, total=False)


#: One restore step on one engine: what it applied, or would. (restore-full, restore-diff, restore-log)
RestoreStepAnswer = TypedDict('RestoreStepAnswer', {
    'db_type': str | None,
    'level': str | None,
    'applied': list[Any] | None,
    'ran': list[Any] | None,
    'via': str | None,
    'exit_code': int | None,
    'stdout': str | None,
    'stderr': str | None,
    'timed_out': bool | None,
    'duration_ms': int | None,
    'dry_run': bool | None,
    'statements': list[Any] | None,
    'recovered': bool | None,
    'stopat': str | None,
    'mode': str | None,
    'steps': list[Any] | None,
    'scripts': dict[str, Any] | None,
    'cataloged': list[Any] | None,
    'backup_location': str | None,
    'note': str | None,
    'action': str | None,
    'command': str | None,
    'container': str | None,
    'data_dir': str | None,
    'wrote': str | None,
    'plan': dict[str, Any] | None,
    'recovery': dict[str, Any] | None,
    'recovery_target_time': str | None,
    'staged_into_container': list[str] | None,
    'target_held': dict[str, Any] | None,
    'pdb': str | None,
    'schemas': dict[str, Any] | None,
    'imp_verdict': str | None,
    'warnings': dict[str, Any] | None,
    'first_warnings': list[Any] | None,
    'tables': int | None,
    'rows': int | None,
    'invalid_objects': int | None,
    'objects': int | None,
    'replaced': list[Any] | None,
    'left': str | None,
    'port': int | None,
    'read_from_host': list[str] | None,
    'wal_copy': str | None,
}, total=False)


#: A backup-encryption certificate imported onto the target (SQL Server), or the source's TDE keystore placed and opened (Oracle). (restore-key)
RestoreKeyAnswer = TypedDict('RestoreKeyAnswer', {
    'certificate_name': str | None,
    'thumbprint': str | None,
    'imported': bool | None,
    'statements': list[Any] | None,
    'dry_run': bool | None,
    'ok': bool | None,
    'db_type': str | None,
    'keystore_dir': str | None,
    'wallet_root': str | None,
    'keystore_location': str | None,
    'copied': list[Any] | None,
    'already_there': list[Any] | None,
    'pending_restart': bool | None,
    'restarted': bool | None,
    'status': str | None,
    'wallet_type': str | None,
    'wallets': list[Any] | None,
    'key_ids': list[Any] | None,
    'notes': list[Any] | None,
}, total=False)


#: Server-level metadata replayed after a restore. (restore-metadata)
RestoreMetadataAnswer = TypedDict('RestoreMetadataAnswer', {
    'ok': bool | None,
    'files': list[Any] | None,
    'applied': list[Any] | None,
    'dry_run': bool | None,
}, total=False)


#: Whether the restored databases open, one row each. (verify-restore)
VerifyRestoreAnswer = TypedDict('VerifyRestoreAnswer', {
    'ok': bool | None,
    'databases': list[Any] | None,
    'checked': int | None,
    'failed': int | None,
}, total=False)


#: One backup a list-backup-files answer names (common.backupfiles.row).
BackupFileListingAnswer = TypedDict('BackupFileListingAnswer', {
    'path': Required[str],
    'kind': Required[str],
    'database_name': Required[str | None],
    'size_bytes': Required[int | None],
    'finished_at': Required[str | None],
    'age_seconds': Required[int | None],
    'first_lsn': str | None,
    'last_lsn': str | None,
    'checkpoint_lsn': str | None,
    'differential_base_lsn': str | None,
    'finished_at_utc': str | None,
    'start_wal': str | None,
    'wal_segments': list[str],
}, total=False)


#: One engine session a backup stop ended or found still open.
BackupStopSessionAnswer = TypedDict('BackupStopSessionAnswer', {
    'session_id': Required[int],
    'database': Required[str],
}, total=False)


#: One file a copy-files answer names, copied and proven or not.
CopiedFileAnswer = TypedDict('CopiedFileAnswer', {
    'source': Required[str],
    'target': Required[str],
    'file_name': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
    'ok': Required[bool],
    'bytes_copied': Required[int],
    'sha256_streamed': Required[str | None],
    'error': Required[str],
    'exists': bool,
    'warning': str,
    'encrypted_path': str,
    'encrypted_size_bytes': int,
    'encrypted_sha256': str,
    'key_id': int,
    'age_version': str,
}, total=False)


#: One file a file-checksum answer names - hashed, or opened and not readable.
HashedFileAnswer = TypedDict('HashedFileAnswer', {
    'path': Required[str],
    'sha256': Required[str | None],
    'size_bytes': Required[int | None],
    'mtime_utc': Required[str | None],
    'reason': str,
}, total=False)


#: One entry a list-files answer names.
ListedFileAnswer = TypedDict('ListedFileAnswer', {
    'path': Required[str],
    'type': Required[str],
    'size_bytes': Required[int],
    'mtime_utc': Required[str | None],
}, total=False)


#: Where SQL Server says a restored database was restored to (msdb.restorehistory).
RestoredToAnswer = TypedDict('RestoredToAnswer', {
    'stop_at': Required[str | None],
    'last_backup_finished': Required[str | None],
    'last_backup_finished_utc': Required[str | None],
    'last_backup_type': Required[str | None],
    'restored_at': Required[str | None],
}, total=False)


#: An Oracle instance and its database as they answered (lib.oracle_state.read).
OracleStateAnswer = TypedDict('OracleStateAnswer', {
    'instance': Required[dict[str, Any] | None],
    'database': Required[dict[str, Any] | None],
}, total=False)


#: One database a verify-restore answer judged.
VerifiedDatabaseAnswer = TypedDict('VerifiedDatabaseAnswer', {
    'database_name': Required[str],
    'ok': Required[bool],
    'state': Required[str | None],
    'detail': Required[str],
    'recovery_model': str | None,
    'restored_to': dict[str, Any] | None,
    'recovery': dict[str, Any] | None,
    'oracle_state': dict[str, Any],
}, total=False)


#: One command a restore step ran - or, in a dry run, would run.
RestoreStepRunAnswer = TypedDict('RestoreStepRunAnswer', {
    'step': Required[str],
    'exit_code': int | None,
    'output_tail': str,
    'state': dict[str, Any] | None,
}, total=False)


#: What a restore's target held before it was replaced, as the step read it (common.restorestep.target_holds.answer).
TargetHeldAnswer = TypedDict('TargetHeldAnswer', {
    'read': Required[bool],
    'empty': Required[bool],
    'what': Required[str],
    'replaced': Required[bool],
}, total=False)


#: A file past its window that the catalog does not know - kept, by name (backup_restore.verified_cleanup.delete_files).
CleanupKeptAnswer = TypedDict('CleanupKeptAnswer', {
    'path': Required[str],
    'reason': Required[str],
}, total=False)


#: An item past its window whose deletion was not proven (backup_restore.verified_cleanup).
CleanupNotDeletedAnswer = TypedDict('CleanupNotDeletedAnswer', {
    'path': Required[str],
    'status': Required[str],
    'reason': str,
}, total=False)


#: What a restore's staging cleanup did: whether it ran, how many staged files past retention it removed, what it kept and why (backup_restore.restore_script.prune_staged_backups).
StagingPruneAnswer = TypedDict('StagingPruneAnswer', {
    'ran': Required[bool],
    'reason': str,
    'pruned': Required[int],
    'retention_seconds': Required[int],
    'folders_removed': int,
    'kept_unknown': list[Any],
    'not_deleted': list[Any],
    'error': str,
}, total=False)


#: A file deleted by hand with force: what was removed (backup_restore.verified_cleanup).
CleanupForcedAnswer = TypedDict('CleanupForcedAnswer', {
    'path': Required[str],
    'size_bytes': Required[int | None],
    'sha256': Required[str | None],
}, total=False)


#: What a verified cleanup did with the paths it was given: each deleted, gone already, would be deleted, not deleted, kept or forced (backup_restore.verified_cleanup.delete_files).
VerifiedCleanupAnswer = TypedDict('VerifiedCleanupAnswer', {
    'deleted': Required[list[str]],
    'already_gone': Required[list[str]],
    'would_delete': Required[list[str]],
    'not_deleted': Required[list[Any]],
    'kept': Required[list[Any]],
    'forced': Required[list[Any]],
}, total=False)


#: A listed backup file with the retention rule's verdict (lib.backupfiles_retention.plan_retention).
JudgedBackupFileAnswer = TypedDict('JudgedBackupFileAnswer', {
    'path': Required[str],
    'kind': str,
    'database_name': str | None,
    'size_bytes': int | None,
    'finished_at': str | None,
    'age_seconds': int | None,
    'first_lsn': str | None,
    'last_lsn': str | None,
    'checkpoint_lsn': str | None,
    'differential_base_lsn': str | None,
    'finished_at_utc': str | None,
    'start_wal': str | None,
    'wal_segments': list[str],
    'verdict': Required[str],
    'reason': Required[str],
}, total=False)


#: One backup entry's prune: what it judged, deleted and kept (backup_restore.prune.run_prune).
PruneBackupsJobAnswer = TypedDict('PruneBackupsJobAnswer', {
    'job': Required[str],
    'status': Required[str],
    'reason': str,
    'error': str,
    'path': str,
    'retention_days': int,
    'obsolete': int,
    'deleted': int,
    'kept': int,
    'kept_unknown': list[Any],
    'forced': list[Any],
    'not_deleted': list[Any],
    'report_only': bool,
}, total=False)


#: What backup_restore prune-backups did across the entries it was given (backup_restore.prune.run_prune).
PruneBackupsAnswer = TypedDict('PruneBackupsAnswer', {
    'configured': Required[int],
    'pruned': Required[int],
    'obsolete': Required[int],
    'deleted': Required[int],
    'failed': Required[int],
    'skipped': Required[int],
    'kept_unknown': Required[int],
    'apply': Required[bool],
    'force': Required[bool],
    'mode': Required[str],
    'jobs': Required[list[Any]],
}, total=False)


#: A stored backup file the scrub found changed or gone.
ScrubFileAnswer = TypedDict('ScrubFileAnswer', {
    'server_id': Required[str],
    'file': Required[str],
    'host_path': Required[str],
}, total=False)


#: A stored backup file the scrub did not read, and why.
ScrubSkippedAnswer = TypedDict('ScrubSkippedAnswer', {
    'file': Required[str],
    'why': Required[str],
}, total=False)


#: A stored backup file gone by design - its retention, the archive cleanup or the offload's release - marked pruned.
ScrubPrunedAnswer = TypedDict('ScrubPrunedAnswer', {
    'server_id': Required[str],
    'file': Required[str],
    'why': Required[str],
}, total=False)


#: A stored backup file whose run's hash step failed and whose hash could not be taken now either.
ScrubUnhashedAnswer = TypedDict('ScrubUnhashedAnswer', {
    'server_id': Required[str],
    'file': Required[str],
    'host_path': Required[str],
    'reason': Required[str],
}, total=False)


#: A stored backup file whose run's hash step failed, finished by this pass.
ScrubHashedLateAnswer = TypedDict('ScrubHashedLateAnswer', {
    'server_id': Required[str],
    'file': Required[str],
    'host_path': Required[str],
    'sha256': Required[str],
    'gap_seconds': Required[int],
    'window_seconds': Required[int],
}, total=False)


#: A stored backup file whose run's hash step failed, read again only past its entry's late_hash_window_seconds: deleted at its source unproven, never offloaded.
ScrubDiscardedAnswer = TypedDict('ScrubDiscardedAnswer', {
    'server_id': Required[str],
    'file': Required[str],
    'host_path': Required[str],
    'gap_seconds': Required[int],
    'window_seconds': Required[int],
    'deleted': Required[bool],
    'replaced_by_run_id': Required[int | None],
    'replaced_by_started_at': Required[str | None],
    'reason': Required[str],
}, total=False)


#: A stored backup file its server opened and could not read - a bad block, a CRC error - marked damaged in the catalog.
ScrubDamagedAnswer = TypedDict('ScrubDamagedAnswer', {
    'file': Required[dict[str, Any]],
    'database_name': Required[str],
    'file_type': Required[str],
    'reason': Required[str],
    'found_at': Required[str],
    'repository_copy': Required[bool],
    'chain_gap': Required[dict[str, Any] | None],
    'chain_whole': Required[str],
}, total=False)


#: A log, WAL segment or archivelog lost, and the point-in-time window its loss breaks.
ChainGapAnswer = TypedDict('ChainGapAnswer', {
    'database_name': Required[str],
    'file': Required[str],
    'file_type': Required[str],
    'placed': Required[bool],
    'lost_from': Required[str | None],
    'next_base': Required[str | None],
    'next_base_started_at': Required[str | None],
}, total=False)


#: verify-backup-files: each stored backup file held to the checksum its backup recorded (backup.verify_backup_files).
BackupScrubAnswer = TypedDict('BackupScrubAnswer', {
    'checked': Required[int],
    'match': Required[int],
    'mismatch': Required[list[Any]],
    'missing': Required[list[Any]],
    'skipped': Required[list[Any]],
    'pruned': Required[list[Any]],
    'unreadable': Required[list[Any]],
    'damaged': Required[list[Any]],
    'unhashed': Required[list[Any]],
    'hashed_late': Required[list[Any]],
    'discarded': Required[list[Any]],
}, total=False)


#: One file's hash step, finished by a later pass within its entry's late_hash_window_seconds - or why not (BackupCatalogStore.take_late_checksum).
LateChecksumAnswer = TypedDict('LateChecksumAnswer', {
    'file_id': Required[int],
    'file_name': Required[str],
    'taken': Required[bool],
    'reason': str,
    'sha256': str,
    'taken_at': str,
    'window_seconds': Required[int],
    'gap_seconds': int,
    'past_window': bool,
}, total=False)


#: How many of each finding a repository folder check made.
RepositoryCountsAnswer = TypedDict('RepositoryCountsAnswer', {
    'stray': Required[int],
    'missing': Required[int],
    'size_differs': Required[int],
    'not_a_file': Required[int],
}, total=False)


#: A server's repository folder held to the copies the catalog proved there (offload.check_repository / check_folder).
RepositoryCheckAnswer = TypedDict('RepositoryCheckAnswer', {
    'clean': Required[bool | None],
    'message': Required[str],
    'folder': str,
    'files': int | None,
    'expected': int,
    'counts': dict[str, Any],
    'findings': dict[str, Any],
    'skipped': bool,
    'offloads_running': list[str],
    'found': str | None,
}, total=False)


#: A backup entry the loader kept out of every pass, and why (backup.load_backup_jobs(...).refused).
RefusedBackupEntryAnswer = TypedDict('RefusedBackupEntryAnswer', {
    'backup_id': Required[str],
    'index': Required[int],
    'active': Required[bool],
    'reason': Required[str],
}, total=False)


#: What a backup pass said of a kept-out entry: refused (once per reason) or loading again (backup.say_refused_entries).
RefusedEntrySaidAnswer = TypedDict('RefusedEntrySaidAnswer', {
    'backup_id': Required[str],
    'phase': Required[str],
    'reason': Required[str | None],
}, total=False)


#: A restore entry the loader kept out of every pass, and why (restore_script.load_script_restores(...).refused).
RefusedRestoreEntryAnswer = TypedDict('RefusedRestoreEntryAnswer', {
    'restore_id': Required[str],
    'index': Required[int],
    'active': Required[bool],
    'reason': Required[str],
}, total=False)


#: What a restore pass said of a kept-out entry: refused (once per reason) or loading again (backup.say_refused_entries with id_key restore_id).
RefusedRestoreSaidAnswer = TypedDict('RefusedRestoreSaidAnswer', {
    'restore_id': Required[str],
    'phase': Required[str],
    'reason': Required[str | None],
}, total=False)


#: Which backup and restore entries the scheduled passes would keep out, and whether an active one is among them (backup_restore check-entries; control deploy asks it before shipping restore_config.json).
CheckEntriesAnswer = TypedDict('CheckEntriesAnswer', {
    'ok': Required[bool],
    'backups_loaded': Required[int],
    'restores_loaded': Required[int],
    'refused_backups': Required[list[Any]],
    'refused_restores': Required[list[Any]],
}, total=False)


#: Where a backup file sits in its engine's log sequence, as its script read it.
ReceiptChainAnswer = TypedDict('ReceiptChainAnswer', {
    'chain_first': str | None,
    'chain_last': str | None,
    'chain_checkpoint': str | None,
    'chain_base': str | None,
    'chain_diff_base': str | None,
    'chain_timeline': str | None,
    'chain_sequence_first': str | None,
    'chain_sequence_last': str | None,
}, total=False)


#: One file a backup script wrote, as it states it (lib.integrity.parse_file_lines reads it).
ReceiptBackupFileAnswer = TypedDict('ReceiptBackupFileAnswer', {
    'db': Required[str],
    'type': Required[str],
    'size': Required[int | None],
    'sha256': Required[str],
    'verify': Required[str],
    'encrypted': Required[bool | None],
    'start': Required[str],
    'written': str,
    'note': str,
    'chain': dict[str, Any] | None,
    'wal_ranges': str,
    'parent_wal_ranges': str,
    'host_path': Required[str],
    'container': Required[str],
    'path': Required[str],
}, total=False)


#: How a backup, stop or restore script ended - its last line (lib.script_receipt.ended_ok).
ScriptResultAnswer = TypedDict('ScriptResultAnswer', {
    'status': Required[str],
    'reason': str,
    'level': str,
    'retention_days': int,
    'retention_seconds': int | None,
    'databases': list[str],
    'encrypted': bool,
    'archived_wal': str | None,
    'wal_files_kept': int,
    'target': str,
    'size': int | None,
    'export': str,
    'verify': str,
    'rman_rc': int,
    'note': str,
    'instance_metadata': str,
    'phase': str,
    'restore_id': str,
    'restored': dict[str, Any],
}, total=False)


#: One line a backup, stop or restore script answers: exactly one of its receipt objects (lib.script_receipt.read).
ScriptLineAnswer = TypedDict('ScriptLineAnswer', {
    'backup_file': dict[str, Any],
    'stop_step': dict[str, Any],
    'restore_phase': dict[str, Any],
    'result': dict[str, Any],
}, total=False)


#: One step a backup stop took on the run's host: a process step (the pid file, a process ended, the run's process checked, its container checked) or a session step (a SQL Server session ended, or left).
ReceiptStopStepAnswer = TypedDict('ReceiptStopStepAnswer', {
    'step': Required[str],
    'pid': Required[int | None],
    'found': Required[bool | None],
    'alive': Required[bool | None],
    'session_id': Required[int | None],
    'database': Required[str | None],
}, total=False)


#: A restore script entering one of its phases.
ReceiptRestorePhaseAnswer = TypedDict('ReceiptRestorePhaseAnswer', {
    'phase': Required[str],
    'note': Required[str],
}, total=False)


#: What a restore script's verify phase read from the restored database; each engine states its own fields.
RestoreScriptVerifiedAnswer = TypedDict('RestoreScriptVerifiedAnswer', {
    'open_mode': str,
    'database_name': str,
    'dbid': str,
    'object_count': int | None,
    'fresh': bool,
    'age_minutes': int | None,
    'allowed_minutes': int | None,
    'server_version': str,
    'database_count': int | None,
    'relation_count': int | None,
    'system_identifier': str,
    'checkpoint': str,
}, total=False)


#: One step a restore ran, and whether it worked.
RestoreStepDoneAnswer = TypedDict('RestoreStepDoneAnswer', {
    'step': Required[str],
    'ok': Required[bool],
}, total=False)


#: A database a restore took up from this entry's own unfinished run.
RestoreContinuedAnswer = TypedDict('RestoreContinuedAnswer', {
    'database_name': Required[str],
    'source_database': Required[str],
    'complete': Required[bool],
    'from_run': Required[int | None],
    'after_file': Required[str | None],
    'after': Required[str | None],
    'skipped': int,
    'left': int,
}, total=False)


#: Where one restored database stopped, as the target recorded it, against what the plan asked.
RestoreLandedAnswer = TypedDict('RestoreLandedAnswer', {
    'database_name': Required[str],
    'source_database': Required[str],
    'state': Required[str | None],
    'asked': Required[str],
    'by_stopat': Required[bool],
    'chain_ends': Required[str],
    'stop_at': Required[str | None],
    'last_backup_finished': Required[str | None],
    'last_backup_type': Required[str | None],
    'restored_at': Required[str | None],
    'verdict': Required[str],
    'last_kind': str,
    'last_file': str,
    'still_until': str,
    'still_logs': int,
    'planned': bool,
    'engine': str,
}, total=False)


#: The staged copies a restore deleted once it worked - decrypted or plain.
RestorePlainDeletedAnswer = TypedDict('RestorePlainDeletedAnswer', {
    'plain_files': Required[int],
    'deleted': Required[int],
    'already_gone': Required[int],
    'bytes_deleted': Required[int],
    'earlier_runs': int,
    'not_deleted': list[Any],
    'error': str,
    'recorded': int,
    'record_error': str,
}, total=False)


#: One file a restore staged on its target, proven there.
RestoreStagedFileAnswer = TypedDict('RestoreStagedFileAnswer', {
    'path': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
    'key_id': int,
    'already_staged': bool,
    'decrypted_on': str,
}, total=False)


#: What a restore onto another machine copied there and proved - from the source server, or decrypted from the repository's encrypted copies.
RestoreTransferredAnswer = TypedDict('RestoreTransferredAnswer', {
    'copied': Required[int],
    'bytes_copied': Required[int],
    'skipped': Required[int],
    'encrypted': bool,
    'files': list[Any],
    'copy_mode': str,
    'restore_run_id': int | None,
    'restore_from': str,
    'repository_server_id': str,
    'repository_dir': str,
    'space_check': dict[str, Any] | None,
    'opened_for_engine': bool | None,
    'absent_at_source': list[str],
    'folders_absent_at_source': list[str],
    'removed_absent_at_source': int,
    'written_after_the_plan': list[str],
    'integrity': dict[str, Any],
    'include': list[str],
    'copy_selection': str,
    'chain_said': str,
    'chain_members': list[Any],
    'pruned': int,
    'retention_seconds': int,
}, total=False)


#: What restore-by-id did: a restore run, or a copy only (2.2). Its dry run answers another object.
RestoreByIdAnswer = TypedDict('RestoreByIdAnswer', {
    'restore_id': Required[str],
    'db_type': Required[str],
    'copy_only': bool,
    'dry_run': bool,
    'steps': Required[list[Any]],
    'transferred': dict[str, Any] | None,
    'point_in_time': str | None,
    'warnings': Required[list[str]],
    'plan': str,
    'verify': dict[str, Any] | None,
    'pruned': dict[str, Any] | None,
    'landed': list[Any],
    'restore_run_id': int | None,
    'continued': list[Any],
    'plain_deleted': dict[str, Any] | None,
}, total=False)


#: The rows a correction changes, table by table.
CatalogCorrectRowsAnswer = TypedDict('CatalogCorrectRowsAnswer', {
    'backup_files': int,
    'backup_file_checks': int,
    'restore_run_files': int,
    'restore_chain_files': int,
    'copy_attempts': int,
}, total=False)


#: What catalog-correct wrote, or would write (2.1).
CatalogCorrectAnswer = TypedDict('CatalogCorrectAnswer', {
    'file_id': Required[int],
    'file_name': Required[str],
    'backup_id': Required[str],
    'column': Required[str],
    'was': Required[str],
    'value': Required[str],
    'how': Required[str],
    'applied': Required[bool],
    'rows': Required[dict[str, Any]],
    'correction_id': int,
}, total=False)


#: What catalog-correct-run wrote, or would write, and what in the store proves it (2.5.0).
CatalogCorrectRunAnswer = TypedDict('CatalogCorrectRunAnswer', {
    'table': Required[str],
    'run_id': Required[int],
    'column': Required[str],
    'was': Required[str],
    'value': Required[str],
    'proof': Required[str],
    'applied': Required[bool],
    'tables_changed': str,
    'correction_id': int,
}, total=False)


#: One run row's column to correct where the store proves it, with who and why (backup_restore catalog-correct-run).
CatalogCorrectRunRequest = TypedDict('CatalogCorrectRunRequest', {
    'table': Required[str],
    'run_id': Required[int],
    'column': Required[str],
    'value': Required[str],
    'reason': Required[str],
    'by': Required[str],
    'apply': bool,
}, total=False)


#: What the signing of the rows written before signed, signed as found and refused (backup_restore catalog-sign-existing).
CatalogSignExistingAnswer = TypedDict('CatalogSignExistingAnswer', {
    'applied': Required[bool],
    'signing_run_id': Required[int | None],
    'dkid': Required[str],
    'snapshot': Required[dict[str, Any]],
    'counts': Required[dict[str, Any]],
    'refused_total': Required[int],
    'refused': Required[list[Any]],
}, total=False)


#: The signing of the rows written before the catalog signed, asked once per node (backup_restore catalog-sign-existing).
CatalogSignExistingRequest = TypedDict('CatalogSignExistingRequest', {
    'by': Required[str],
    'apply': bool,
}, total=False)


#: One row the signing of the rows written before refused, and why.
SigningRefusalAnswer = TypedDict('SigningRefusalAnswer', {
    'table': Required[str],
    'row_id': Required[int],
    'why': Required[str],
}, total=False)


#: One catalogued file whose coordinates could not be written.
ChainCoordinatesFailedAnswer = TypedDict('ChainCoordinatesFailedAnswer', {
    'file_id': Required[int],
    'why': Required[str],
}, total=False)


#: Where each file of a run sits in its engine's log sequence, and when its backup began and ended, asked of the source and written where the row has none (2.1.0).
ChainCoordinatesFillAnswer = TypedDict('ChainCoordinatesFillAnswer', {
    'asked': Required[int],
    'found': Required[int],
    'not_known': Required[int],
    'written': Required[int],
    'would_write': Required[int],
    'failed': Required[list[Any]],
    'notes': Required[list[str]],
    'times_found': Required[int],
    'times_not_known': Required[int],
    'times_written': Required[int],
    'times_would_write': Required[int],
    'times_kept': Required[int],
    'error': str,
}, total=False)


#: One dead run of the entry, recorded as its own backup run with what it wrote (2.2).
BackupAdoptedRunAnswer = TypedDict('BackupAdoptedRunAnswer', {
    'job_run_id': Required[int],
    'job': Required[str],
    'backup_run_id': Required[int | None],
    'files': Required[int],
    'names': Required[list[str]],
    'chain_coordinates': dict[str, Any],
}, total=False)


#: What a backup run took in of its entry's runs that died before cataloguing what they wrote (2.2).
BackupAdoptAnswer = TypedDict('BackupAdoptAnswer', {
    'dead': Required[int],
    'adopted': Required[list[Any]],
    'waiting': Required[list[str]],
    'not_given': Required[list[str]],
    'error': str,
}, total=False)


#: What a backup run put in the catalog (0.34.0).
BackupCataloguedAnswer = TypedDict('BackupCataloguedAnswer', {
    'backup_run_id': Required[int],
    'files': Required[int],
    'level': Required[str | None],
    'verified': Required[int],
    'unverified': Required[list[str]],
    'chain_coordinates': dict[str, Any],
}, total=False)


#: The whole of what a backup run's script said it wrote, kept when the catalog could not be written (2.5.0).
BackupReceiptAnswer = TypedDict('BackupReceiptAnswer', {
    'job_run_id': Required[int],
    'backup_run_id': Required[int | None],
    'backup_id': Required[str],
    'server_id': Required[str],
    'level': Required[str],
    'started_at': Required[str],
    'ended_at': Required[str],
    'status': Required[str],
    'error_text': Required[str],
    'files': Required[list[Any]],
}, total=False)


#: What became of a backup run the catalog holds no file of, when a later backup reached it (2.5.0).
UnrecordedRunAnswer = TypedDict('UnrecordedRunAnswer', {
    'outcome': Required[str],
    'tier': Required[str],
    'age_seconds': Required[int | None],
    'files': Required[int],
    'why': Required[str],
}, total=False)


#: The full each database of a differential stands on, read before it runs (2.5.0).
FullBasesAnswer = TypedDict('FullBasesAnswer', {
    'databases': Required[list[Any]],
}, total=False)


#: Whether the full one database's next differential stands on is still held (2.5.0).
FullBaseAnswer = TypedDict('FullBaseAnswer', {
    'database': Required[str],
    'state': Required[str],
    'why': Required[str],
}, total=False)


#: Whether a backup folder holds a ransomware marker (2.2).
RansomCheckAnswer = TypedDict('RansomCheckAnswer', {
    'checked': Required[bool],
    'markers': Required[list[str]],
    'error': Required[str | None],
}, total=False)


#: A backup run's rolling scrub, counted: the lists are in output_backup_scrub.
BackupScrubCountedAnswer = TypedDict('BackupScrubCountedAnswer', {
    'checked': Required[int],
    'match': Required[int],
    'mismatch_count': Required[int],
    'missing_count': Required[int],
    'pruned_count': Required[int],
    'unreadable_count': Required[int],
    'unhashed_count': Required[int],
    'hashed_late_count': Required[int],
    'discarded_count': Required[int],
    'damaged_count': Required[int],
    'error': Required[str | None],
}, total=False)


#: The few facts of an instance metadata export or replay a run keeps (1.5.0): the whole report is in its evidence file.
ServerMetadataSummaryAnswer = TypedDict('ServerMetadataSummaryAnswer', {
    'ok': Required[bool],
    'status': Required[str],
    'error': str,
    'blockers': list[str],
    'evidence_file': str,
    'warnings': list[str],
    'failures': list[str],
    'replayed': list[str],
    'left_out': list[str],
}, total=False)


#: What the retry of a failed backup run leaves out, and what the next run is counted from.
BackupLeftOutAnswer = TypedDict('BackupLeftOutAnswer', {
    'databases': Required[list[Any]],
    'counted_from': Required[str | None],
}, total=False)


#: One database that already has its backup of this round.
BackupTakenDatabaseAnswer = TypedDict('BackupTakenDatabaseAnswer', {
    'database': Required[str],
    'backup_run_id': Required[int],
    'started_at': Required[str],
}, total=False)


#: What a backup run's job_runs row is closed with (its metadata_json).
BackupRunMetadataAnswer = TypedDict('BackupRunMetadataAnswer', {
    'backup_id': Required[str],
    'job': Required[str],
    'server_id': Required[str],
    'adopted': dict[str, Any],
    'exit_code': Required[int | None],
    'duration_ms': Required[int],
    'stdout_tail': Required[str],
    'timeout_stop': dict[str, Any],
    'catalog': dict[str, Any],
    'chain_broken': list[Any],
    'ransom_check': dict[str, Any],
    'ransom_markers': list[str],
    'size_anomalies': list[str],
    'scrub': dict[str, Any],
    'server_metadata': dict[str, Any],
    'left_out': dict[str, Any],
    'counted_from': str,
}, total=False)


#: What a script restore run's job_runs row starts and is closed with (its metadata_json).
RestoreRunMetadataAnswer = TypedDict('RestoreRunMetadataAnswer', {
    'restore_id': Required[str],
    'db_type': Required[str],
    'server_id': Required[str],
    'target_container': Required[str | None],
    'source_id': Required[str],
    'target_id': Required[str | None],
    'target_host': Required[str | None],
    'restore_mode': Required[str],
    'point_in_time_original': str,
    'point_in_time_utc': str,
    'action': Required[str],
    'exit_code': int | None,
    'duration_ms': int,
    'status': str,
    'restored': str,
    'verified': str,
    'landed': str,
    'continued': str,
    'plain_deleted': str,
    'outcome': dict[str, Any] | None,
    'warnings': list[str],
}, total=False)


#: One file type's window in a recorded retention.
RetentionWindowAnswer = TypedDict('RetentionWindowAnswer', {
    'file_type': Required[str],
    'seconds': Required[int | None],
}, total=False)


#: The retention a backup run recorded of its entry: backup_runs.retention_json.
RetentionRecordAnswer = TypedDict('RetentionRecordAnswer', {
    'default_seconds': Required[int | None],
    'uniform': Required[bool],
    'by_type': Required[list[Any]],
}, total=False)


#: The RMAN chain an Oracle source named right after a backup run (0.40.0): the pieces a restore from the repository copies by.
RmanChainRecordAnswer = TypedDict('RmanChainRecordAnswer', {
    'pieces': Required[list[str]],
    'error': Required[str | None],
    'clock_offset_minutes': Required[int | None],
    'recorded_at': Required[str],
}, total=False)


#: What asking an Oracle source for its RMAN chain after a backup did (0.40.0).
RmanChainAskedAnswer = TypedDict('RmanChainAskedAnswer', {
    'piece_count': Required[int],
    'clock_offset_minutes': Required[int | None],
    'error': Required[str | None],
}, total=False)


#: One redo thread as an Oracle source stated it right after a backup run (V$THREAD).
RedoThreadAnswer = TypedDict('RedoThreadAnswer', {
    'thread': Required[int],
    'status': Required[str],
    'enabled': Required[str],
    'last_sequence': Required[int | None],
    'last_change': Required[str | None],
}, total=False)


#: Each redo thread's state as an Oracle source stated it right after a backup run: a thread CLOSED then holds back no moment up to it.
RedoThreadsRecordAnswer = TypedDict('RedoThreadsRecordAnswer', {
    'threads': Required[list[Any]],
    'error': Required[str | None],
    'recorded_at': Required[str],
}, total=False)


#: The plaintext secret store a node may keep beside the encrypted one, as secret-set found it.
PlaintextSourceAnswer = TypedDict('PlaintextSourceAnswer', {
    'path': Required[str],
    'exists': Required[bool],
    'holds_ref': bool,
    'warning': str,
}, total=False)


#: Which tool a step used and who decided it (lib.target_profile.ToolChoice).
ToolChoiceAnswer = TypedDict('ToolChoiceAnswer', {
    'tool': Required[str],
    'chosen_by': Required[str],
    'reason': Required[str],
}, total=False)


#: One backup run on a host. (backup-database)
BackupDatabaseAnswer = TypedDict('BackupDatabaseAnswer', {
    'status': str | None,
    'exit_code': int | None,
    'stdout': str | None,
    'stderr': str | None,
    'receipt': bool,
    'error': str | None,
    'files': list[Any] | None,
    'dry_run': bool | None,
    'duration_ms': int | None,
    'db_type': str | None,
    'label': str | None,
    'level': str | None,
    'script': str | None,
    'script_lines': int | None,
    'host': str | None,
    'runtime': str | None,
    'container': str | None,
    'env_names': list[Any] | None,
    'timeout': int | None,
    'timed_out': bool | None,
}, total=False)


#: What create-db-docker built, for the caller to register. (create-db-docker)
CreateDbDockerAnswer = TypedDict('CreateDbDockerAnswer', {
    'name': str | None,
    'engine': str | None,
    'version': str | None,
    'mode': str | None,
    'replicas': int | None,
    'host_port': int | None,
    'password_ref': str | None,
    'worker_host': str | None,
    'instance_dir': str | None,
    'compose_path': str | None,
    'backup_folder': str | None,
    'status': str | None,
    'healthy': bool | None,
    'statuses': dict[str, Any] | None,
    'docker': dict[str, Any] | None,
    'dry_run': bool | None,
    'plan_text': str | None,
    'summary': str | None,
}, total=False)


#: What move-db-docker moved, for the caller to repoint the registry. (move-db-docker)
MoveDbDockerAnswer = TypedDict('MoveDbDockerAnswer', {
    'ok': bool | None,
    'instance': dict[str, Any] | None,
    'engine': str | None,
    'source_host': str | None,
    'destination_host': str | None,
    'instance_dir': str | None,
    'compose_path': str | None,
    'statuses': dict[str, Any] | None,
    'bytes_transferred': int | None,
    'artifacts': list[Any] | None,
    'source_stopped': bool | None,
    'dry_run': bool | None,
    'plan_text': str | None,
    'summary': str | None,
}, total=False)


#: One target's metric items, run one after another - the metrics app's execution. (metric-batch)
MetricBatchRequest = TypedDict('MetricBatchRequest', {
    'target': Required[dict[str, Any] | None],
    'secrets': dict[str, Any] | None,
    'items': Required[list[Any] | None],
}, total=False)


#: What each metric item returned - rows, a script's streams, or its error. (metric-batch)
MetricBatchAnswer = TypedDict('MetricBatchAnswer', {
    'target_id': str | None,
    'items': list[dict[str, Any]] | None,
}, total=False)


#: How many targets were checked, and each one that does not resolve to a login. (check-credentials)
CheckCredentialsAnswer = TypedDict('CheckCredentialsAnswer', {
    'checked': int | None,
    'problems': list[str] | None,
}, total=False)


#: How one script ran. (run-sqlcmd)
RunSqlcmdAnswer = TypedDict('RunSqlcmdAnswer', {
    'via': str | None,
    'exit_code': int | None,
    'stdout': str | None,
    'stderr': str | None,
    'timed_out': bool | None,
    'duration_ms': int | None,
}, total=False)


#: REFUSED since 0.38.0 - the request backup-chain took; it is read and then refused (prepare-staging reads the chain). (backup-chain)
BackupChainRequest = TypedDict('BackupChainRequest', {
    'db_type': str | None,
    'source': dict[str, Any] | None,
    'source_dir': str | None,
    'backup_dir': str | None,
    'container': str | None,
    'point_in_time': str | None,
}, total=False)


#: REFUSED since 0.38.0 - the request copy-backup-dir took; it is read and then refused (prepare-staging, copy-files, finish-staging). (copy-backup-dir)
CopyBackupDirRequest = TypedDict('CopyBackupDirRequest', {
    'source': dict[str, Any] | None,
    'source_dir': str | None,
    'target': dict[str, Any] | None,
    'target_dir': str | None,
    'include': list[str] | None,
    'window_hours': float | None,
    'make_readable': bool | None,
    'open_for_engine': bool | None,
    'copy_mode': str | None,
    'space_check': dict[str, Any] | None,
    'staging_marker': str | None,
    'replace': list[str] | None,
    'plan_only': bool | None,
}, total=False)


#: One catalogued file's type to correct, with who and why (backup_restore catalog-correct).
CatalogCorrectRequest = TypedDict('CatalogCorrectRequest', {
    'file_id': Required[int],
    'column': str,
    'was': Required[str],
    'value': Required[str],
    'reason': Required[str],
    'by': Required[str],
    'apply': bool,
}, total=False)


#: A restore's staging folder to make ready for a backup directory's files, and the question of which still have to travel. (prepare-staging)
PrepareStagingRequest = TypedDict('PrepareStagingRequest', {
    'source': dict[str, Any] | None,
    'source_dir': str | None,
    'target': dict[str, Any] | None,
    'target_dir': str | None,
    'chain': dict[str, Any] | None,
    'include': list[str] | None,
    'window_hours': float | None,
    'make_readable': bool | None,
    'space_check': dict[str, Any] | None,
    'staging_marker': str | None,
    'replace': list[str] | None,
    'plan_only': bool | None,
    'incoming': list[Any] | None,
    'dry_run': bool | None,
}, total=False)


#: prepare-staging's chain: which source catalog to ask for the backup chain a restore needs (common.cli_backup_copy._chain).
StagingChainRequest = TypedDict('StagingChainRequest', {
    'db_type': Required[str],
    'backup_dir': str | None,
    'container': str | None,
    'oracle_home': str | None,
    'oracle_sid': str | None,
    'point_in_time': str | None,
    'databases': list[str] | None,
}, total=False)


#: Where a command runs on a host: how it is reached, its login, and the container or pod inside it.
HostBlockRequest = TypedDict('HostBlockRequest', {
    'runtime': str | None,
    'access': str | None,
    'method': str | None,
    'host': str | None,
    'port': int | None,
    'username': str | None,
    'password': str | None,
    'key_file': str | None,
    'key_passphrase': str | None,
    'container': str | None,
    'pod': str | None,
    'namespace': str | None,
    'pod_container': str | None,
    'sudo': bool | None,
    'ssl': bool | None,
    'auth': str | None,
    'winrm_auth': str | None,
    'cert_validation': bool | None,
    'smb_min_protocol': str | None,
}, total=False)


#: Where an MCP tool's command runs on a host: the host block without the secrets, which never enter through MCP.
McpHostBlockRequest = TypedDict('McpHostBlockRequest', {
    'access': str | None,
    'runtime': str | None,
    'host': str | None,
    'port': int | None,
    'username': str | None,
    'key_file': str | None,
    'container': str | None,
    'pod': str | None,
    'namespace': str | None,
    'pod_container': str | None,
    'sudo': bool | None,
    'ssl': bool | None,
    'auth': str | None,
    'smb_min_protocol': str | None,
}, total=False)


#: The login of a host files are copied to or staged on, over SSH or WinRM.
FileLoginRequest = TypedDict('FileLoginRequest', {
    'host': Required[str],
    'port': int | None,
    'username': str | None,
    'password': str | None,
    'key_file': str | None,
    'key_passphrase': str | None,
    'platform': str | None,
    'method': str | None,
    'open_timeout_seconds': int | None,
    'container': str | None,
    'ssl': bool | None,
    'auth': str | None,
    'winrm_auth': str | None,
    'cert_validation': bool | None,
}, total=False)


#: The SSH host an MCP copy reads its files from. No secret enters through MCP.
McpCopySourceRequest = TypedDict('McpCopySourceRequest', {
    'host': Required[str],
    'port': int | None,
    'username': str | None,
    'key_file': str | None,
    'platform': str | None,
    'open_timeout_seconds': int | None,
    'container': str | None,
}, total=False)


#: The SSH host an MCP copy writes its files to, or a staging reads the backup from. No secret enters through MCP.
McpSshHostRequest = TypedDict('McpSshHostRequest', {
    'host': Required[str],
    'port': int | None,
    'username': str | None,
    'key_file': str | None,
    'platform': str | None,
    'open_timeout_seconds': int | None,
}, total=False)


#: The host an MCP staging prepares or finishes the folder on. No secret enters through MCP.
McpStagingTargetRequest = TypedDict('McpStagingTargetRequest', {
    'host': Required[str],
    'port': int | None,
    'username': str | None,
    'key_file': str | None,
    'platform': str | None,
    'method': str | None,
    'open_timeout_seconds': int | None,
    'ssl': bool | None,
    'auth': str | None,
    'cert_validation': bool | None,
}, total=False)


#: The host a sqlcmd runs on.
SqlcmdHostRequest = TypedDict('SqlcmdHostRequest', {
    'host': str | None,
    'port': int | None,
    'username': str | None,
    'password': str | None,
    'key_file': str | None,
    'key_passphrase': str | None,
    'open_timeout_seconds': int | None,
}, total=False)


#: The host an MCP script's sqlcmd runs on. No secret enters through MCP.
McpSqlcmdHostRequest = TypedDict('McpSqlcmdHostRequest', {
    'host': str | None,
    'port': int | None,
    'username': str | None,
    'key_file': str | None,
    'open_timeout_seconds': int | None,
}, total=False)


#: The Ubuntu host a lab database's containers run on, over SSH.
DockerHostRequest = TypedDict('DockerHostRequest', {
    'host': Required[str],
    'username': Required[str],
    'port': int | None,
    'password': str | None,
    'key_file': str | None,
    'key_passphrase': str | None,
    'label': str | None,
}, total=False)


#: The Ubuntu host a lab database's containers run on. No secret enters through MCP.
McpDockerHostRequest = TypedDict('McpDockerHostRequest', {
    'host': Required[str],
    'username': Required[str],
    'port': int | None,
    'key_file': str | None,
    'label': str | None,
}, total=False)


#: A Windows share, and the login that opens it.
ShareLoginRequest = TypedDict('ShareLoginRequest', {
    'host': Required[str],
    'share': Required[str],
    'username': str | None,
    'password': str | None,
    'domain': str | None,
    'min_protocol': str | None,
    'io_timeout_seconds': int | None,
}, total=False)


#: A Windows share an MCP copy reads from. No secret enters through MCP.
McpShareLoginRequest = TypedDict('McpShareLoginRequest', {
    'host': Required[str],
    'share': Required[str],
    'username': str | None,
    'domain': str | None,
    'min_protocol': str | None,
    'io_timeout_seconds': int | None,
}, total=False)


#: One file to copy, and the facts it must arrive with.
CopyFileRequest = TypedDict('CopyFileRequest', {
    'source': Required[str],
    'target': Required[str],
    'file_name': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
}, total=False)


#: The public key files are encrypted for while they are copied.
CopyEncryptionRequest = TypedDict('CopyEncryptionRequest', {
    'recipients': Required[list[str]],
    'key_id': Required[int],
    'key_expires_at': Required[str],
}, total=False)


#: One file to delete, and the facts it is held to first.
VerifiedFileRequest = TypedDict('VerifiedFileRequest', {
    'path': Required[str],
    'file_name': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
    'must_be_under': Required[str],
}, total=False)


#: One empty folder to delete.
EmptyFolderRequest = TypedDict('EmptyFolderRequest', {
    'path': Required[str],
    'must_be_under': Required[str],
}, total=False)


#: One file a copy landed, to be finished in its staging folder.
StagedFileRequest = TypedDict('StagedFileRequest', {
    'path': Required[str],
    'mtime': float | None,
    'size_bytes': int | None,
}, total=False)


#: One file the caller is about to write into a staging folder.
IncomingFileRequest = TypedDict('IncomingFileRequest', {
    'path': Required[str],
    'size_bytes': Required[int],
}, total=False)


#: The SQL Server instance that lists its own backup folder.
BackupInstanceRequest = TypedDict('BackupInstanceRequest', {
    'host': Required[str],
    'port': int | None,
    'username': str | None,
    'password': str | None,
    'os_login': dict[str, Any] | None,
}, total=False)


#: The SQL Server instance that lists its own backup folder. No secret enters through MCP.
McpBackupInstanceRequest = TypedDict('McpBackupInstanceRequest', {
    'host': Required[str],
    'port': int | None,
    'username': str | None,
}, total=False)


#: Where the approval of a dangerous operation came from.
AuthorizedByRequest = TypedDict('AuthorizedByRequest', {
    'channel': str | None,
}, total=False)


#: When a maintenance operation may run: one approved window (start, end), or the recurring fields of time_window.
MaintenanceWindowRequest = TypedDict('MaintenanceWindowRequest', {
    'start': str | None,
    'end': str | None,
    'from_year': int | None,
    'to_year': int | None,
    'from_month': int | None,
    'to_month': int | None,
    'from_day': int | None,
    'to_day': int | None,
    'from_hour': int | None,
    'to_hour': int | None,
    'from_minute': int | None,
    'to_minute': int | None,
    'weekdays': list[int] | None,
}, total=False)


#: The limits of reading a host's facts, for this run only.
McpWaitFactsRequest = TypedDict('McpWaitFactsRequest', {
    'connect_timeout_seconds': int,
    'facts_timeout_seconds': int,
    'max_uptime_days_warn': int,
    'min_free_gb_system': float,
}, total=False)


#: The limits of a service operation, for this run only.
McpWaitServiceRequest = TypedDict('McpWaitServiceRequest', {
    'connect_timeout_seconds': int,
    'facts_timeout_seconds': int,
    'services_timeout_seconds': int,
    'poll_seconds': int,
}, total=False)


#: The limits of a host restart, for this run only.
McpWaitRestartRequest = TypedDict('McpWaitRestartRequest', {
    'connect_timeout_seconds': int,
    'facts_timeout_seconds': int,
    'down_timeout_seconds': int,
    'up_timeout_seconds': int,
    'services_timeout_seconds': int,
    'poll_seconds': int,
}, total=False)


#: The limits of an update of a host, for this run only.
McpWaitUpdatesRequest = TypedDict('McpWaitUpdatesRequest', {
    'connect_timeout_seconds': int,
    'facts_timeout_seconds': int,
    'down_timeout_seconds': int,
    'up_timeout_seconds': int,
    'services_timeout_seconds': int,
    'poll_seconds': int,
    'patch_timeout_seconds': int,
}, total=False)


#: What a server is, where the inventory does not say it: it decides the script dialect and the tool.
TargetProfileRequest = TypedDict('TargetProfileRequest', {
    'db_type': str | None,
    'major_version': int | None,
    'platform': str | None,
    'os': str | None,
    'os_text': str | None,
    'os_major': int | None,
    'os_minor': int | None,
    'runtime': str | None,
    'container_name': str | None,
}, total=False)


#: The newest run of one app command.
LastRunRequest = TypedDict('LastRunRequest', {
    'status': str | None,
    'started_at': str | None,
}, total=False)


#: One end of a schema copy.
SchemaSideRequest = TypedDict('SchemaSideRequest', {
    'target': str | None,
    'credential_name': str | None,
    'connection': dict[str, Any] | None,
    'database_name': Required[str],
    'schema': str | None,
}, total=False)


#: One end of an MCP schema copy.
McpSchemaSideRequest = TypedDict('McpSchemaSideRequest', {
    'target': Required[str],
    'database_name': Required[str],
    'schema': str | None,
}, total=False)


#: One of two databases compared.
DatabaseSideRequest = TypedDict('DatabaseSideRequest', {
    'target': str | None,
    'credential_name': str | None,
    'connection': dict[str, Any] | None,
    'database_name': Required[str],
}, total=False)


#: One of two databases an MCP tool compares.
McpDatabaseSideRequest = TypedDict('McpDatabaseSideRequest', {
    'target': str | None,
    'database_name': Required[str],
}, total=False)


#: One end of a file relayed between two hosts.
RelaySideRequest = TypedDict('RelaySideRequest', {
    'target': str | None,
    'server_id': str | None,
    'access': dict[str, Any] | None,
    'path': Required[str],
}, total=False)


#: One end of a file an MCP tool relays between two hosts.
McpRelaySideRequest = TypedDict('McpRelaySideRequest', {
    'target': Required[str],
    'path': Required[str],
}, total=False)


#: A second server a task's program reads from, by name.
TaskSourceRequest = TypedDict('TaskSourceRequest', {
    'server_id': Required[str],
    'db_type': Required[str],
    'credential_name': Required[str],
    'instance_name': str | None,
    'service_name': str | None,
}, total=False)


#: The program whose output becomes a SQL task's input.
TaskProgramRequest = TypedDict('TaskProgramRequest', {
    'script': Required[str],
    'args': list[str],
    'rows_path': str | None,
    'parameter': str | None,
    'batch_rows': int,
    'timeout_seconds': int,
    'accept_exit_codes': list[int],
    'target_connection': bool | None,
    'host_connection': bool | None,
    'rows_as_result': bool | None,
    'source_connection': dict[str, Any] | None,
    'payload_format': str | None,
}, total=False)


#: One argument a SQL task's script reads.
TaskParameterRequest = TypedDict('TaskParameterRequest', {
    'name': Required[str],
    'type': str | None,
    'default': str | None,
    'required': bool | None,
    'description': str | None,
}, total=False)


#: Who hears that a SQL task ran, warned or failed, as a registration states it: a rule left out is written the way the target would have run.
TaskNotifyRequest = TypedDict('TaskNotifyRequest', {
    'logging_on_run': dict[str, Any] | None,
    'alert_on_warning': dict[str, Any] | None,
    'alert_on_error': dict[str, Any] | None,
}, total=False)


#: The reference clocks a metric's reading is compared with.
MetricClockRequest = TypedDict('MetricClockRequest', {
    'reference': list[str] | None,
    'timeout_seconds': float | None,
}, total=False)


#: One metric of a batch: a query (sql), a script run on the host (script), or a program run on this machine (local).
MetricItemRequest = TypedDict('MetricItemRequest', {
    'id': str | None,
    'kind': Required[str],
    'timeout_seconds': int | None,
    'sql': str | None,
    'max_rows': int | None,
    'per_database': bool | None,
    'max_databases': int | None,
    'script': str | None,
    'shell': str | None,
    'access': dict[str, Any] | None,
    'credential': dict[str, Any] | None,
    'path': str | None,
    'argv': list[str] | None,
    'env': dict[str, Any] | None,
    'clock': dict[str, Any] | None,
    'require_local_host': bool | None,
    'host': str | None,
}, total=False)


#: One severity remap.
SeverityRemapRequest = TypedDict('SeverityRemapRequest', {
    'server_id': Required[str],
    'metric_code': Required[str],
    'metric_item': str | None,
    'severity_map': dict[str, Any] | None,
    'note': str | None,
}, total=False)


#: What encrypt-file takes over MCP: its command's request, the host without its secrets.
McpEncryptFileRequest = TypedDict('McpEncryptFileRequest', {
    'host': Required[dict[str, Any] | None],
    'path': Required[str],
    'file_name': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
    'must_be_under': Required[str],
    'recipients': Required[list[str]],
    'key_id': Required[int],
    'key_expires_at': Required[str],
    'timeout_seconds': Required[int],
}, total=False)


#: What build-showcase takes over MCP: its command's request, without the notes a request file is documented with.
McpBuildShowcaseRequest = TypedDict('McpBuildShowcaseRequest', {
    'source': str | None,
    'output': str | None,
    'pattern': str | None,
    'stamp': bool | None,
    'allow': list[str] | None,
    'extra_terms': dict[str, Any] | None,
    'force': bool | None,
    'verify': bool | None,
}, total=False)


#: The files that just travelled into a staging, to be given their source's times, and the folder to open for the engine. (finish-staging)
FinishStagingRequest = TypedDict('FinishStagingRequest', {
    'target': Required[dict[str, Any] | None],
    'target_dir': Required[str | None],
    'files': list[Any] | None,
    'open_for_engine': bool | None,
}, total=False)


#: Which files a restore's staging needs, which still have to travel, and what it holds that the source no longer has. (prepare-staging)
PrepareStagingAnswer = TypedDict('PrepareStagingAnswer', {
    'include': list[str] | None,
    'narrowed': bool | None,
    'files': list[dict[str, Any]] | None,
    'pending': list[dict[str, Any]] | None,
    'skipped': int | None,
    'absent_at_source': list[Any] | None,
    'folders_absent_at_source': list[Any] | None,
    'space_check': dict[str, Any] | None,
    'staging': str,
    'refused': bool,
    'pending_bytes': int,
    'dry_run': bool,
}, total=False)


#: How many staged files were given their source's time, and whether the folder was opened. (finish-staging)
FinishStagingAnswer = TypedDict('FinishStagingAnswer', {
    'timed': int | None,
    'not_timed': list[dict[str, Any]] | None,
    'opened_for_engine': bool | None,
}, total=False)


#: REFUSED since 0.38.0 - the request a restore's staging cleanup took; it is read and then refused (backup_restore cleans a staging itself, one verified delete per file). (prune-staged-backups)
PruneStagedBackupsRequest = TypedDict('PruneStagedBackupsRequest', {
    'target': dict[str, Any] | None,
    'target_dir': str | None,
    'cleanup_retention': int | None,
    'staging_marker': str | None,
}, total=False)


#: Nothing: the command is refused since 0.38.0 and answers a failure naming what replaces it. (delete-files, prune-staged-backups, backup-chain, copy-backup-dir)
RefusedCommandAnswer = TypedDict('RefusedCommandAnswer', {
}, total=False)


#: A record written by a registrar, and what to run next. (instance-add, remote-credential-add, sql-command-add, sql-target-add, add-sql)
RegistrationAnswer = TypedDict('RegistrationAnswer', {
    'ok': bool | None,
    'server_id': str | None,
    'db_type': str | None,
    'host': str | None,
    'credential_name': str | None,
    'username': str | None,
    'password_ref': str | None,
    'password_stored_encrypted': bool | None,
    'cmd_access_written': bool | None,
    'method': str | None,
    'port': int | None,
    'sql_id': int | None,
    'sql_code': str | None,
    'target_no': int | None,
    'script_type': str | None,
    'input_type': str | None,
    'script_path': str | None,
    'script_abs': str | None,
    'script_written': str | None,
    'database_name': str | None,
    'active': bool | None,
    'manual_only': bool | None,
    'repeat_interval': int | None,
    'output': dict[str, Any] | None,
    'replaced': bool | None,
    'replaced_fields': list[dict[str, Any]] | None,
    'logins_at_new_address': list[dict[str, Any]] | None,
    'files_written': list[Any] | None,
    'next': list[Any] | None,
    'warnings': list[Any] | None,
}, total=False)


#: A stored password that is now sent to an address it was not sent to before.
LoginAtNewAddressAnswer = TypedDict('LoginAtNewAddressAnswer', {
    'password_ref': Required[str],
    'server_id': Required[str],
    'address': Required[str],
    'served_before': Required[str],
}, total=False)


#: One value a registrar replaced: where it stood, what it was, what it is now.
ReplacedFieldAnswer = TypedDict('ReplacedFieldAnswer', {
    'record': Required[str],
    'field': Required[str],
    'was': Required[str],
    'now': Required[str | None],
}, total=False)


#: A config record changed in place, field by field. (app-command-set, metric-toggle, metric-severity, instance-active, metric-env)
ConfigEditAnswer = TypedDict('ConfigEditAnswer', {
    'ok': bool | None,
    'app_code': str | None,
    'server_id': str | None,
    'scope': str | None,
    'enabled': bool | None,
    'active': bool | None,
    'metric_code': str | None,
    'metric_item': str | None,
    'severity_map': dict[str, Any] | None,
    'changed': bool | None,
    'changes': list[Any] | None,
    'written': bool | None,
    'file': str | None,
    'warnings': list[Any] | None,
    'message': str | None,
    'items': list[dict[str, Any]] | None,
    'collector_env': dict[str, Any] | None,
}, total=False)


#: One secret written into the encrypted store. (secret-set)
SecretSetAnswer = TypedDict('SecretSetAnswer', {
    'ref': str | None,
    'store': str | None,
    'written': bool | None,
    'plaintext_source': dict[str, Any],
}, total=False)


#: One secret removed from the encrypted store (and the plaintext source). (secret-remove)
SecretRemoveAnswer = TypedDict('SecretRemoveAnswer', {
    'ref': str | None,
    'store': str | None,
    'removed': bool | None,
    'plaintext_removed': bool | None,
}, total=False)


#: One SSH private key sealed: its public half and where its passphrase is (never the value). (seal-ssh-key)
SealSshKeyAnswer = TypedDict('SealSshKeyAnswer', {
    'key_file': str | None,
    'passphrase_ref': str | None,
    'generated': bool | None,
    'public_key': str | None,
    'fingerprint': str | None,
    'registry': str | None,
    'store': str | None,
}, total=False)


#: What sealed-file did: the tree it made, or the file it sealed, opened or checked - paths, SHA-256 and size, never a file's content. (sealed-file)
SealedFileAnswer = TypedDict('SealedFileAnswer', {
    'action': str | None,
    'root': str | None,
    'manifest': str | None,
    'format': str | None,
    'identity_ref': str | None,
    'recipient': str | None,
    'recovery_recipients': list[str] | None,
    'path': str | None,
    'sealed_path': str | None,
    'sha256': str | None,
    'size_bytes': int | None,
    'recipients': int | None,
    'out': str | None,
    'tree': str | None,
    'files': int | None,
    'kept_as_is': list[str] | None,
    'listing_sha256': str | None,
    'identity_reused': bool | None,
    'sealed': int | None,
    'already_sealed': int | None,
    'left': int | None,
    'proved': int | None,
    'failed': list[str] | None,
    'failed_count': int | None,
}, total=False)


#: One record of a data/*.json list to remove, found by its fields; a plan unless apply. (entry-remove)
EntryRemoveRequest = TypedDict('EntryRemoveRequest', {
    'data_dir': str | None,
    'file': Required[str | None],
    'match': Required[dict[str, Any] | None],
    'apply': bool | None,
}, total=False)


#: One record removed - or the plan to - and nothing names it. (entry-remove)
EntryRemoveAnswer = TypedDict('EntryRemoveAnswer', {
    'command': str | None,
    'file': str | None,
    'record': str | None,
    'pointers': list[Any] | None,
    'applied': bool | None,
    'removed': bool | None,
    'list': str | None,
}, total=False)


#: One login of users.json to remove, by its credential_name; a plan unless apply. (credential-remove)
CredentialRemoveRequest = TypedDict('CredentialRemoveRequest', {
    'data_dir': str | None,
    'credential_name': Required[str | None],
    'server_id': str | None,
    'apply': bool | None,
}, total=False)


#: One login removed - or the plan to - and its group with its last login. (credential-remove)
CredentialRemoveAnswer = TypedDict('CredentialRemoveAnswer', {
    'command': str | None,
    'file': str | None,
    'record': str | None,
    'pointers': list[Any] | None,
    'applied': bool | None,
    'removed': bool | None,
    'section': str | None,
    'server_id': str | None,
    'group_goes': bool | None,
    'group_removed': bool | None,
    'password_ref': str | None,
}, total=False)


#: One server's record of db_instances.json to remove; a plan unless apply. (instance-remove)
InstanceRemoveRequest = TypedDict('InstanceRemoveRequest', {
    'data_dir': str | None,
    'server_id': Required[str | None],
    'apply': bool | None,
}, total=False)


#: One server's record removed - or the plan to - and nothing names it. (instance-remove)
InstanceRemoveAnswer = TypedDict('InstanceRemoveAnswer', {
    'command': str | None,
    'file': str | None,
    'record': str | None,
    'pointers': list[Any] | None,
    'applied': bool | None,
    'removed': bool | None,
    'next': str | None,
}, total=False)


#: One server to take off the report's canonical inventory; a plan unless apply. (report-server-remove)
ReportServerRemoveRequest = TypedDict('ReportServerRemoveRequest', {
    'data_dir': str | None,
    'server_id': Required[str | None],
    'inventory': str | None,
    'apply': bool | None,
}, total=False)


#: One server taken off the report's inventory - or the plan to. (report-server-remove)
ReportServerRemoveAnswer = TypedDict('ReportServerRemoveAnswer', {
    'command': str | None,
    'file': str | None,
    'record': str | None,
    'pointers': list[Any] | None,
    'applied': bool | None,
    'removed': bool | None,
    'list': str | None,
    'servers_left': int | None,
}, total=False)


#: The AI assistant's key stored, and the assistant switched on. (ai-key)
AiKeyAnswer = TypedDict('AiKeyAnswer', {
    'ref': str | None,
    'written': bool | None,
    'replaced': bool | None,
    'enabled': bool | None,
    'settings_file': str | None,
    'store': str | None,
    'next': str | None,
    'warnings': list[str] | None,
}, total=False)


#: The dbabrain key stored: where, whether it replaced one, and what it holds (never the key itself). (key-request, key-renew)
KeyRequestAnswer = TypedDict('KeyRequestAnswer', {
    'ref': str | None,
    'store': str | None,
    'replaced': bool | None,
    'key': dict[str, Any] | None,
    'state': str | None,
}, total=False)


#: Where this node's dbabrain key stands, whether it may link the node, and dbabrain.dev's answer about the key. (key-status)
KeyStatusAnswer = TypedDict('KeyStatusAnswer', {
    'standing': dict[str, Any] | None,
    'online': dict[str, Any] | None,
    'features': dict[str, Any] | None,
    'how_to_get': str | None,
}, total=False)


#: What a statement returned, and what it ran against. (run-sql)
RunSqlAnswer = TypedDict('RunSqlAnswer', {
    'ok': bool | None,
    'server_id': str | None,
    'database_name': str | None,
    'credential_name': str | None,
    'username': str | None,
    'target_profile': dict[str, Any] | None,
    'tool': dict[str, Any] | None,
    'columns': list[Any] | None,
    'rows': list[Any] | None,
    'row_count': int | None,
    'affected_rows': int | None,
    'truncated': bool | None,
    'result_sets': list[Any] | None,
    'result_sets_truncated': bool | None,
    'committed': bool | None,
    'read_only_by': str | None,
    'warnings': list[Any] | None,
    'transport': str | None,
    'via': str | None,
    'login': str | None,
    'client': str | None,
    'db_version': str,
}, total=False)


#: What every MCP tool answers around its data: the envelope each tool's own answer extends.
McpAnswerAnswer = TypedDict('McpAnswerAnswer', {
    'untrusted': str | None,
    'success': Required[bool],
    'message': str | None,
    'error': str | None,
    'error_kind': str | None,
    'metrics': dict[str, Any] | None,
    'warning': str | None,
}, total=False)


#: What run-select takes over MCP: one SELECT on one server the node's inventory names, always rolled back - a change goes through run-sql-write - and how its rows come back.
McpRunSelectRequest = TypedDict('McpRunSelectRequest', {
    'server_id': Required[str],
    'sql_text': str | None,
    'sql_file': str | None,
    'format': str | None,
    'output_path': str | None,
    'database_name': str | None,
    'params': list[Any] | None,
    'named_params': dict[str, Any] | None,
    'capture': str | None,
    'max_rows': int | None,
    'max_result_sets': int | None,
    'connect_timeout_seconds': int | None,
    'timeout_seconds': int | None,
}, total=False)


#: What run-select answers when its statement ran and its format is json.
McpRunSelectAnswer = TypedDict('McpRunSelectAnswer', {
    'untrusted': Required[str],
    'operation': Required[str],
    'message': Required[str],
    'data': Required[dict[str, Any]],
    'metrics': Required[dict[str, Any]],
}, total=False)


#: What a run-select statement returned, and where it ran.
McpRunSelectDataAnswer = TypedDict('McpRunSelectDataAnswer', {
    'server_id': Required[str],
    'database_name': Required[str],
    'columns': list[str] | None,
    'rows': list[Any] | None,
    'truncated': bool | None,
    'result_sets': list[Any] | None,
    'result_sets_truncated': bool | None,
    'row_count': Required[int],
    'affected_rows': Required[int],
    'committed': Required[bool],
    'read_only_by': str | None,
    'warnings': list[str] | None,
    'via': str | None,
    'login': str | None,
    'client': str | None,
}, total=False)


#: One result set of a run-select answer.
McpRunSelectResultSetAnswer = TypedDict('McpRunSelectResultSetAnswer', {
    'columns': Required[list[str]],
    'rows': Required[list[Any]],
    'row_count': int | None,
    'truncated': Required[bool],
}, total=False)


#: The counts of a run-select answer.
McpRunSelectMetricsAnswer = TypedDict('McpRunSelectMetricsAnswer', {
    'row_count': Required[int],
    'affected_rows': Required[int],
    'result_sets': Required[int],
}, total=False)


#: What run-select answers when its statement ran and its format is not json: the rows as text, or the workbook it wrote.
McpRunSelectRenderedAnswer = TypedDict('McpRunSelectRenderedAnswer', {
    'untrusted': Required[str],
    'operation': Required[str],
    'output': str | None,
    'file': dict[str, Any] | None,
    'stderr': str | None,
}, total=False)


#: The workbook a run-select of format xlsx wrote.
McpRunSelectFileAnswer = TypedDict('McpRunSelectFileAnswer', {
    'output_path': Required[str],
    'bytes': Required[int],
    'row_count': Required[int],
    'truncated_cells': Required[int],
    'note': str | None,
}, total=False)


#: What list-targets answers when it succeeded: list-targets's answer, as the node sends it.
McpListTargetsAnswer = TypedDict('McpListTargetsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What list-objects databases answers when it succeeded: list-databases's answer, as the node sends it.
McpListObjectsDatabasesAnswer = TypedDict('McpListObjectsDatabasesAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What list-objects schemas answers when it succeeded: list-schemas's answer, as the node sends it.
McpListObjectsSchemasAnswer = TypedDict('McpListObjectsSchemasAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What list-objects jobs answers when it succeeded: list-jobs's answer, as the node sends it.
McpListObjectsJobsAnswer = TypedDict('McpListObjectsJobsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What list-files folder answers when it succeeded: list-files's answer, as the node sends it.
McpListFilesFolderAnswer = TypedDict('McpListFilesFolderAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What list-files share-folder answers when it succeeded: smb-list's answer, as the node sends it.
McpListFilesShareFolderAnswer = TypedDict('McpListFilesShareFolderAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What list-files backup-sets answers when it succeeded: list-backup-files's answer, as the node sends it.
McpListFilesBackupSetsAnswer = TypedDict('McpListFilesBackupSetsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What list-files prune-plan answers when it succeeded: prune-backup-files's answer, as the node sends it.
McpListFilesPrunePlanAnswer = TypedDict('McpListFilesPrunePlanAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-instance status answers when it succeeded: db-status's answer, as the node sends it.
McpReadInstanceStatusAnswer = TypedDict('McpReadInstanceStatusAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-instance requests / blocking / waits / top-queries / deadlocks / errorlog answer when they succeeded: db-activity's answer, as the node sends it.
McpReadInstanceActivityAnswer = TypedDict('McpReadInstanceActivityAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-instance transactions answers when it succeeded: trace-session's answer, as the node sends it.
McpReadInstanceTransactionsAnswer = TypedDict('McpReadInstanceTransactionsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-object table answers when it succeeded: table-info's answer, as the node sends it.
McpReadObjectTableAnswer = TypedDict('McpReadObjectTableAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-object source answers when it succeeded: object-source's answer, as the node sends it.
McpReadObjectSourceAnswer = TypedDict('McpReadObjectSourceAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-query-plan answers when it succeeded: query-plan's answer, as the node sends it.
McpReadQueryPlanAnswer = TypedDict('McpReadQueryPlanAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-file content answers when it succeeded: read-file's answer, as the node sends it.
McpReadFileContentAnswer = TypedDict('McpReadFileContentAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-file sha256 answers when it succeeded: file-checksum's answer, as the node sends it.
McpReadFileSha256Answer = TypedDict('McpReadFileSha256Answer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-host facts answers when it succeeded: host-facts's answer, as the node sends it.
McpReadHostFactsAnswer = TypedDict('McpReadHostFactsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-host ports answers when it succeeded: probe-host's answer, as the node sends it.
McpReadHostPortsAnswer = TypedDict('McpReadHostPortsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-node status answers when it succeeded: self-status's answer, as the node sends it.
McpReadNodeStatusAnswer = TypedDict('McpReadNodeStatusAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-node key answers when it succeeded: key-status's answer, as the node sends it.
McpReadNodeKeyAnswer = TypedDict('McpReadNodeKeyAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-config-reference answers when it succeeded: describe-object's answer, as the node sends it.
McpReadConfigReferenceAnswer = TypedDict('McpReadConfigReferenceAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What read-guide answers when it succeeded: guide's answer, as the node sends it.
McpReadGuideAnswer = TypedDict('McpReadGuideAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-config objects answers when it succeeded: check-objects's answer, as the node sends it.
McpCheckConfigObjectsAnswer = TypedDict('McpCheckConfigObjectsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-config references answers when it succeeded: check-references's answer, as the node sends it.
McpCheckConfigReferencesAnswer = TypedDict('McpCheckConfigReferencesAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-config credentials answers when it succeeded: check-credentials's answer, as the node sends it.
McpCheckConfigCredentialsAnswer = TypedDict('McpCheckConfigCredentialsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-config secrets answers when it succeeded: check-secret's answer, as the node sends it.
McpCheckConfigSecretsAnswer = TypedDict('McpCheckConfigSecretsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-config secret-literals answers when it succeeded: check-secret-literals's answer, as the node sends it.
McpCheckConfigSecretLiteralsAnswer = TypedDict('McpCheckConfigSecretLiteralsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-config identifiers answers when it succeeded: check-identifiers's answer, as the node sends it.
McpCheckConfigIdentifiersAnswer = TypedDict('McpCheckConfigIdentifiersAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-instance metadata answers when it succeeded: sqlserver-verify-instance's answer, as the node sends it.
McpCheckInstanceMetadataAnswer = TypedDict('McpCheckInstanceMetadataAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-instance patch-precheck answers when it succeeded: sqlserver-precheck's answer, as the node sends it.
McpCheckInstancePatchPrecheckAnswer = TypedDict('McpCheckInstancePatchPrecheckAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-instance patch-build answers when it succeeded: sqlserver-verify-build's answer, as the node sends it.
McpCheckInstancePatchBuildAnswer = TypedDict('McpCheckInstancePatchBuildAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What check-instance compare-databases answers when it succeeded: compare-databases's answer, as the node sends it.
McpCheckInstanceCompareDatabasesAnswer = TypedDict('McpCheckInstanceCompareDatabasesAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What run-sql-script answers when it succeeded: run-sqlcmd's answer, as the node sends it.
McpRunSqlScriptAnswer = TypedDict('McpRunSqlScriptAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What run-cmd answers when it succeeded: run-cmd's answer, as the node sends it.
McpRunCmdAnswer = TypedDict('McpRunCmdAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What run-backup stop answers when it succeeded: backup-stop's answer, as the node sends it.
McpRunBackupStopAnswer = TypedDict('McpRunBackupStopAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What run-backup start answers when it succeeded: backup-database's answer, as the node sends it.
McpRunBackupStartAnswer = TypedDict('McpRunBackupStartAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-staging finish answers when it succeeded: finish-staging's answer, as the node sends it.
McpManageStagingFinishAnswer = TypedDict('McpManageStagingFinishAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-staging prepare answers when it succeeded: prepare-staging's answer, as the node sends it.
McpManageStagingPrepareAnswer = TypedDict('McpManageStagingPrepareAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-instance remove answers when it succeeded: instance-remove's answer, as the node sends it.
McpManageInstanceRemoveAnswer = TypedDict('McpManageInstanceRemoveAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-instance remove-from-report answers when it succeeded: report-server-remove's answer, as the node sends it.
McpManageInstanceRemoveFromReportAnswer = TypedDict('McpManageInstanceRemoveFromReportAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-instance set-active answers when it succeeded: instance-active's answer, as the node sends it.
McpManageInstanceSetActiveAnswer = TypedDict('McpManageInstanceSetActiveAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-instance add answers when it succeeded: instance-add's answer, as the node sends it.
McpManageInstanceAddAnswer = TypedDict('McpManageInstanceAddAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-credential rotate-password answers when it succeeded: rotate-password's answer, as the node sends it.
McpManageCredentialRotatePasswordAnswer = TypedDict('McpManageCredentialRotatePasswordAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-credential remove answers when it succeeded: credential-remove's answer, as the node sends it.
McpManageCredentialRemoveAnswer = TypedDict('McpManageCredentialRemoveAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-credential add-host-login answers when it succeeded: remote-credential-add's answer, as the node sends it.
McpManageCredentialAddHostLoginAnswer = TypedDict('McpManageCredentialAddHostLoginAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-credential add-share-login answers when it succeeded: smb-credential's answer, as the node sends it.
McpManageCredentialAddShareLoginAnswer = TypedDict('McpManageCredentialAddShareLoginAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-credential seal-ssh-key answers when it succeeded: seal-ssh-key's answer, as the node sends it.
McpManageCredentialSealSshKeyAnswer = TypedDict('McpManageCredentialSealSshKeyAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-sql-task add-command answers when it succeeded: sql-command-add's answer, as the node sends it.
McpManageSqlTaskAddCommandAnswer = TypedDict('McpManageSqlTaskAddCommandAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-sql-task add-target answers when it succeeded: sql-target-add's answer, as the node sends it.
McpManageSqlTaskAddTargetAnswer = TypedDict('McpManageSqlTaskAddTargetAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-metric switch answers when it succeeded: metric-toggle's answer, as the node sends it.
McpManageMetricSwitchAnswer = TypedDict('McpManageMetricSwitchAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-metric set-severity answers when it succeeded: metric-severity's answer, as the node sends it.
McpManageMetricSetSeverityAnswer = TypedDict('McpManageMetricSetSeverityAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-metric set-env answers when it succeeded: metric-env's answer, as the node sends it.
McpManageMetricSetEnvAnswer = TypedDict('McpManageMetricSetEnvAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-app-command set answers when it succeeded: app-command-set's answer, as the node sends it.
McpManageAppCommandSetAnswer = TypedDict('McpManageAppCommandSetAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-config remove-entry answers when it succeeded: entry-remove's answer, as the node sends it.
McpManageConfigRemoveEntryAnswer = TypedDict('McpManageConfigRemoveEntryAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-config upgrade answers when it succeeded: upgrade-config's answer, as the node sends it.
McpManageConfigUpgradeAnswer = TypedDict('McpManageConfigUpgradeAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-config standardize-names answers when it succeeded: standardize-field-names's answer, as the node sends it.
McpManageConfigStandardizeNamesAnswer = TypedDict('McpManageConfigStandardizeNamesAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-config lift-example answers when it succeeded: lift-example's answer, as the node sends it.
McpManageConfigLiftExampleAnswer = TypedDict('McpManageConfigLiftExampleAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-config encrypt-secrets answers when it succeeded: encrypt-secret's answer, as the node sends it.
McpManageConfigEncryptSecretsAnswer = TypedDict('McpManageConfigEncryptSecretsAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-host restart-host answers when it succeeded: host-restart's answer, as the node sends it.
McpManageHostRestartHostAnswer = TypedDict('McpManageHostRestartHostAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-host install-updates answers when it succeeded: host-updates's answer, as the node sends it.
McpManageHostInstallUpdatesAnswer = TypedDict('McpManageHostInstallUpdatesAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-host start-service / stop-service / restart-service answer when they succeeded: service-action's answer, as the node sends it.
McpManageHostServiceAnswer = TypedDict('McpManageHostServiceAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-job disable answers when it succeeded: disable-job's answer, as the node sends it.
McpManageJobDisableAnswer = TypedDict('McpManageJobDisableAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-job start answers when it succeeded: start-job's answer, as the node sends it.
McpManageJobStartAnswer = TypedDict('McpManageJobStartAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-lab-database move answers when it succeeded: move-db-docker's answer, as the node sends it.
McpManageLabDatabaseMoveAnswer = TypedDict('McpManageLabDatabaseMoveAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What manage-lab-database create answers when it succeeded: create-db-docker's answer, as the node sends it.
McpManageLabDatabaseCreateAnswer = TypedDict('McpManageLabDatabaseCreateAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What kill-session answers when it succeeded: kill-spid's answer, as the node sends it.
McpKillSessionAnswer = TypedDict('McpKillSessionAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What shrink-log answers when it succeeded: shrink-log's answer, as the node sends it.
McpShrinkLogAnswer = TypedDict('McpShrinkLogAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What apply-patch answers when it succeeded: sqlserver-apply-cu's answer, as the node sends it.
McpApplyPatchAnswer = TypedDict('McpApplyPatchAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What copy-schema answers when it succeeded: copy-schema's answer, as the node sends it.
McpCopySchemaAnswer = TypedDict('McpCopySchemaAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What copy-instance-metadata replay answers when it succeeded: sqlserver-replay-instance's answer, as the node sends it.
McpCopyInstanceMetadataReplayAnswer = TypedDict('McpCopyInstanceMetadataReplayAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What copy-instance-metadata export answers when it succeeded: sqlserver-export-instance's answer, as the node sends it.
McpCopyInstanceMetadataExportAnswer = TypedDict('McpCopyInstanceMetadataExportAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What copy-files direct answers when it succeeded: copy-files's answer, as the node sends it.
McpCopyFilesDirectAnswer = TypedDict('McpCopyFilesDirectAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What copy-files relay answers when it succeeded: relay-file's answer, as the node sends it.
McpCopyFilesRelayAnswer = TypedDict('McpCopyFilesRelayAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What send-file file answers when it succeeded: send-file's answer, as the node sends it.
McpSendFileFileAnswer = TypedDict('McpSendFileFileAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What send-file archive answers when it succeeded: push-file's answer, as the node sends it.
McpSendFileArchiveAnswer = TypedDict('McpSendFileArchiveAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What delete-files stray-file answers when it succeeded: delete-file's answer, as the node sends it.
McpDeleteFilesStrayFileAnswer = TypedDict('McpDeleteFilesStrayFileAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What delete-files verified answers when it succeeded: delete-verified-files's answer, as the node sends it.
McpDeleteFilesVerifiedAnswer = TypedDict('McpDeleteFilesVerifiedAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What delete-files empty-folders answers when it succeeded: delete-empty-folders's answer, as the node sends it.
McpDeleteFilesEmptyFoldersAnswer = TypedDict('McpDeleteFilesEmptyFoldersAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What delete-files share-file answers when it succeeded: smb-delete's answer, as the node sends it.
McpDeleteFilesShareFileAnswer = TypedDict('McpDeleteFilesShareFileAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What encrypt-file answers when it succeeded: encrypt-file's answer, as the node sends it.
McpEncryptFileAnswer = TypedDict('McpEncryptFileAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What request-key answers when it succeeded: key-request's answer, as the node sends it.
McpRequestKeyAnswer = TypedDict('McpRequestKeyAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What create-tool-root answers when it succeeded: init's answer, as the node sends it.
McpCreateToolRootAnswer = TypedDict('McpCreateToolRootAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What export-config answers when it succeeded: export-data's answer, as the node sends it.
McpExportConfigAnswer = TypedDict('McpExportConfigAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What import-config answers when it succeeded: import-data's answer, as the node sends it.
McpImportConfigAnswer = TypedDict('McpImportConfigAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What build-showcase answers when it succeeded: build-showcase's answer, as the node sends it.
McpBuildShowcaseAnswer = TypedDict('McpBuildShowcaseAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What build-inventory-summary answers when it succeeded: inventory-summary's answer, as the node sends it.
McpBuildInventorySummaryAnswer = TypedDict('McpBuildInventorySummaryAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: query-plan's answer as the node sends it: the summary, the plan document only with plan_xml.
McpReadQueryPlanDataAnswer = TypedDict('McpReadQueryPlanDataAnswer', {
    'plan_chars': int | None,
    'plan_note': str | None,
    'server_id': str | None,
    'db_type': str | None,
    'database_name': str | None,
    'format': str | None,
    'plan': str | None,
    'plan_truncated': bool | None,
    'estimated_cost': float | None,
    'estimated_rows': float | None,
    'top_operators': list[Any] | None,
    'missing_indexes': list[Any] | None,
}, total=False)


#: What run-sql-write answers with format json: what the statement did, and where.
McpRunSqlWriteAnswer = TypedDict('McpRunSqlWriteAnswer', {
    'operation': Required[str],
    'data': Required[dict[str, Any]],
}, total=False)


#: What run-sql-write answers with a format other than json: the result as text, or the workbook it wrote.
McpRunSqlWriteRenderedAnswer = TypedDict('McpRunSqlWriteRenderedAnswer', {
    'operation': Required[str],
    'untrusted': Required[str],
    'output': str | None,
    'file': dict[str, Any] | None,
    'stderr': str | None,
}, total=False)


#: What check-instance restore answers: the restore entry's plan, nothing restored.
McpCheckInstanceRestoreAnswer = TypedDict('McpCheckInstanceRestoreAnswer', {
    'untrusted': str | None,
    'success': Required[bool],
    'operation': Required[str],
    'restore_id': Required[str],
    'dry_run': Required[bool],
    'output': Required[str],
}, total=False)


#: What run-restore entry answers with dry_run true: the entry's plan, nothing restored.
McpRunRestoreEntryPlanAnswer = TypedDict('McpRunRestoreEntryPlanAnswer', {
    'untrusted': str | None,
    'success': Required[bool],
    'operation': Required[str],
    'restore_id': Required[str],
    'dry_run': Required[bool],
    'output': Required[str],
}, total=False)


#: What run-restore entry answers with dry_run false: the restore started on the node, and how to follow it.
McpRunRestoreEntryStartedAnswer = TypedDict('McpRunRestoreEntryStartedAnswer', {
    'success': Required[bool],
    'operation': Required[str],
    'restore_id': Required[str],
    'started': Required[bool],
    'pid': Required[int | None],
    'log': Required[str],
    'follow': Required[str],
    'message': Required[str],
}, total=False)


#: What read-store schema answers: the tables the caller may read with their columns, or one table's columns with their types.
McpReadStoreSchemaAnswer = TypedDict('McpReadStoreSchemaAnswer', {
    'untrusted': str | None,
    'tables': dict[str, Any] | None,
    'table': str | None,
    'columns': list[dict[str, Any]] | None,
}, total=False)


#: What read-store query answers: the rows of one read-only SELECT on the store.
McpReadStoreQueryAnswer = TypedDict('McpReadStoreQueryAnswer', {
    'untrusted': str | None,
    'columns': Required[list[str]],
    'rows': Required[list[Any]],
    'row_count': Required[int],
    'truncated': Required[bool],
}, total=False)


#: What a command operation answers when its request asked for a format other than json and the command printed text: the text, as it printed it.
McpPrintedTextAnswer = TypedDict('McpPrintedTextAnswer', {
    'operation': Required[str],
    'output': Required[str],
    'stderr': Required[str],
}, total=False)


#: What list-objects databases takes over MCP: the fields of list-databases's request it reads, and the server it runs on.
McpListObjectsDatabasesRequest = TypedDict('McpListObjectsDatabasesRequest', {
    'view': Required[str],
    'server_id': str | None,
    'include_system': bool | None,
    'timeout_seconds': int | None,
}, total=False)


#: What list-objects schemas takes over MCP: the fields of list-schemas's request it reads, and the server it runs on.
McpListObjectsSchemasRequest = TypedDict('McpListObjectsSchemasRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'include_system': bool | None,
    'timeout_seconds': int | None,
}, total=False)


#: What list-objects jobs takes over MCP: the fields of list-jobs's request it reads, and the server it runs on.
McpListObjectsJobsRequest = TypedDict('McpListObjectsJobsRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'enabled_only': bool | None,
    'timeout_seconds': int | None,
}, total=False)


#: What list-files folder takes over MCP: the fields of list-files's request it reads.
McpListFilesFolderRequest = TypedDict('McpListFilesFolderRequest', {
    'view': Required[str],
    'host': dict[str, Any] | None,
    'folder': Required[str],
    'max_files': int | None,
    'timeout_seconds': Required[int],
    'with_folders': bool | None,
}, total=False)


#: What list-files share-folder takes over MCP: the fields of smb-list's request it reads.
McpListFilesShareFolderRequest = TypedDict('McpListFilesShareFolderRequest', {
    'view': Required[str],
    'host': str | None,
    'share': str | None,
    'username': str | None,
    'domain': str | None,
    'backend': str | None,
    'min_protocol': str | None,
    'io_timeout_seconds': int | None,
    'timeout_seconds': int | None,
    'path': str | None,
    'recurse': bool | None,
    'suffixes': list[str] | None,
}, total=False)


#: What list-files backup-sets takes over MCP: the fields of list-backup-files's request it reads.
McpListFilesBackupSetsRequest = TypedDict('McpListFilesBackupSetsRequest', {
    'view': Required[str],
    'host': dict[str, Any] | None,
    'target': dict[str, Any] | None,
    'db_type': Required[str | None],
    'path': Required[str | None],
    'database_name': str | None,
    'kinds': list[str] | None,
    'latest': bool | None,
    'after': str | None,
    'before': str | None,
    'timeout_seconds': int | None,
    'wal_segments': bool | None,
}, total=False)


#: What list-files prune-plan takes over MCP: the fields of prune-backup-files's request it reads.
McpListFilesPrunePlanRequest = TypedDict('McpListFilesPrunePlanRequest', {
    'view': Required[str],
    'host': dict[str, Any] | None,
    'target': dict[str, Any] | None,
    'db_type': Required[str | None],
    'path': Required[str | None],
    'database_name': str | None,
    'kinds': list[str] | None,
    'latest': bool | None,
    'after': str | None,
    'before': str | None,
    'mode': str | None,
    'cleanup_retention': int | None,
    'timeout_seconds': int | None,
    'wal_segments': bool | None,
}, total=False)


#: What read-instance status takes over MCP: the fields of db-status's request it reads, and the server it runs on.
McpReadInstanceStatusRequest = TypedDict('McpReadInstanceStatusRequest', {
    'view': Required[str],
    'server_id': str | None,
    'depth': str | None,
    'database_name': str | None,
    'database_names': list[str] | None,
}, total=False)


#: What read-instance requests takes over MCP: the fields of db-activity's request it reads, and the server it runs on.
McpReadInstanceRequestsRequest = TypedDict('McpReadInstanceRequestsRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'max_rows': int | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-instance blocking takes over MCP: the fields of db-activity's request it reads, and the server it runs on.
McpReadInstanceBlockingRequest = TypedDict('McpReadInstanceBlockingRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'max_rows': int | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-instance waits takes over MCP: the fields of db-activity's request it reads, and the server it runs on.
McpReadInstanceWaitsRequest = TypedDict('McpReadInstanceWaitsRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'max_rows': int | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-instance top-queries takes over MCP: the fields of db-activity's request it reads, and the server it runs on.
McpReadInstanceTopQueriesRequest = TypedDict('McpReadInstanceTopQueriesRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'max_rows': int | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-instance deadlocks takes over MCP: the fields of db-activity's request it reads, and the server it runs on.
McpReadInstanceDeadlocksRequest = TypedDict('McpReadInstanceDeadlocksRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'max_rows': int | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-instance errorlog takes over MCP: the fields of db-activity's request it reads, and the server it runs on.
McpReadInstanceErrorlogRequest = TypedDict('McpReadInstanceErrorlogRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'max_rows': int | None,
    'log_number': int | None,
    'search': str | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-instance transactions takes over MCP: the fields of trace-session's request it reads, and the server it runs on.
McpReadInstanceTransactionsRequest = TypedDict('McpReadInstanceTransactionsRequest', {
    'view': Required[str],
    'server_id': str | None,
    'session_id': int | None,
    'blocking_only': bool | None,
    'min_tran_seconds': int | None,
    'timeout_seconds': int | None,
    'database_name': str | None,
}, total=False)


#: What read-object table takes over MCP: the fields of table-info's request it reads, and the server it runs on.
McpReadObjectTableRequest = TypedDict('McpReadObjectTableRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'object': str | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-object source takes over MCP: the fields of object-source's request it reads, and the server it runs on.
McpReadObjectSourceRequest = TypedDict('McpReadObjectSourceRequest', {
    'view': Required[str],
    'server_id': str | None,
    'database_name': str | None,
    'object': str | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-query-plan takes over MCP: the fields of query-plan's request it reads, and the server it runs on.
McpReadQueryPlanRequest = TypedDict('McpReadQueryPlanRequest', {
    'plan_xml': bool | None,
    'server_id': str | None,
    'database_name': str | None,
    'sql_text': str | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-file content takes over MCP: the fields of read-file's request it reads.
McpReadFileContentRequest = TypedDict('McpReadFileContentRequest', {
    'view': Required[str],
    'host': dict[str, Any] | None,
    'path': Required[str],
    'max_bytes': int | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-file sha256 takes over MCP: the fields of file-checksum's request it reads.
McpReadFileSha256Request = TypedDict('McpReadFileSha256Request', {
    'view': Required[str],
    'host': dict[str, Any] | None,
    'paths': list[str] | None,
    'algorithm': str | None,
    'timeout_seconds': Required[int],
    'folder': str | None,
    'include': list[str] | None,
    'container': str | None,
    'max_files': int | None,
}, total=False)


#: What read-host facts takes over MCP: the fields of host-facts's request it reads, and the server it runs on.
McpReadHostFactsRequest = TypedDict('McpReadHostFactsRequest', {
    'view': Required[str],
    'wait': dict[str, Any] | None,
    'server_id': str | None,
    'platform': str | None,
    'services': list[str] | None,
    'evidence': str | None,
}, total=False)


#: What read-host ports takes over MCP: the fields of probe-host's request it reads, and the server it runs on.
McpReadHostPortsRequest = TypedDict('McpReadHostPortsRequest', {
    'view': Required[str],
    'host': str | None,
    'server_id': str | None,
    'ports': list[Any] | None,
    'timeout_seconds': int | None,
}, total=False)


#: What read-node status takes over MCP: the fields of self-status's request it reads.
McpReadNodeStatusRequest = TypedDict('McpReadNodeStatusRequest', {
    'view': Required[str],
    'format': str | None,
    'last_runs': dict[str, Any] | None,
    'store_error': str | None,
}, total=False)


#: What read-node key takes over MCP: the fields of key-status's request it reads.
McpReadNodeKeyRequest = TypedDict('McpReadNodeKeyRequest', {
    'view': Required[str],
    'online': bool | None,
}, total=False)


#: What check-config objects takes over MCP: the fields of check-objects's request it reads.
McpCheckConfigObjectsRequest = TypedDict('McpCheckConfigObjectsRequest', {
    'check': Required[str],
    'data_dir': str | None,
    'format': str | None,
}, total=False)


#: What check-config references takes over MCP: the fields of check-references's request it reads.
McpCheckConfigReferencesRequest = TypedDict('McpCheckConfigReferencesRequest', {
    'check': Required[str],
    'data_dir': str | None,
    'format': str | None,
}, total=False)


#: What check-config credentials takes over MCP: the fields of check-credentials's request it reads.
McpCheckConfigCredentialsRequest = TypedDict('McpCheckConfigCredentialsRequest', {
    'check': Required[str],
    'data_dir': str | None,
    'format': str | None,
}, total=False)


#: What check-config secrets takes over MCP: the fields of check-secret's request it reads.
McpCheckConfigSecretsRequest = TypedDict('McpCheckConfigSecretsRequest', {
    'check': Required[str],
    'refs': list[str] | None,
    'match': str | None,
    'timeout_seconds': int | None,
}, total=False)


#: What check-config secret-literals takes over MCP: the fields of check-secret-literals's request it reads.
McpCheckConfigSecretLiteralsRequest = TypedDict('McpCheckConfigSecretLiteralsRequest', {
    'check': Required[str],
    'root': str | None,
    'paths': list[str] | None,
    'store': str | None,
}, total=False)


#: What check-config identifiers takes over MCP: the fields of check-identifiers's request it reads.
McpCheckConfigIdentifiersRequest = TypedDict('McpCheckConfigIdentifiersRequest', {
    'check': Required[str],
    'root': str | None,
    'paths': list[str] | None,
    'allow': list[str] | None,
    'extensions': list[str] | None,
    'extra_terms': list[str] | None,
    'from_inventory': bool | None,
    'max_examples': int | None,
}, total=False)


#: What check-instance metadata takes over MCP: the fields of sqlserver-verify-instance's request it reads, and the server it runs on.
McpCheckInstanceMetadataRequest = TypedDict('McpCheckInstanceMetadataRequest', {
    'check': Required[str],
    'server_id': str | None,
    'bundle_dir': str | None,
}, total=False)


#: What check-instance patch-precheck takes over MCP: the fields of sqlserver-precheck's request it reads, and the server it runs on.
McpCheckInstancePatchPrecheckRequest = TypedDict('McpCheckInstancePatchPrecheckRequest', {
    'check': Required[str],
    'server_id': str | None,
    'instance_name': str | None,
    'installer': str | None,
    'installer_sha256': str | None,
    'skip_hash': bool | None,
    'expected_build': str | None,
    'registry_key': str | None,
    'setup_account': str | None,
    'window': dict[str, Any] | None,
    'ignore_window': bool | None,
}, total=False)


#: What check-instance patch-build takes over MCP: the fields of sqlserver-verify-build's request it reads, and the server it runs on.
McpCheckInstancePatchBuildRequest = TypedDict('McpCheckInstancePatchBuildRequest', {
    'check': Required[str],
    'server_id': str | None,
    'instance_name': str | None,
    'expected_build': str | None,
    'registry_key': str | None,
}, total=False)


#: What check-instance compare-databases takes over MCP: the fields of compare-databases's request it reads.
McpCheckInstanceCompareDatabasesRequest = TypedDict('McpCheckInstanceCompareDatabasesRequest', {
    'check': Required[str],
    'source': Required[dict[str, Any]],
    'destination': Required[dict[str, Any]],
    'tables': list[str] | None,
    'exact': bool | None,
    'timeout_seconds': int | None,
}, total=False)


#: What run-sql-write takes over MCP: the fields of run-sql's request it reads, and the server it runs on.
McpRunSqlWriteRequest = TypedDict('McpRunSqlWriteRequest', {
    'server_id': str | None,
    'sql_text': str | None,
    'sql_file': str | None,
    'database_name': str | None,
    'profile': dict[str, Any] | None,
    'driver': str | None,
    'oracle_client_mode': str | None,
    'params': list[Any] | None,
    'define': dict[str, Any] | None,
    'defines': dict[str, Any] | None,
    'prelude': str | None,
    'named_params': dict[str, Any] | None,
    'autocommit': bool | None,
    'commit': bool | None,
    'capture': str | None,
    'max_rows': int | None,
    'max_result_sets': int | None,
    'connect_timeout_seconds': int | None,
    'timeout_seconds': int | None,
    'output_path': str | None,
    'format': str | None,
}, total=False)


#: What run-sql-script takes over MCP: the fields of run-sqlcmd's request it reads.
McpRunSqlScriptRequest = TypedDict('McpRunSqlScriptRequest', {
    'host': dict[str, Any] | None,
    'sql': Required[str | None],
    'instance': str | None,
    'sqlcmd_path': str | None,
    'container': str | None,
    'username': str | None,
    'login_timeout_seconds': int | None,
    'query_timeout_seconds': int | None,
    'timeout_seconds': int | None,
    'via': str | None,
    'db_type': str | None,
    'database_name': str | None,
    'client_path': str | None,
    'role': str | None,
}, total=False)


#: What run-cmd takes over MCP: the fields of run-cmd's request it reads, and the server it runs on.
McpRunCmdRequest = TypedDict('McpRunCmdRequest', {
    'confirm': str | None,
    'server_id': str | None,
    'platform': str | None,
    'profile': dict[str, Any] | None,
    'command': str | None,
    'script': str | None,
    'stdin': str | None,
    'sudo': bool | None,
    'timeout_seconds': int | None,
    'format': str | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
}, total=False)


#: What run-backup stop takes over MCP: the fields of backup-stop's request it reads.
McpRunBackupStopRequest = TypedDict('McpRunBackupStopRequest', {
    'operation': Required[str],
    'host': dict[str, Any] | None,
    'run_tag': Required[str | None],
    'db_type': Required[str | None],
    'env': dict[str, Any] | None,
    'timeout_seconds': Required[int],
}, total=False)


#: What run-backup start takes over MCP: the fields of backup-database's request it reads.
McpRunBackupStartRequest = TypedDict('McpRunBackupStartRequest', {
    'operation': Required[str],
    'host': dict[str, Any] | None,
    'db_type': Required[str | None],
    'label': str | None,
    'level': str | None,
    'script': str | None,
    'script_path': str | None,
    'env': dict[str, Any] | None,
    'timeout': Required[int],
    'hash_timeout_seconds': Required[int],
    'dry_run': bool | None,
}, total=False)


#: What manage-staging finish takes over MCP: the fields of finish-staging's request it reads.
McpManageStagingFinishRequest = TypedDict('McpManageStagingFinishRequest', {
    'operation': Required[str],
    'target': Required[dict[str, Any] | None],
    'target_dir': Required[str | None],
    'files': list[Any] | None,
    'open_for_engine': bool | None,
}, total=False)


#: What manage-staging prepare takes over MCP: the fields of prepare-staging's request it reads.
McpManageStagingPrepareRequest = TypedDict('McpManageStagingPrepareRequest', {
    'operation': Required[str],
    'source': dict[str, Any] | None,
    'target': dict[str, Any] | None,
    'source_dir': str | None,
    'target_dir': str | None,
    'chain': dict[str, Any] | None,
    'include': list[str] | None,
    'window_hours': float | None,
    'make_readable': bool | None,
    'space_check': dict[str, Any] | None,
    'staging_marker': str | None,
    'replace': list[str] | None,
    'plan_only': bool | None,
    'incoming': list[Any] | None,
    'dry_run': bool | None,
}, total=False)


#: What manage-instance remove takes over MCP: the fields of instance-remove's request it reads, and the server it runs on.
McpManageInstanceRemoveRequest = TypedDict('McpManageInstanceRemoveRequest', {
    'operation': Required[str],
    'data_dir': str | None,
    'server_id': Required[str | None],
    'apply': bool | None,
}, total=False)


#: What manage-instance remove-from-report takes over MCP: the fields of report-server-remove's request it reads, and the server it runs on.
McpManageInstanceRemoveFromReportRequest = TypedDict('McpManageInstanceRemoveFromReportRequest', {
    'operation': Required[str],
    'data_dir': str | None,
    'server_id': Required[str | None],
    'inventory': str | None,
    'apply': bool | None,
}, total=False)


#: What manage-instance set-active takes over MCP: the fields of instance-active's request it reads, and the server it runs on.
McpManageInstanceSetActiveRequest = TypedDict('McpManageInstanceSetActiveRequest', {
    'operation': Required[str],
    'server_id': Required[str],
    'active': Required[bool],
    'data_dir': str | None,
}, total=False)


#: What manage-instance add takes over MCP: the fields of instance-add's request it reads, and the server it runs on.
McpManageInstanceAddRequest = TypedDict('McpManageInstanceAddRequest', {
    'operation': Required[str],
    'server_id': Required[str | None],
    'db_type': Required[str | None],
    'ip': Required[str | None],
    'site': Required[str],
    'environment': Required[str],
    'port': int | None,
    'service_name': str | None,
    'database_name': str | None,
    'username': str | None,
    'password_ref': str | None,
    'credential_name': str | None,
    'role': str | None,
    'replace': bool | None,
    'active': bool | None,
    'keep_default': bool | None,
    'instance_name': str | None,
    'sid': str | None,
    'major_version': int | None,
    'server_name': str | None,
    'os': str | None,
    'platform': str | None,
    'owner': str | None,
    'oracle_home': str | None,
    'pg_bin_dir': str | None,
    'pg_data_dir': str | None,
    'container_name': str | None,
    'note': str | None,
}, total=False)


#: What manage-credential rotate-password takes over MCP: the fields of rotate-password's request it reads.
McpManageCredentialRotatePasswordRequest = TypedDict('McpManageCredentialRotatePasswordRequest', {
    'operation': Required[str],
    'confirm': str | None,
    'refs': list[str] | None,
    'match': str | None,
    'host_overrides': dict[str, Any] | None,
    'password_length': int | None,
    'plaintext_store': str | None,
    'dry_run': bool | None,
    'timeout_seconds': int | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What manage-credential remove takes over MCP: the fields of credential-remove's request it reads, and the server it runs on.
McpManageCredentialRemoveRequest = TypedDict('McpManageCredentialRemoveRequest', {
    'operation': Required[str],
    'data_dir': str | None,
    'credential_name': Required[str | None],
    'server_id': str | None,
    'apply': bool | None,
}, total=False)


#: What manage-credential add-host-login takes over MCP: the fields of remote-credential-add's request it reads, and the server it runs on.
McpManageCredentialAddHostLoginRequest = TypedDict('McpManageCredentialAddHostLoginRequest', {
    'operation': Required[str],
    'server_id': Required[str | None],
    'host': str | None,
    'server_description': str | None,
    'username': Required[str | None],
    'password_ref': str | None,
    'auth_type': str | None,
    'key_file': str | None,
    'credential_name': str | None,
    'role': str | None,
    'account_owner': str | None,
    'note': str | None,
    'method': str | None,
    'platform': str | None,
    'port': int | None,
    'shell': str | None,
    'ssl': bool | None,
    'enabled': bool | None,
    'replace': bool | None,
}, total=False)


#: What manage-credential add-share-login takes over MCP: the fields of smb-credential's request it reads.
McpManageCredentialAddShareLoginRequest = TypedDict('McpManageCredentialAddShareLoginRequest', {
    'operation': Required[str],
    'username': str | None,
    'domain': str | None,
    'target': str | None,
}, total=False)


#: What manage-credential seal-ssh-key takes over MCP: the fields of seal-ssh-key's request it reads.
McpManageCredentialSealSshKeyRequest = TypedDict('McpManageCredentialSealSshKeyRequest', {
    'operation': Required[str],
    'key_file': Required[str | None],
    'passphrase_ref': Required[str | None],
    'generate': bool | None,
    'comment': str | None,
    'also_plaintext': bool | None,
}, total=False)


#: What manage-sql-task add-command takes over MCP: the fields of sql-command-add's request it reads.
McpManageSqlTaskAddCommandRequest = TypedDict('McpManageSqlTaskAddCommandRequest', {
    'operation': Required[str],
    'display_name': Required[str | None],
    'db_type': Required[str | None],
    'sql_id': int | None,
    'sql_code': str | None,
    'script_type': str | None,
    'script_path': str | None,
    'script_paths': list[str] | None,
    'final_script_paths': list[str] | None,
    'sql_text': str | None,
    'version_from': str | None,
    'version_to': str | None,
    'parameters': list[Any] | None,
    'autocommit': bool | None,
    'progress_per_file': bool | None,
    'input_type': str | None,
    'input': dict[str, Any] | None,
    'active': bool | None,
    'note': str | None,
    'replace': bool | None,
}, total=False)


#: What manage-sql-task add-target takes over MCP: the fields of sql-target-add's request it reads, and the server it runs on.
McpManageSqlTaskAddTargetRequest = TypedDict('McpManageSqlTaskAddTargetRequest', {
    'operation': Required[str],
    'sql_id': Required[int | None],
    'server_id': Required[str | None],
    'target_no': int | None,
    'instance_name': str | None,
    'service_name': str | None,
    'database_name': str | None,
    'credential_name': Required[str],
    'time_window': dict[str, Any] | None,
    'manual_only': bool | None,
    'notify': dict[str, Any] | None,
    'logging_on_run': bool | None,
    'alert_on_error': bool | None,
    'logging_chat': str | None,
    'logging_chat_id': str | None,
    'error_chat': str | None,
    'error_chat_id': str | None,
    'output': dict[str, Any] | None,
    'output_chat': str | None,
    'output_chat_id': str | None,
    'output_max_rows': int | None,
    'active': bool | None,
    'note': str | None,
    'replace': bool | None,
}, total=False)


#: What manage-metric switch takes over MCP: the fields of metric-toggle's request it reads, and the server it runs on.
McpManageMetricSwitchRequest = TypedDict('McpManageMetricSwitchRequest', {
    'operation': Required[str],
    'server_id': Required[str | None],
    'scope': Required[str | None],
    'state': Required[str | None],
    'reason': str | None,
    'data_dir': str | None,
}, total=False)


#: What manage-metric set-severity takes over MCP: the fields of metric-severity's request it reads, and the server it runs on.
McpManageMetricSetSeverityRequest = TypedDict('McpManageMetricSetSeverityRequest', {
    'operation': Required[str],
    'server_id': str | None,
    'metric_code': str | None,
    'metric_item': str | None,
    'severity_map': dict[str, Any] | None,
    'note': str | None,
    'items': list[Any] | None,
    'data_dir': str | None,
}, total=False)


#: What manage-metric set-env takes over MCP: the fields of metric-env's request it reads, and the server it runs on.
McpManageMetricSetEnvRequest = TypedDict('McpManageMetricSetEnvRequest', {
    'operation': Required[str],
    'server_id': Required[str],
    'env': Required[dict[str, Any]],
    'metric_code': str | None,
    'data_dir': str | None,
}, total=False)


#: What manage-app-command set takes over MCP: the fields of app-command-set's request it reads.
McpManageAppCommandSetRequest = TypedDict('McpManageAppCommandSetRequest', {
    'operation': Required[str],
    'app_code': Required[str | None],
    'active': bool | None,
    'node_role': str | None,
    'run_mode': str | None,
    'max_parallel': int | None,
    'time_window': dict[str, Any] | None,
    'sort_order': int | None,
    'display_name': str | None,
    'note': str | None,
    'data_dir': str | None,
}, total=False)


#: What manage-config remove-entry takes over MCP: the fields of entry-remove's request it reads.
McpManageConfigRemoveEntryRequest = TypedDict('McpManageConfigRemoveEntryRequest', {
    'operation': Required[str],
    'data_dir': str | None,
    'file': Required[str | None],
    'match': Required[dict[str, Any] | None],
    'apply': bool | None,
}, total=False)


#: What manage-config upgrade takes over MCP: the fields of upgrade-config's request it reads.
McpManageConfigUpgradeRequest = TypedDict('McpManageConfigUpgradeRequest', {
    'operation': Required[str],
    'data_dir': str | None,
    'dry_run': bool | None,
    'steps': list[str] | None,
}, total=False)


#: What manage-config standardize-names takes over MCP: the fields of standardize-field-names's request it reads.
McpManageConfigStandardizeNamesRequest = TypedDict('McpManageConfigStandardizeNamesRequest', {
    'operation': Required[str],
    'data_dir': str | None,
    'dry_run': bool | None,
    'file': str | None,
}, total=False)


#: What manage-config lift-example takes over MCP: the fields of lift-example's request it reads.
McpManageConfigLiftExampleRequest = TypedDict('McpManageConfigLiftExampleRequest', {
    'operation': Required[str],
    'source': Required[str | None],
    'destination': str | None,
    'blank_keys': list[str] | None,
    'write': bool | None,
}, total=False)


#: What manage-config encrypt-secrets takes over MCP: the fields of encrypt-secret's request it reads.
McpManageConfigEncryptSecretsRequest = TypedDict('McpManageConfigEncryptSecretsRequest', {
    'operation': Required[str],
    'source': str | None,
    'dest': str | None,
    'force': bool | None,
    'format': str | None,
}, total=False)


#: What manage-host restart-host takes over MCP: the fields of host-restart's request it reads, and the server it runs on.
McpManageHostRestartHostRequest = TypedDict('McpManageHostRestartHostRequest', {
    'operation': Required[str],
    'wait': dict[str, Any] | None,
    'overrides': list[str] | None,
    'confirm': str | None,
    'server_id': str | None,
    'platform': str | None,
    'services': list[str] | None,
    'window': dict[str, Any] | None,
    'ignore_window': bool | None,
    'evidence': str | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What manage-host install-updates takes over MCP: the fields of host-updates's request it reads, and the server it runs on.
McpManageHostInstallUpdatesRequest = TypedDict('McpManageHostInstallUpdatesRequest', {
    'operation': Required[str],
    'wait': dict[str, Any] | None,
    'overrides': list[str] | None,
    'confirm': str | None,
    'server_id': str | None,
    'platform': str | None,
    'services': list[str] | None,
    'window': dict[str, Any] | None,
    'ignore_window': bool | None,
    'evidence': str | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'restart': bool | None,
    'confirm_target': str | None,
}, total=False)


#: What manage-host stop-service takes over MCP: the fields of host-service's request it reads, and the server it runs on.
McpManageHostStopServiceRequest = TypedDict('McpManageHostStopServiceRequest', {
    'operation': Required[str],
    'wait': dict[str, Any] | None,
    'confirm': str | None,
    'server_id': str | None,
    'platform': str | None,
    'services': list[str] | None,
    'evidence': str | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What manage-host restart-service takes over MCP: the fields of host-service's request it reads, and the server it runs on.
McpManageHostRestartServiceRequest = TypedDict('McpManageHostRestartServiceRequest', {
    'operation': Required[str],
    'wait': dict[str, Any] | None,
    'confirm': str | None,
    'server_id': str | None,
    'platform': str | None,
    'services': list[str] | None,
    'evidence': str | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What manage-host start-service takes over MCP: the fields of host-service's request it reads, and the server it runs on.
McpManageHostStartServiceRequest = TypedDict('McpManageHostStartServiceRequest', {
    'operation': Required[str],
    'wait': dict[str, Any] | None,
    'confirm': str | None,
    'server_id': str | None,
    'platform': str | None,
    'services': list[str] | None,
    'evidence': str | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What manage-job disable takes over MCP: the fields of disable-job's request it reads, and the server it runs on.
McpManageJobDisableRequest = TypedDict('McpManageJobDisableRequest', {
    'operation': Required[str],
    'confirm': str | None,
    'server_id': str | None,
    'database_name': str | None,
    'job_name': str | None,
    'timeout_seconds': int | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What manage-job start takes over MCP: the fields of start-job's request it reads, and the server it runs on.
McpManageJobStartRequest = TypedDict('McpManageJobStartRequest', {
    'operation': Required[str],
    'confirm': str | None,
    'server_id': str | None,
    'database_name': str | None,
    'job_name': str | None,
    'timeout_seconds': int | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What manage-lab-database move takes over MCP: the fields of move-db-docker's request it reads.
McpManageLabDatabaseMoveRequest = TypedDict('McpManageLabDatabaseMoveRequest', {
    'operation': Required[str],
    'source': Required[dict[str, Any] | None],
    'destination': Required[dict[str, Any] | None],
    'name': Required[str | None],
    'engine': Required[str | None],
    'containers_dir': Required[str | None],
    'dest_containers_dir': str | None,
    'stage_dir': str | None,
    'include_volumes': bool | None,
    'commit_container': bool | None,
    'stop_source': bool | None,
    'keep_stage': bool | None,
    'force': bool | None,
    'health_timeout': int | None,
    'dry_run': bool | None,
}, total=False)


#: What manage-lab-database create takes over MCP: the fields of create-db-docker's request it reads.
McpManageLabDatabaseCreateRequest = TypedDict('McpManageLabDatabaseCreateRequest', {
    'operation': Required[str],
    'remote': dict[str, Any] | None,
    'name': Required[str | None],
    'engine': Required[str | None],
    'version': Required[str | None],
    'mode': str | None,
    'replicas': int | None,
    'host_port': int | None,
    'password_ref': str | None,
    'backup_mount': str | None,
    'network_subnet': str | None,
    'data_host_dir': str | None,
    'run_as': str | None,
    'timezone': str | None,
    'containers_dir': Required[str | None],
    'worker_host': str | None,
    'install_docker': bool | None,
    'health_timeout': int | None,
    'force': bool | None,
    'dry_run': bool | None,
}, total=False)


#: What kill-session takes over MCP: the fields of kill-spid's request it reads, and the server it runs on.
McpKillSessionRequest = TypedDict('McpKillSessionRequest', {
    'confirm': str | None,
    'server_id': str | None,
    'session_id': int | None,
    'report_rollback': bool | None,
    'timeout_seconds': int | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What shrink-log takes over MCP: the fields of shrink-log's request it reads, and the server it runs on.
McpShrinkLogRequest = TypedDict('McpShrinkLogRequest', {
    'confirm': str | None,
    'server_id': str | None,
    'database_name': str | None,
    'size_mb': float | None,
    'timeout_seconds': int | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What apply-patch takes over MCP: the fields of sqlserver-apply-cu's request it reads, and the server it runs on.
McpApplyPatchRequest = TypedDict('McpApplyPatchRequest', {
    'confirm': str | None,
    'server_id': str | None,
    'instance_name': str | None,
    'kb': str | None,
    'installer': str | None,
    'installer_sha256': str | None,
    'skip_hash': bool | None,
    'expected_build': str | None,
    'registry_key': str | None,
    'setup_account': str | None,
    'window': dict[str, Any] | None,
    'ignore_window': bool | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: What copy-schema takes over MCP: the fields of copy-schema's request it reads, and the server it runs on.
McpCopySchemaRequest = TypedDict('McpCopySchemaRequest', {
    'source': Required[dict[str, Any]],
    'destination': Required[dict[str, Any]],
    'mode': str | None,
    'tables': list[str] | None,
    'include_tables': list[str] | None,
    'exclude_tables': list[str] | None,
    'modules': list[str] | None,
    'include_modules': list[str] | None,
    'exclude_modules': list[str] | None,
    'with_data': list[str] | None,
    'batch_size': int | None,
    'create_schema': bool | None,
    'skip_nonempty_tables': bool | None,
    'map_filegroups': dict[str, Any] | None,
    'partition_boundaries': str | None,
    'module_passes': int | None,
    'phases': list[str] | None,
    'plan': bool | None,
    'verify': bool | None,
    'keep_definer_rights': bool | None,
    'run_source_code': bool | None,
    'report_unsupported': bool | None,
    'assert_dest_instance': str | None,
    'lock_name': str | None,
    'lock_timeout_seconds': int | None,
    'timeout_seconds': int | None,
}, total=False)


#: What copy-instance-metadata replay takes over MCP: the fields of sqlserver-replay-instance's request it reads, and the server it runs on.
McpCopyInstanceMetadataReplayRequest = TypedDict('McpCopyInstanceMetadataReplayRequest', {
    'operation': Required[str],
    'confirm': str | None,
    'server_id': str | None,
    'bundle_dir': str | None,
    'include': list[str] | None,
    'phase': str | None,
    'on_missing_secret': str | None,
    'on_unsupported': str | None,
    'dry_run': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
}, total=False)


#: What copy-instance-metadata export takes over MCP: the fields of sqlserver-export-instance's request it reads, and the server it runs on.
McpCopyInstanceMetadataExportRequest = TypedDict('McpCopyInstanceMetadataExportRequest', {
    'operation': Required[str],
    'server_id': str | None,
    'output_dir': str | None,
    'include': list[str] | None,
    'secret_prefix': str | None,
}, total=False)


#: What copy-files direct takes over MCP: the fields of copy-files's request it reads.
McpCopyFilesDirectRequest = TypedDict('McpCopyFilesDirectRequest', {
    'operation': Required[str],
    'source': dict[str, Any] | None,
    'target': Required[dict[str, Any]],
    'source_share': dict[str, Any] | None,
    'files': Required[list[Any]],
    'overwrite': Required[bool],
    'timeout_seconds': Required[int],
    'stall_seconds': Required[int],
    'transfer': Required[str],
    'encrypt': dict[str, Any] | None,
}, total=False)


#: What copy-files relay takes over MCP: the fields of relay-file's request it reads.
McpCopyFilesRelayRequest = TypedDict('McpCopyFilesRelayRequest', {
    'operation': Required[str],
    'source': Required[dict[str, Any]],
    'destination': Required[dict[str, Any]],
    'overwrite': bool | None,
    'make_dirs': bool | None,
}, total=False)


#: What fetch-file file and send-file file take over MCP: one file, copied from or to a server's host.
McpCopyOneFileRequest = TypedDict('McpCopyOneFileRequest', {
    'operation': Required[str],
    'server_id': str | None,
    'remote_path': str | None,
    'local_path': str | None,
    'overwrite': bool | None,
    'make_dirs': bool | None,
}, total=False)


#: What fetch-file archive and send-file archive take over MCP: files packed into one archive on the way.
McpCopyArchiveRequest = TypedDict('McpCopyArchiveRequest', {
    'operation': Required[str],
    'host': dict[str, Any] | None,
    'remote_path': str | None,
    'local_path': str | None,
}, total=False)


#: What delete-files stray-file takes over MCP: the fields of delete-file's request it reads.
McpDeleteFilesStrayFileRequest = TypedDict('McpDeleteFilesStrayFileRequest', {
    'operation': Required[str],
    'host': dict[str, Any] | None,
    'path': str | None,
    'must_be_under': Required[str | None],
    'force': bool | None,
    'dry_run': Required[bool],
    'timeout_seconds': Required[int],
}, total=False)


#: What delete-files verified takes over MCP: the fields of delete-verified-files's request it reads.
McpDeleteFilesVerifiedRequest = TypedDict('McpDeleteFilesVerifiedRequest', {
    'operation': Required[str],
    'host': dict[str, Any] | None,
    'files': Required[list[Any]],
    'dry_run': Required[bool],
    'timeout_seconds': Required[int],
}, total=False)


#: What delete-files empty-folders takes over MCP: the fields of delete-empty-folders's request it reads.
McpDeleteFilesEmptyFoldersRequest = TypedDict('McpDeleteFilesEmptyFoldersRequest', {
    'operation': Required[str],
    'host': dict[str, Any] | None,
    'folders': Required[list[Any]],
    'dry_run': Required[bool],
    'timeout_seconds': Required[int],
}, total=False)


#: What delete-files share-file takes over MCP: the fields of smb-delete's request it reads.
McpDeleteFilesShareFileRequest = TypedDict('McpDeleteFilesShareFileRequest', {
    'operation': Required[str],
    'host': str | None,
    'share': str | None,
    'username': str | None,
    'domain': str | None,
    'backend': str | None,
    'min_protocol': str | None,
    'io_timeout_seconds': int | None,
    'timeout_seconds': int | None,
    'paths': list[str] | None,
    'force': bool | None,
}, total=False)


#: What check-instance restore takes over MCP: the restore entry whose plan is read, and the moment - nothing is restored. What is restored, from where, onto which host and under which names is the entry's in restore_config.json - it takes no server_id; an incident restore is an entry of its own: register it inactive and run it by its restore_id.
McpCheckInstanceRestoreRequest = TypedDict('McpCheckInstanceRestoreRequest', {
    'check': Required[str],
    'restore_id': Required[str],
    'point_in_time': str | None,
}, total=False)


#: What run-restore entry takes over MCP: the restore entry to run, the moment, and whether only its plan is read. What is restored, from where, onto which host and under which names is the entry's in restore_config.json - it takes no server_id; an incident restore is an entry of its own: register it inactive and run it by its restore_id.
McpRunRestoreEntryRequest = TypedDict('McpRunRestoreEntryRequest', {
    'operation': Required[str],
    'restore_id': Required[str],
    'point_in_time': str | None,
    'dry_run': Required[bool],
    'confirm_target': str | None,
}, total=False)


#: What read-store schema takes over MCP: the tables, or one table's columns.
McpReadStoreSchemaRequest = TypedDict('McpReadStoreSchemaRequest', {
    'view': Required[str],
    'table': str | None,
}, total=False)


#: What read-store query takes over MCP: one read-only SELECT on the node's store.
McpReadStoreQueryRequest = TypedDict('McpReadStoreQueryRequest', {
    'view': Required[str],
    'sql': Required[str],
    'max_rows': int | None,
}, total=False)


#: What one shell command printed on a host. (run-cmd)
RunCmdAnswer = TypedDict('RunCmdAnswer', {
    'server_id': str | None,
    'host': str | None,
    'host_profile': dict[str, Any] | None,
    'shell': str | None,
    'shell_dialect': dict[str, Any] | None,
    'method': str | None,
    'command': str | None,
    'exit_code': int | None,
    'stdout': str | None,
    'stderr': str | None,
    'duration_ms': int | None,
    'backend': str | None,
}, total=False)


#: The sessions holding transactions open on one instance. (trace-session)
TraceSessionAnswer = TypedDict('TraceSessionAnswer', {
    'ok': bool | None,
    'server_id': str | None,
    'db_type': str | None,
    'database_name': str | None,
    'transaction_count': int | None,
    'session_count': int | None,
    'sessions': list[Any] | None,
}, total=False)


#: Whether an instance, its databases or its schemas answer. (db-status)
DbStatusAnswer = TypedDict('DbStatusAnswer', {
    'ok': bool | None,
    'depth': str | None,
    'db_type': str | None,
    'server_id': str | None,
    'instance': dict[str, Any] | None,
    'items': list[Any] | None,
    'checked': int | None,
    'failed': int | None,
}, total=False)


#: Which management ports a host answers on, and what that says it is. (probe-host)
ProbeHostAnswer = TypedDict('ProbeHostAnswer', {
    'server_id': str | None,
    'host': str | None,
    'profile': dict[str, Any] | None,
    'verdict': str | None,
    'detail': str | None,
    'management_ports': list[Any] | None,
    'open_ports': list[Any] | None,
    'ports': list[Any] | None,
}, total=False)


#: Every target this node can address. (list-targets)
TargetListAnswer = TypedDict('TargetListAnswer', {
    'targets': list[Any] | None,
}, total=False)


#: The estate's inventory, summarised. (inventory-summary)
InventorySummaryAnswer = TypedDict('InventorySummaryAnswer', {
    'inventory': str,
    'file': str | None,
}, total=False)


#: What this node is and what it runs. (self-status)
SelfStatusAnswer = TypedDict('SelfStatusAnswer', {
    'listing': str | None,
    'version': str | None,
    'public_version': str | None,
    'python': str | None,
    'timezone': str | None,
    'utc_offset': str | None,
    'tz_abbreviation': str | None,
    'distribution': dict[str, Any] | None,
    'runtime': str | None,
    'os': str | None,
    'tool_root': str | None,
    'node_role': str | None,
    'store': dict[str, Any] | None,
    'host': dict[str, Any] | None,
    'web': dict[str, Any] | None,
    'apps': dict[str, Any] | None,
    'cpu': dict[str, Any] | None,
    'memory': dict[str, Any] | None,
    'disk': dict[str, Any] | None,
    'uptime': dict[str, Any] | None,
    'dbabrain_uptime': dict[str, Any] | None,
    'pid': int | None,
}, total=False)


#: Which runtime store this node is declared on - named, never connected to, never a password (self-status).
SelfStatusStoreAnswer = TypedDict('SelfStatusStoreAnswer', {
    'backend': Required[str],
    'host': str | None,
    'port': int | None,
    'database': str | None,
    'schema': str | None,
    'username': str | None,
    'path': str | None,
}, total=False)


#: Secret refs proved by using them. (check-secret, rotate-password)
SecretCheckAnswer = TypedDict('SecretCheckAnswer', {
    'ok': bool | None,
    'selected': int | None,
    'summary': dict[str, Any] | None,
    'results': list[Any] | None,
    'stored': int,
    'stranded': list[str],
    'authorization': dict[str, Any],
}, total=False)


#: Where estate identifiers or secret literals appear in a tree. (check-identifiers, check-secret-literals)
IdentifierScanAnswer = TypedDict('IdentifierScanAnswer', {
    'root': str | None,
    'paths': list[Any] | None,
    'identifiers_searched': int | None,
    'spellings_searched': int | None,
    'files_scanned': int | None,
    'files_with_findings': int | None,
    'hits': int | None,
    'certain': int,
    'likely': int,
    'review': int,
    'review_only_files': list[Any] | None,
    'unrecognised_addresses': dict[str, Any],
    'allowed': int,
    'files': list[Any] | None,
    'refused': bool | None,
    'secrets_searched': int | None,
    'findings': list[Any] | None,
    'store': str | None,
}, total=False)


#: A config file copied into an example, with the estate taken out. (lift-example)
ExampleLiftAnswer = TypedDict('ExampleLiftAnswer', {
    'source': str | None,
    'destination': str | None,
    'records': int | None,
    'referenced_files': int,
    'blanked': int,
    'identifier_hits': int | None,
    'terms': list[Any] | None,
    'written': bool | None,
    'message': str | None,
}, total=False)


#: The published pages rebuilt with every estate name replaced. (build-showcase)
ShowcaseAnswer = TypedDict('ShowcaseAnswer', {
    'source': str | None,
    'output': str | None,
    'pages': int,
    'files': list[Any] | None,
    'terms': int,
    'days_covered': list[str],
    'kept_node_naming': list[str],
    'left_as_ordinary_words': list[Any] | None,
    'left_inside_words': list[Any] | None,
    'names_by_kind': dict[str, Any] | None,
    'unmapped_kinds': list[Any] | None,
    'allowed': list[Any] | None,
    'verified': bool | None,
    'findings': list[Any] | None,
}, total=False)


#: Two databases side by side: rows per table, and the tables only one side has. (compare-databases)
CompareDatabasesAnswer = TypedDict('CompareDatabasesAnswer', {
    'engine': str | None,
    'source': dict[str, Any] | None,
    'destination': dict[str, Any] | None,
    'exact': bool | None,
    'rows_from': str | None,
    'tables': list[Any] | None,
    'not_counted': list[Any] | None,
    'only_in_source': list[Any] | None,
    'only_in_destination': list[Any] | None,
    'same_count': int | None,
    'differing_count': int | None,
}, total=False)


#: A schema copied from one database into another, or the plan to. (copy-schema)
CopySchemaAnswer = TypedDict('CopySchemaAnswer', {
    'mode': str | None,
    'plan': dict[str, Any] | None,
    'destination': dict[str, Any] | None,
    'applied': dict[str, Any] | None,
    'verification': dict[str, Any] | None,
    'message': str | None,
    'duration_ms': int | None,
}, total=False)


#: The instance a schema was copied to, as it named itself.
CopySchemaDestinationAnswer = TypedDict('CopySchemaDestinationAnswer', {
    'server_name': str | None,
    'database_name': str | None,
    'edition': str | None,
    'product_version': str | None,
    'version': str | None,
    'warning': str | None,
}, total=False)


#: A confirmation asked for on its own, for a caller that does the work itself. (authorize)
AuthorizeRequest = TypedDict('AuthorizeRequest', {
    'operation': Required[str | None],
    'target_id': str | None,
    'target_label': str | None,
    'effects': list[Any] | None,
    'confirm': bool | None,
    'confirm_target': str | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'rules': dict[str, Any] | None,
}, total=False)


#: One question for the controlling terminal, and the answers it takes. (ask)
AskRequest = TypedDict('AskRequest', {
    'prompt': Required[str | None],
    'choices': list[Any] | None,
    'tries': int | None,
    'deadline_seconds': float | None,
    'answer': str | None,
}, total=False)


#: A gated action on a host: facts, a service, a restart, its OS updates. (host-facts, host-service, host-restart, host-updates)
HostOperationRequest = TypedDict('HostOperationRequest', {
    'target': str | None,
    'server_id': str | None,
    'access': dict[str, Any] | None,
    'platform': str | None,
    'action': str | None,
    'services': list[str] | None,
    'wait': dict[str, Any] | None,
    'window': dict[str, Any] | None,
    'ignore_window': bool | None,
    'overrides': list[str] | None,
    'evidence': str | None,
    'sudo': bool | None,
    'dry_run': bool | None,
    'confirm': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'policy': dict[str, Any] | None,
    'rules': dict[str, Any] | None,
    'operation': str | None,
    'restart': bool | None,
    'confirm_target': str | None,
}, total=False)


#: A break-glass action: shrink a SQL Server log, kill a session (SQL Server, PostgreSQL, Oracle, MySQL), start or disable a job. (shrink-log, kill-spid, start-job, disable-job)
SqlserverEmergencyRequest = TypedDict('SqlserverEmergencyRequest', {
    'target': str | None,
    'server_id': str | None,
    'sql_access': dict[str, Any] | None,
    'database_name': str | None,
    'size_mb': float | None,
    'session_id': int | None,
    'spid': int | None,
    'report_rollback': bool | None,
    'job_name': str | None,
    'override': bool | None,
    'timeout_seconds': int | None,
    'dry_run': bool | None,
    'confirm': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'connection': dict[str, Any] | None,
    'rules': dict[str, Any] | None,
    'confirm_target': str | None,
}, total=False)


#: A cumulative update checked, applied or verified on one instance. (sqlserver-precheck, sqlserver-apply-cu, sqlserver-verify-build)
SqlserverPatchRequest = TypedDict('SqlserverPatchRequest', {
    'target': str | None,
    'server_id': str | None,
    'credential_name': str | None,
    'instance_name': str | None,
    'kb': str | None,
    'installer': str | None,
    'installer_sha256': str | None,
    'skip_hash': bool | None,
    'expected_build': str | None,
    'registry_key': str | None,
    'setup_account': str | None,
    'window': dict[str, Any] | None,
    'ignore_window': bool | None,
    'dry_run': bool | None,
    'confirm': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'connection': dict[str, Any] | None,
    'access': dict[str, Any] | None,
    'policy': dict[str, Any] | None,
    'rules': dict[str, Any] | None,
    'confirm_target': str | None,
}, total=False)


#: An instance's server-level metadata exported, replayed or verified. (sqlserver-export-instance, sqlserver-replay-instance, sqlserver-verify-instance)
SqlserverInstanceRequest = TypedDict('SqlserverInstanceRequest', {
    'target': str | None,
    'server_id': str | None,
    'credential_name': str | None,
    'output_dir': str | None,
    'bundle_dir': str | None,
    'include': list[str] | None,
    'phase': str | None,
    'overrides': list[str] | None,
    'secret_prefix': str | None,
    'on_missing_secret': str | None,
    'on_unsupported': str | None,
    'dry_run': bool | None,
    'confirm': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'connection': dict[str, Any] | None,
    'policy': dict[str, Any] | None,
    'secrets': dict[str, Any] | None,
    'rules': dict[str, Any] | None,
    'confirm_target': str | None,
    'database_mappings': list[Any] | None,
    'agent_jobs_enabled': bool | None,
}, total=False)


#: A file fetched, sent, packed or relayed over the host's own access. (fetch-file, send-file, pack-files, relay-file)
FileTransferRequest = TypedDict('FileTransferRequest', {
    'target': str | None,
    'server_id': str | None,
    'access': dict[str, Any] | None,
    'remote_path': str | None,
    'local_path': str | None,
    'overwrite': bool | None,
    'make_dirs': bool | None,
    'files': list[str] | None,
    'folder': str | None,
    'include': str | None,
    'format': str | None,
    'archive_path': str | None,
    'checksum_files': bool | None,
    'source': dict[str, Any] | None,
    'destination': dict[str, Any] | None,
}, total=False)


#: A backup folder packed, or one file pulled or pushed, with checksums. (pack-backup, pull-file, push-file)
BackupPackRequest = TypedDict('BackupPackRequest', {
    'host': dict[str, Any] | None,
    'folder': str | None,
    'files': list[str] | None,
    'archive_path': str | None,
    'format': str | None,
    'remote_path': str | None,
    'local_path': str | None,
    'sha256': str | None,
    'timeout_seconds': int | None,
}, total=False)


#: Which tree to measure as a build; {} measures the package the command runs from. (build-digest)
BuildDigestRequest = TypedDict('BuildDigestRequest', {
    'package_dir': str | None,
    'with_files': bool | None,
}, total=False)


#: Files hashed on the host that holds them. (file-checksum)
FileChecksumRequest = TypedDict('FileChecksumRequest', {
    'paths': list[str] | None,
    'algorithm': str | None,
    'host': dict[str, Any] | None,
    'timeout_seconds': Required[int],
    'folder': str | None,
    'include': list[str] | None,
    'container': str | None,
    'max_files': int | None,
}, total=False)


#: Named files copied from one host to another, removing nothing - a repository copy. (copy-files)
CopyFilesRequest = TypedDict('CopyFilesRequest', {
    'files': list[Any] | None,
    'overwrite': Required[bool],
    'source': dict[str, Any] | None,
    'source_share': dict[str, Any] | None,
    'target': dict[str, Any] | None,
    'timeout_seconds': Required[int],
    'stall_seconds': Required[int],
    'transfer': Required[str],
    'encrypt': dict[str, Any] | None,
}, total=False)


#: One running backup to stop on its host: its process tree first, then its sessions. (backup-stop)
BackupStopRequest = TypedDict('BackupStopRequest', {
    'run_tag': Required[str | None],
    'db_type': Required[str | None],
    'host': dict[str, Any] | None,
    'env': dict[str, Any] | None,
    'timeout_seconds': Required[int],
}, total=False)


#: Which backup files a directory holds, or which a retention rule would remove. (list-backup-files, prune-backup-files)
BackupFilesRequest = TypedDict('BackupFilesRequest', {
    'db_type': Required[str | None],
    'host': dict[str, Any] | None,
    'target': dict[str, Any] | None,
    'path': Required[str | None],
    'database_name': str | None,
    'kinds': list[str] | None,
    'latest': bool | None,
    'after': str | None,
    'before': str | None,
    'mode': str | None,
    'cleanup_retention': int | None,
    'delete': bool | None,
    'timeout_seconds': int | None,
    'wal_segments': bool | None,
}, total=False)


#: ONE stray file to delete by force, inside a named folder (delete-files is refused). (delete-file, delete-files)
FileDeleteRequest = TypedDict('FileDeleteRequest', {
    'host': dict[str, Any] | None,
    'path': str | None,
    'paths': list[Any] | None,
    'must_be_under': Required[str | None],
    'force': bool | None,
    'dry_run': bool | None,
    'timeout_seconds': Required[int],
}, total=False)


#: ONE folder deleted only when it holds nothing at all - hidden entries count (0.37.0). (delete-empty-folder)
FolderDeleteEmptyRequest = TypedDict('FolderDeleteEmptyRequest', {
    'host': dict[str, Any] | None,
    'path': Required[str],
    'must_be_under': Required[str],
    'dry_run': bool | None,
    'timeout_seconds': Required[int],
}, total=False)


#: A list of empty folders, each deleted as delete-empty-folder deletes one, in the order given (deepest first); the first not deleted stops the list (0.37.0). (delete-empty-folders)
FoldersDeleteEmptyRequest = TypedDict('FoldersDeleteEmptyRequest', {
    'host': dict[str, Any] | None,
    'folders': Required[list[Any]],
    'dry_run': bool | None,
    'timeout_seconds': Required[int],
}, total=False)


#: ONE small file read on its host, its bytes proven by size and sha256 (0.37.0). (read-file)
ReadFileRequest = TypedDict('ReadFileRequest', {
    'host': dict[str, Any] | None,
    'path': Required[str],
    'max_bytes': int | None,
    'timeout_seconds': int | None,
}, total=False)


#: ONE file encrypted with age where it lies on the repository, for a key's public half only (0.37.0). (encrypt-file)
FileEncryptRequest = TypedDict('FileEncryptRequest', {
    'host': Required[dict[str, Any] | None],
    'path': Required[str],
    'file_name': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
    'must_be_under': Required[str],
    'recipients': Required[list[str]],
    'key_id': Required[int],
    'key_expires_at': Required[str],
    'timeout_seconds': Required[int],
}, total=False)


#: ONE .age file streamed back and decrypted on the way, held to the plain file's facts (0.37.0). (verify-encrypted-file)
FileVerifyEncryptedRequest = TypedDict('FileVerifyEncryptedRequest', {
    'host': Required[dict[str, Any] | None],
    'path': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
    'plain_size_bytes': Required[int],
    'plain_sha256': Required[str],
    'identity': Required[str],
    'timeout_seconds': Required[int],
    'transfer': Required[str],
}, total=False)


#: ONE .age file back from the repository to a restore target, decrypted and proven on the way (0.37.0). (fetch-decrypted-file)
FileFetchDecryptedRequest = TypedDict('FileFetchDecryptedRequest', {
    'source': Required[dict[str, Any] | None],
    'path': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
    'target': Required[dict[str, Any] | None],
    'target_path': Required[str],
    'file_name': Required[str],
    'plain_size_bytes': Required[int],
    'plain_sha256': Required[str],
    'identity': Required[str],
    'transfer': Required[str],
    'overwrite': Required[bool],
    'stall_seconds': Required[int],
    'timeout_seconds': Required[int],
}, total=False)


#: ONE .age file decrypted where it lies, on the same host - the identity on stdin, both fact sets held (0.37.0). (decrypt-on-host)
FileDecryptOnHostRequest = TypedDict('FileDecryptOnHostRequest', {
    'host': Required[dict[str, Any]],
    'path': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
    'target_path': Required[str],
    'file_name': Required[str],
    'plain_size_bytes': Required[int],
    'plain_sha256': Required[str],
    'identity': Required[str],
    'overwrite': Required[bool],
    'must_be_under': Required[str],
    'timeout_seconds': Required[int],
}, total=False)


#: ONE file deleted only when its name, path, bytes and sha256 are all true on the host (0.37.0). (delete-verified-file)
FileDeleteVerifiedRequest = TypedDict('FileDeleteVerifiedRequest', {
    'host': dict[str, Any] | None,
    'path': Required[str],
    'file_name': Required[str],
    'size_bytes': Required[int],
    'sha256': Required[str],
    'must_be_under': Required[str],
    'dry_run': bool | None,
    'timeout_seconds': Required[int],
}, total=False)


#: A list of files, each deleted as delete-verified-file deletes one - its own facts, its own script, over one connection; the first not deleted stops the list (0.37.0). (delete-verified-files)
FilesDeleteVerifiedRequest = TypedDict('FilesDeleteVerifiedRequest', {
    'host': dict[str, Any] | None,
    'files': Required[list[Any]],
    'dry_run': bool | None,
    'timeout_seconds': Required[int],
}, total=False)


#: One instance's databases, schemas or jobs listed. (list-databases, list-schemas, list-jobs)
CatalogRequest = TypedDict('CatalogRequest', {
    'target': str | None,
    'server_id': str | None,
    'credential_name': str | None,
    'sql_access': dict[str, Any] | None,
    'secrets': dict[str, Any] | None,
    'database_name': str | None,
    'include_system': bool | None,
    'enabled_only': bool | None,
    'timeout_seconds': int | None,
    'key': str | None,
    'key_base64': str | None,
    'connection': dict[str, Any] | None,
}, total=False)


#: A spreadsheet or CSV loaded into a new table. (create-table-from-xlsx)
TableLoadRequest = TypedDict('TableLoadRequest', {
    'target': str | None,
    'server_id': str | None,
    'credential_name': str | None,
    'sql_access': dict[str, Any] | None,
    'database_name': str | None,
    'schema': str | None,
    'table_name': str | None,
    'file_path': str | None,
    'file_base64': str | None,
    'delimiter': str | None,
    'if_exists': str | None,
    'load_rows': bool | None,
    'max_unpacked_mb': Required[int],
    'max_rows': int | None,
    'text_length': int | None,
    'timeout_seconds': int | None,
    'connection': dict[str, Any] | None,
}, total=False)


#: Which object, or which field of it, to describe. (describe-object)
DescribeObjectRequest = TypedDict('DescribeObjectRequest', {
    'object': str | None,
    'field': str | None,
}, total=False)


#: A schedule and its last run, asked whether it is due. (due-check)
DueCheckRequest = TypedDict('DueCheckRequest', {
    'time_window': dict[str, Any] | None,
    'row': dict[str, Any] | None,
    'last_run': str | None,
    'last_status': str | None,
    'now': str | None,
    'local_now': str | None,
    'retry_default': int | None,
    'timeout_default': int | None,
    'default_repeat': int | None,
}, total=False)


#: Which data/ folder to check against the reference. (check-objects, check-references)
ConfigCheckRequest = TypedDict('ConfigCheckRequest', {
    'data_dir': str | None,
    'format': str | None,
}, total=False)


#: Which data/ folder's targets to check for logins that resolve, and of which servers. (check-credentials)
CredentialsCheckRequest = TypedDict('CredentialsCheckRequest', {
    'data_dir': str | None,
    'format': str | None,
    'server_ids': list[str] | None,
}, total=False)


#: Which folder to move to this version's shapes, and whether to write. (standardize-field-names, upgrade-config)
ConfigMigrationRequest = TypedDict('ConfigMigrationRequest', {
    'data_dir': str | None,
    'dry_run': bool | None,
    'file': str | None,
    'steps': list[str] | None,
}, total=False)


#: One restore step on one engine. (restore-full, restore-diff, restore-log)
RestoreStepRequest = TypedDict('RestoreStepRequest', {
    'db_type': Required[str | None],
    'target': dict[str, Any] | None,
    'sqlcmd': dict[str, Any] | None,
    'backup_path': str | None,
    'backup_paths': list[Any] | None,
    'database_name': str | None,
    'move': dict[str, Any] | None,
    'move_files': dict[str, Any] | None,
    'relocate': dict[str, Any] | None,
    'replace': bool | None,
    'overwrite_existing': bool,
    'stats': int | None,
    'with_recovery': bool | None,
    'stopat': str | None,
    'host': dict[str, Any] | None,
    'backup_location': str | None,
    'encryption_password': str | None,
    'mode': str | None,
    'oracle_sid': str | None,
    'oracle_home': str | None,
    'bin_dir': str | None,
    'data_dir': str | None,
    'run_as': str | None,
    'staging_dir': str | None,
    'wal_dir': str | None,
    'dry_run': bool | None,
    'timeout_seconds': int | None,
    'recovery_timeout_seconds': int | None,
    'source_jobs_enabled': bool | None,
    'port': int | None,
    'pdb': str | None,
    'schemas': list[Any] | None,
    'into': list[Any] | None,
    'nls_lang': str | None,
    'imp_params': list[Any] | None,
    'default_tablespace': str | None,
    'length_semantics': str | None,
}, total=False)


#: A host a restore step reaches, given inline.
RemoteTargetRequest = TypedDict('RemoteTargetRequest', {
    'host': str | None,
    'port': int | None,
    'username': str | None,
    'password': str | None,
    'key_file': str | None,
    'runtime': str | None,
    'container': str | None,
    'sudo': bool | None,
}, total=False)


#: A backup-encryption certificate to import (SQL Server) or a TDE keystore to place and open (Oracle). (restore-key)
RestoreKeyRequest = TypedDict('RestoreKeyRequest', {
    'target': dict[str, Any] | None,
    'sqlcmd': dict[str, Any] | None,
    'certificate_name': str | None,
    'cer_path': str | None,
    'pvk_path': str | None,
    'password': str | None,
    'dry_run': bool | None,
    'db_type': str | None,
    'host': dict[str, Any] | None,
    'oracle_sid': str | None,
    'keystore_dir': str | None,
    'keystore_password': str | None,
    'wallet_root': str | None,
    'restart': bool | None,
    'auto_login': bool | None,
    'timeout_seconds': int | None,
}, total=False)


#: Server-level metadata files to replay after a restore. (restore-metadata)
RestoreMetadataRequest = TypedDict('RestoreMetadataRequest', {
    'target': dict[str, Any] | None,
    'host': dict[str, Any] | None,
    'files': list[Any] | None,
    'dry_run': bool | None,
}, total=False)


#: Which restored databases to ask about, and where. (verify-restore)
VerifyRestoreRequest = TypedDict('VerifyRestoreRequest', {
    'db_type': Required[str | None],
    'target': dict[str, Any] | None,
    'host': dict[str, Any] | None,
    'port': int | None,
    'username': str | None,
    'database_names': list[Any] | None,
    'database_name': str | None,
    'oracle_sid': str | None,
    'oracle_home': str | None,
    'timeout_seconds': int | None,
    'consistency': bool | None,
    'consistency_timeout_seconds': int | None,
    'consistency_jobs': int | None,
}, total=False)


#: One backup run on a host. (backup-database)
BackupDatabaseRequest = TypedDict('BackupDatabaseRequest', {
    'db_type': Required[str | None],
    'host': dict[str, Any] | None,
    'label': str | None,
    'level': str | None,
    'script': str | None,
    'script_path': str | None,
    'env': dict[str, Any] | None,
    'server_metadata': dict[str, Any] | None,
    'timeout': Required[int],
    'hash_timeout_seconds': Required[int],
    'dry_run': bool | None,
}, total=False)


#: One lab database Docker instance to build. (create-db-docker)
CreateDbDockerRequest = TypedDict('CreateDbDockerRequest', {
    'name': Required[str | None],
    'engine': Required[str | None],
    'version': Required[str | None],
    'mode': str | None,
    'replicas': int | None,
    'host_port': int | None,
    'password_ref': str | None,
    'password': str | None,
    'backup_mount': str | None,
    'own_backup_folder': bool | None,
    'network_subnet': str | None,
    'data_host_dir': str | None,
    'run_as': str | None,
    'timezone': str | None,
    'containers_dir': Required[str | None],
    'worker_host': str | None,
    'remote': dict[str, Any] | None,
    'install_docker': bool | None,
    'sudo_password': str | None,
    'health_timeout': int | None,
    'force': bool | None,
    'dry_run': bool | None,
}, total=False)


#: One lab database Docker instance to move, data included. (move-db-docker)
MoveDbDockerRequest = TypedDict('MoveDbDockerRequest', {
    'name': Required[str | None],
    'engine': Required[str | None],
    'source': Required[dict[str, Any] | None],
    'destination': Required[dict[str, Any] | None],
    'containers_dir': Required[str | None],
    'dest_containers_dir': str | None,
    'stage_dir': str | None,
    'include_volumes': bool | None,
    'commit_container': bool | None,
    'stop_source': bool | None,
    'keep_stage': bool | None,
    'force': bool | None,
    'health_timeout': int | None,
    'dry_run': bool | None,
}, total=False)


#: One script, the engine whose client runs it, and where to run it. (run-sqlcmd)
RunSqlcmdRequest = TypedDict('RunSqlcmdRequest', {
    'sql': Required[str | None],
    'instance': str | None,
    'sqlcmd_path': str | None,
    'container': str | None,
    'username': str | None,
    'password': str | None,
    'login_timeout_seconds': int | None,
    'query_timeout_seconds': int | None,
    'timeout_seconds': int | None,
    'via': str | None,
    'host': dict[str, Any] | None,
    'db_type': str | None,
    'database_name': str | None,
    'client_path': str | None,
    'role': str | None,
}, total=False)


#: A Windows share and the login to it - what to list, fetch, delete, or store the login for. (smb-list, smb-get, smb-delete, smb-credential)
SmbRequest = TypedDict('SmbRequest', {
    'host': str | None,
    'share': str | None,
    'username': str | None,
    'password': str | None,
    'domain': str | None,
    'backend': str | None,
    'min_protocol': str | None,
    'io_timeout_seconds': int | None,
    'timeout_seconds': int | None,
    'path': str | None,
    'recurse': bool | None,
    'suffixes': list[str] | None,
    'remote_path': str | None,
    'local_path': str | None,
    'paths': list[str] | None,
    'force': bool | None,
    'target': str | None,
}, total=False)


#: The files under one folder of a share. (smb-list)
SmbListAnswer = TypedDict('SmbListAnswer', {
    'backend': str | None,
    'host': str | None,
    'share': str | None,
    'path': str | None,
    'files': list[Any] | None,
    'count': int | None,
}, total=False)


#: One file fetched from a share. (smb-get)
SmbGetAnswer = TypedDict('SmbGetAnswer', {
    'backend': str | None,
    'remote_path': str | None,
    'local_path': str | None,
    'bytes': int | None,
    'exit_code': int | None,
    'detail': str | None,
}, total=False)


#: Named files deleted on a share. (smb-delete)
SmbDeleteAnswer = TypedDict('SmbDeleteAnswer', {
    'backend': str | None,
    'host': str | None,
    'share': str | None,
    'results': list[Any] | None,
    'deleted': int | None,
    'failed': int | None,
}, total=False)


#: A share login stored for Windows. (smb-credential)
SmbCredentialAnswer = TypedDict('SmbCredentialAnswer', {
    'registered': bool | None,
    'target': str | None,
    'reason': str | None,
}, total=False)


#: An instance to register, with its login. (instance-add)
InstanceAddRequest = TypedDict('InstanceAddRequest', {
    'server_id': Required[str | None],
    'db_type': Required[str | None],
    'ip': Required[str | None],
    'site': Required[str],
    'environment': Required[str],
    'port': int | None,
    'service_name': str | None,
    'database_name': str | None,
    'username': str | None,
    'password': str | None,
    'password_ref': str | None,
    'credential_name': str | None,
    'role': str | None,
    'replace': bool | None,
    'active': bool | None,
    'keep_default': bool | None,
    'instance_name': str | None,
    'sid': str | None,
    'major_version': int | None,
    'server_name': str | None,
    'os': str | None,
    'platform': str | None,
    'owner': str | None,
    'oracle_home': str | None,
    'pg_bin_dir': str | None,
    'pg_data_dir': str | None,
    'container_name': str | None,
    'note': str | None,
}, total=False)


#: An OS login to register, and the cmd_access that names it. (remote-credential-add)
RemoteCredentialAddRequest = TypedDict('RemoteCredentialAddRequest', {
    'server_id': Required[str | None],
    'host': str | None,
    'server_description': str | None,
    'username': Required[str | None],
    'password': str | None,
    'password_ref': str | None,
    'auth_type': str | None,
    'key_file': str | None,
    'credential_name': str | None,
    'role': str | None,
    'account_owner': str | None,
    'note': str | None,
    'method': str | None,
    'platform': str | None,
    'port': int | None,
    'shell': str | None,
    'ssl': bool | None,
    'enabled': bool | None,
    'replace': bool | None,
    'run_as': str | None,
}, total=False)


#: A SQL task's WHAT: its name and its script. (sql-command-add)
SqlCommandAddRequest = TypedDict('SqlCommandAddRequest', {
    'display_name': Required[str | None],
    'db_type': Required[str | None],
    'sql_id': int | None,
    'sql_code': str | None,
    'script_type': str | None,
    'script_path': str | None,
    'script_paths': list[str] | None,
    'final_script_paths': list[str] | None,
    'sql_text': str | None,
    'version_from': str | None,
    'version_to': str | None,
    'parameters': list[Any] | None,
    'autocommit': bool | None,
    'progress_per_file': bool | None,
    'input_type': str | None,
    'input': dict[str, Any] | None,
    'active': bool | None,
    'note': str | None,
    'replace': bool | None,
}, total=False)


#: A SQL task's WHERE and WHEN. (sql-target-add)
SqlTargetAddRequest = TypedDict('SqlTargetAddRequest', {
    'sql_id': Required[int | None],
    'server_id': Required[str | None],
    'target_no': int | None,
    'instance_name': str | None,
    'service_name': str | None,
    'database_name': str | None,
    'credential_name': Required[str],
    'sql_access': dict[str, Any] | None,
    'time_window': dict[str, Any] | None,
    'manual_only': bool | None,
    'notify': dict[str, Any] | None,
    'logging_on_run': bool | None,
    'alert_on_error': bool | None,
    'logging_chat': str | None,
    'logging_chat_id': str | None,
    'error_chat': str | None,
    'error_chat_id': str | None,
    'output': dict[str, Any] | None,
    'output_chat': str | None,
    'output_chat_id': str | None,
    'output_max_rows': int | None,
    'active': bool | None,
    'note': str | None,
    'replace': bool | None,
}, total=False)


#: A single-script SQL task and its target in one call (the older add-sql). (add-sql)
AddSqlRequest = TypedDict('AddSqlRequest', {
    'db_type': Required[str | None],
    'server_id': Required[str | None],
    'display_name': Required[str | None],
    'sql_text': str | None,
    'sql_file': str | None,
    'instance_name': str | None,
    'service_name': str | None,
    'database_name': str | None,
    'credential_name': Required[str],
    'from_day': int | None,
    'to_day': int | None,
    'from_hour': int | None,
    'to_hour': int | None,
    'repeat_interval': int | None,
    'timeout': int | None,
    'inactive': bool | None,
    'manual_only': bool | None,
    'output': str | None,
    'output_chat': str | None,
    'notify_chat': str | None,
    'logging_chat': str | None,
    'error_chat': str | None,
    'logging_chat_id': str | None,
    'error_chat_id': str | None,
    'logging_on_run': bool | None,
    'alert_on_error': bool | None,
    'data_dir': str | None,
}, total=False)


#: A metric, a collector type or all of them switched on or off for one instance. (metric-toggle)
MetricToggleRequest = TypedDict('MetricToggleRequest', {
    'server_id': Required[str | None],
    'scope': Required[str | None],
    'state': Required[str | None],
    'reason': str | None,
    'data_dir': str | None,
}, total=False)


#: How one metric's statuses are remapped for one instance - or a list of such remaps, written together. (metric-severity)
MetricSeverityRequest = TypedDict('MetricSeverityRequest', {
    'server_id': str | None,
    'metric_code': str | None,
    'metric_item': str | None,
    'severity_map': dict[str, Any] | None,
    'note': str | None,
    'items': list[Any] | None,
    'data_dir': str | None,
}, total=False)


#: One instance switched on or off for every app - its active flag. (instance-active)
InstanceActiveRequest = TypedDict('InstanceActiveRequest', {
    'server_id': Required[str],
    'active': Required[bool],
    'data_dir': str | None,
}, total=False)


#: The inputs a collector script reads from one instance, set or removed. (metric-env)
MetricEnvRequest = TypedDict('MetricEnvRequest', {
    'server_id': Required[str],
    'env': Required[dict[str, Any]],
    'metric_code': str | None,
    'data_dir': str | None,
}, total=False)


#: An app command's schedule or state, changed field by field. (app-command-set)
AppCommandSetRequest = TypedDict('AppCommandSetRequest', {
    'app_code': Required[str | None],
    'active': bool | None,
    'node_role': str | None,
    'run_mode': str | None,
    'max_parallel': int | None,
    'on_standby': bool | None,
    'beside_another_node': bool | None,
    'time_window': dict[str, Any] | None,
    'sort_order': int | None,
    'display_name': str | None,
    'note': str | None,
    'data_dir': str | None,
}, total=False)


#: One secret to encrypt into the store. Stdin only: never on a command line. (secret-set)
SecretSetRequest = TypedDict('SecretSetRequest', {
    'ref': Required[str | None],
    'value': Required[str | None],
    'overwrite': bool | None,
    'also_plaintext': bool | None,
}, total=False)


#: One secret to remove, named by its ref and proven by its value. Stdin only. (secret-remove)
SecretRemoveRequest = TypedDict('SecretRemoveRequest', {
    'ref': Required[str | None],
    'value': Required[str | None],
}, total=False)


#: One SSH private key to seal (or generate and seal) by its full path, and the ref for its passphrase. (seal-ssh-key)
SealSshKeyRequest = TypedDict('SealSshKeyRequest', {
    'key_file': Required[str | None],
    'passphrase_ref': Required[str | None],
    'generate': bool | None,
    'comment': str | None,
    'also_plaintext': bool | None,
}, total=False)


#: One action on a tool root's sealed tree: make it, seal a file, open one, or check one. (sealed-file)
SealedFileRequest = TypedDict('SealedFileRequest', {
    'action': Required[str],
    'root': Required[str],
    'path': str | None,
    'source': str | None,
    'out': str | None,
    'identity_ref': str | None,
    'recovery_recipients': list[str] | None,
    'max_bytes': int | None,
}, total=False)


#: The AI assistant's API key. Stdin only (or the prompt): never on a command line. (ai-key)
AiKeyRequest = TypedDict('AiKeyRequest', {
    'value': Required[str],
    'ref': str | None,
    'overwrite': bool | None,
}, total=False)


#: Get this node a dbabrain key from dbabrain.dev: an email sign-in, the key into the encrypted store. (key-request, key-renew)
KeyRequestRequest = TypedDict('KeyRequestRequest', {
    'node': str | None,
    'server': Required[str],
    'wait': bool | None,
}, total=False)


#: This node's dbabrain key read offline, and dbabrain.dev's answer about it. (key-status)
KeyStatusRequest = TypedDict('KeyStatusRequest', {
    'online': bool | None,
}, total=False)


#: A statement to run on one target, and how. (run-sql)
RunSqlRequest = TypedDict('RunSqlRequest', {
    'target': str | None,
    'server_id': str | None,
    'sql_text': str | None,
    'sql_file': str | None,
    'database_name': str | None,
    'sql_access': dict[str, Any] | None,
    'secrets': dict[str, Any] | None,
    'connection': dict[str, Any] | None,
    'profile': dict[str, Any] | None,
    'driver': str | None,
    'oracle_client_mode': str | None,
    'params': list[Any] | None,
    'define': dict[str, Any] | None,
    'defines': dict[str, Any] | None,
    'prelude': str | None,
    'named_params': dict[str, Any] | None,
    'autocommit': bool | None,
    'commit': bool | None,
    'read_only': bool | None,
    'capture': str | None,
    'max_rows': int | None,
    'max_result_sets': int | None,
    'connect_timeout_seconds': int | None,
    'timeout_seconds': int | None,
    'output_path': str | None,
    'format': str | None,
    'access': dict[str, Any] | None,
}, total=False)


#: One shell command on a host. (run-cmd)
RunCmdRequest = TypedDict('RunCmdRequest', {
    'target': str | None,
    'server_id': str | None,
    'access': dict[str, Any] | None,
    'platform': str | None,
    'profile': dict[str, Any] | None,
    'command': str | None,
    'script': str | None,
    'stdin': str | None,
    'sudo': bool | None,
    'timeout_seconds': int | None,
    'format': str | None,
    'confirm': bool | None,
    'assume_yes': bool | None,
    'authorized_by': dict[str, Any] | None,
    'reason': str | None,
    'confirm_target': str | None,
}, total=False)


#: Which sessions to trace on one instance. (trace-session)
TraceSessionRequest = TypedDict('TraceSessionRequest', {
    'target': str | None,
    'server_id': str | None,
    'session_id': int | None,
    'blocking_only': bool | None,
    'min_tran_seconds': int | None,
    'key': str | None,
    'key_base64': str | None,
    'connection': dict[str, Any] | None,
    'timeout_seconds': int | None,
    'database_name': str | None,
}, total=False)


#: How deep to check an instance. (db-status)
DbStatusRequest = TypedDict('DbStatusRequest', {
    'target': str | None,
    'server_id': str | None,
    'depth': str | None,
    'database_name': str | None,
    'database_names': list[str] | None,
    'connection': dict[str, Any] | None,
    'secrets': dict[str, Any] | None,
}, total=False)


#: A host to probe for its management ports. (probe-host)
ProbeHostRequest = TypedDict('ProbeHostRequest', {
    'target': str | None,
    'server_id': str | None,
    'host': str | None,
    'ports': list[Any] | None,
    'timeout_seconds': int | None,
}, total=False)


#: A listing that takes nothing but its format. (list-targets)
ListingRequest = TypedDict('ListingRequest', {
    'format': str | None,
}, total=False)


#: What this installation is - and, stated by the caller, when each app last ran. (self-status)
SelfStatusRequest = TypedDict('SelfStatusRequest', {
    'format': str | None,
    'last_runs': dict[str, Any] | None,
    'store_error': str | None,
}, total=False)


#: The inventory to summarise. (inventory-summary)
InventorySummaryRequest = TypedDict('InventorySummaryRequest', {
    'inventory': str | None,
    'overlay': str | None,
    'app_commands': str | None,
    'date': str | None,
    'output_dir': str | None,
}, total=False)


#: Which secret refs to prove by using them. (check-secret)
CheckSecretRequest = TypedDict('CheckSecretRequest', {
    'refs': list[str] | None,
    'match': str | None,
    'server_ids': list[str] | None,
    'allow_name_host': bool | None,
    'timeout_seconds': int | None,
}, total=False)


#: Which secret refs to rotate, and how. (rotate-password)
RotatePasswordRequest = TypedDict('RotatePasswordRequest', {
    'refs': list[str] | None,
    'match': str | None,
    'allow_name_host': bool | None,
    'host_overrides': dict[str, Any] | None,
    'password_length': int | None,
    'passwords': dict[str, Any] | None,
    'plaintext_store': str | None,
    'dry_run': bool | None,
    'timeout_seconds': int | None,
    'confirm': bool | None,
    'confirm_target': str | None,
    'assume_yes': bool | None,
    'reason': str | None,
}, total=False)


#: A tree to scan for this estate's identifiers. (check-identifiers)
IdentifierScanRequest = TypedDict('IdentifierScanRequest', {
    'root': str | None,
    'paths': list[str] | None,
    'allow': list[str] | None,
    'extensions': list[str] | None,
    'extra_terms': list[str] | None,
    'from_inventory': bool | None,
    'max_examples': int | None,
}, total=False)


#: A tree to scan for secret values. (check-secret-literals)
SecretLiteralsRequest = TypedDict('SecretLiteralsRequest', {
    'root': str | None,
    'paths': list[str] | None,
    'store': str | None,
}, total=False)


#: A config file to copy into an example. (lift-example)
ExampleLiftRequest = TypedDict('ExampleLiftRequest', {
    'source': Required[str | None],
    'destination': str | None,
    'blank_keys': list[str] | None,
    'write': bool | None,
}, total=False)


#: Where the published pages are, and where the showcase goes. (build-showcase)
ShowcaseRequest = TypedDict('ShowcaseRequest', {
    'source': str | None,
    'output': str | None,
    'pattern': str | None,
    'stamp': bool | None,
    'allow': list[str] | None,
    'extra_terms': dict[str, Any] | None,
    'force': bool | None,
    'verify': bool | None,
}, total=False)


#: Two databases to compare side by side, read only. (compare-databases)
CompareDatabasesRequest = TypedDict('CompareDatabasesRequest', {
    'source': dict[str, Any] | None,
    'destination': dict[str, Any] | None,
    'tables': list[str] | None,
    'exact': bool | None,
    'run_source_code': bool | None,
    'timeout_seconds': int | None,
}, total=False)


#: A schema to copy from one database into another. (copy-schema)
CopySchemaRequest = TypedDict('CopySchemaRequest', {
    'source': dict[str, Any] | None,
    'destination': dict[str, Any] | None,
    'mode': str | None,
    'tables': list[str] | None,
    'include_tables': list[str] | None,
    'exclude_tables': list[str] | None,
    'modules': list[str] | None,
    'include_modules': list[str] | None,
    'exclude_modules': list[str] | None,
    'with_data': list[str] | None,
    'batch_size': int | None,
    'create_schema': bool | None,
    'skip_nonempty_tables': bool | None,
    'map_filegroups': dict[str, Any] | None,
    'partition_boundaries': str | None,
    'module_passes': int | None,
    'phases': list[str] | None,
    'plan': bool | None,
    'verify': bool | None,
    'keep_definer_rights': bool | None,
    'run_source_code': bool | None,
    'report_unsupported': bool | None,
    'assert_dest_instance': str | None,
    'lock_name': str | None,
    'lock_timeout_seconds': int | None,
    'target': str | None,
    'server_id': str | None,
    'schema': str | None,
    'database_name': str | None,
    'timeout_seconds': int | None,
    'key': str | None,
    'key_base64': str | None,
}, total=False)


#: Create a tool root: the directory, the app name, and whether to overwrite. (init)
InitRequest = TypedDict('InitRequest', {
    'root': str | None,
    'app_name': str | None,
    'force': bool | None,
    'format': str | None,
}, total=False)


#: What init wrote, what it kept, and what to do next. (init)
InitAnswer = TypedDict('InitAnswer', {
    'root': str | None,
    'written': list[Any] | None,
    'kept': list[Any] | None,
    'guide_saved_copy': str | None,
    'next_steps': str | None,
    'config_upgrade': dict[str, Any] | None,
    'others_may_change': list[Any] | None,
}, total=False)


#: The operating guide, printed or written as AGENTS.md. (guide)
GuideRequest = TypedDict('GuideRequest', {
    'write': bool | None,
    'root': str | None,
    'format': str | None,
}, total=False)


#: The guide's text, or what writing it did. (guide)
GuideAnswer = TypedDict('GuideAnswer', {
    'guide': str | None,
    'outcome': str | None,
    'path': str | None,
    'saved_copy': str | None,
}, total=False)


#: The plaintext secret source and the encrypted store to write; never the passphrase. (encrypt-secret)
EncryptSecretRequest = TypedDict('EncryptSecretRequest', {
    'source': str | None,
    'dest': str | None,
    'force': bool | None,
    'format': str | None,
}, total=False)


#: How many secrets were encrypted, and where. (encrypt-secret)
EncryptSecretAnswer = TypedDict('EncryptSecretAnswer', {
    'count': int | None,
    'source': str | None,
    'dest': str | None,
}, total=False)


#: Which tool root to carry, into which bundle file, with or without secrets and assets. (export-data)
ExportDataRequest = TypedDict('ExportDataRequest', {
    'bundle': str | None,
    'root': str | None,
    'include_secrets': bool | None,
    'include_assets': bool | None,
    'force': bool | None,
    'format': str | None,
}, total=False)


#: What the bundle carries, and what it could not. (export-data)
ExportDataAnswer = TypedDict('ExportDataAnswer', {
    'bundle': str | None,
    'files_by_role': dict[str, Any] | None,
    'missing_at_source': list[Any] | None,
    'includes_secret_store': bool | None,
    'warnings': list[Any] | None,
}, total=False)


#: Which bundle to apply to which tool root, as a plan or for real. (import-data)
ImportDataRequest = TypedDict('ImportDataRequest', {
    'bundle': str | None,
    'root': str | None,
    'plan_only': bool | None,
    'force': bool | None,
    'include_secrets': bool | None,
    'include_assets': bool | None,
    'format': str | None,
}, total=False)


#: What the import wrote, or would write. (import-data)
ImportDataAnswer = TypedDict('ImportDataAnswer', {
    'plan_only': bool | None,
    'root': str | None,
    'plan': list[Any] | None,
    'counts': dict[str, Any] | None,
    'created': list[Any] | None,
    'replaced': list[Any] | None,
    'unchanged': list[Any] | None,
    'missing_at_source': list[Any] | None,
    'secret_store_imported': bool | None,
    'node_role_needed': str | None,
    'config_upgrade': dict[str, Any] | None,
}, total=False)


#: What db.cli flow-steps does: list, show, set or retire a step list of the store (2.5.0).
FlowStepsRequest = TypedDict('FlowStepsRequest', {
    'operation': Required[str],
    'kind': str,
    'step': str,
    'flow_step': dict[str, Any],
    'flow_kind': dict[str, Any],
    'new': bool,
    'reason': str,
    'by': str,
    'apply': bool,
}, total=False)


#: What db.cli flow-steps read, wrote or would write (2.5.0).
FlowStepsAnswer = TypedDict('FlowStepsAnswer', {
    'operation': Required[str],
    'applied': Required[bool],
    'kinds': Required[list[Any]],
    'steps': Required[list[Any]],
    'changes': Required[list[str]],
}, total=False)


#: What one step function's plan form answers at step 0: planned on its facts, off by the entry's config, or refused by name (2.5.0).
StepPlanAnswer = TypedDict('StepPlanAnswer', {
    'step_function': Required[str],
    'state': Required[str],
    'off_field': Required[str | None],
    'off_value': Required[str | None],
    'reason': Required[str | None],
    'facts': Required[dict[str, Any]],
}, total=False)


#: The facts a step's plan names what it acts on by (2.5.0).
StepPlanFactsAnswer = TypedDict('StepPlanFactsAnswer', {
    'kind': str,
    'steps': int,
    'backup_id': str,
    'restore_id': str,
    'server_id': str,
    'job': str,
    'level': str,
    'script': str,
    'databases': list[str],
    'repository': str,
    'repository_folder': str,
    'encrypt': bool,
    'delete_source': bool,
    'repository_check': bool,
    'target': str,
    'copies': bool,
    'from_repository': bool,
    'copy_only': bool,
    'point_in_time': str | None,
    'file_types': str,
    'files': list[str],
    'phase': str,
    'in_physical_backup': bool,
    'replays': str,
    'certificate': str | None,
    'consistency': bool,
    'open_steps': int,
}, total=False)


#: What one step of a restore answers once it ran: its row of run_steps done, and what it did (2.5.0).
RunStepAnswer = TypedDict('RunStepAnswer', {
    'number': Required[int],
    'step': Required[str],
    'name': Required[str],
    'state': Required[str],
    'facts': Required[dict[str, Any]],
}, total=False)


__all__ = [
    'GateReportAnswer',
    'AskAnswer',
    'GateAnswer',
    'FileCopyAnswer',
    'FilePackAnswer',
    'FileRelayAnswer',
    'BackupPackAnswer',
    'FilePullPushAnswer',
    'BuildDigestAnswer',
    'FileChecksumAnswer',
    'CopyFilesAnswer',
    'BackupStopAnswer',
    'BackupFileListAnswer',
    'BackupFileAnswer',
    'BackupPruneAnswer',
    'FileDeleteAnswer',
    'FolderDeleteEmptyAnswer',
    'FoldersDeleteEmptyAnswer',
    'ReadFileAnswer',
    'ListFilesRequest',
    'ListFilesAnswer',
    'FileEncryptAnswer',
    'FileVerifyEncryptedAnswer',
    'FileFetchDecryptedAnswer',
    'FileDecryptOnHostAnswer',
    'FileDeleteVerifiedAnswer',
    'FilesDeleteVerifiedAnswer',
    'DatabaseListAnswer',
    'SchemaListAnswer',
    'DbInspectRequest',
    'TableInfoAnswer',
    'ObjectSourceAnswer',
    'DbActivityAnswer',
    'QueryPlanAnswer',
    'JobListAnswer',
    'TableLoadAnswer',
    'DescribeObjectAnswer',
    'DueCheckAnswer',
    'CheckObjectsAnswer',
    'CheckReferencesAnswer',
    'ConfigMigrationAnswer',
    'PostgresqlRecoveryAnswer',
    'ContainerStateAnswer',
    'OracleInstanceStateAnswer',
    'OracleDatabaseStateAnswer',
    'OracleNewestLogScnAnswer',
    'RestoreStepAnswer',
    'RestoreKeyAnswer',
    'RestoreMetadataAnswer',
    'VerifyRestoreAnswer',
    'BackupFileListingAnswer',
    'BackupStopSessionAnswer',
    'CopiedFileAnswer',
    'HashedFileAnswer',
    'ListedFileAnswer',
    'RestoredToAnswer',
    'OracleStateAnswer',
    'VerifiedDatabaseAnswer',
    'RestoreStepRunAnswer',
    'TargetHeldAnswer',
    'CleanupKeptAnswer',
    'CleanupNotDeletedAnswer',
    'StagingPruneAnswer',
    'CleanupForcedAnswer',
    'VerifiedCleanupAnswer',
    'JudgedBackupFileAnswer',
    'PruneBackupsJobAnswer',
    'PruneBackupsAnswer',
    'ScrubFileAnswer',
    'ScrubSkippedAnswer',
    'ScrubPrunedAnswer',
    'ScrubUnhashedAnswer',
    'ScrubHashedLateAnswer',
    'ScrubDiscardedAnswer',
    'ScrubDamagedAnswer',
    'ChainGapAnswer',
    'BackupScrubAnswer',
    'LateChecksumAnswer',
    'RepositoryCountsAnswer',
    'RepositoryCheckAnswer',
    'RefusedBackupEntryAnswer',
    'RefusedEntrySaidAnswer',
    'RefusedRestoreEntryAnswer',
    'RefusedRestoreSaidAnswer',
    'CheckEntriesAnswer',
    'ReceiptChainAnswer',
    'ReceiptBackupFileAnswer',
    'ScriptResultAnswer',
    'ScriptLineAnswer',
    'ReceiptStopStepAnswer',
    'ReceiptRestorePhaseAnswer',
    'RestoreScriptVerifiedAnswer',
    'RestoreStepDoneAnswer',
    'RestoreContinuedAnswer',
    'RestoreLandedAnswer',
    'RestorePlainDeletedAnswer',
    'RestoreStagedFileAnswer',
    'RestoreTransferredAnswer',
    'RestoreByIdAnswer',
    'CatalogCorrectRowsAnswer',
    'CatalogCorrectAnswer',
    'CatalogCorrectRunAnswer',
    'CatalogCorrectRunRequest',
    'CatalogSignExistingAnswer',
    'CatalogSignExistingRequest',
    'SigningRefusalAnswer',
    'ChainCoordinatesFailedAnswer',
    'ChainCoordinatesFillAnswer',
    'BackupAdoptedRunAnswer',
    'BackupAdoptAnswer',
    'BackupCataloguedAnswer',
    'BackupReceiptAnswer',
    'UnrecordedRunAnswer',
    'FullBasesAnswer',
    'FullBaseAnswer',
    'RansomCheckAnswer',
    'BackupScrubCountedAnswer',
    'ServerMetadataSummaryAnswer',
    'BackupLeftOutAnswer',
    'BackupTakenDatabaseAnswer',
    'BackupRunMetadataAnswer',
    'RestoreRunMetadataAnswer',
    'RetentionWindowAnswer',
    'RetentionRecordAnswer',
    'RmanChainRecordAnswer',
    'RmanChainAskedAnswer',
    'RedoThreadAnswer',
    'RedoThreadsRecordAnswer',
    'PlaintextSourceAnswer',
    'ToolChoiceAnswer',
    'BackupDatabaseAnswer',
    'CreateDbDockerAnswer',
    'MoveDbDockerAnswer',
    'MetricBatchRequest',
    'MetricBatchAnswer',
    'CheckCredentialsAnswer',
    'RunSqlcmdAnswer',
    'BackupChainRequest',
    'CopyBackupDirRequest',
    'CatalogCorrectRequest',
    'PrepareStagingRequest',
    'StagingChainRequest',
    'HostBlockRequest',
    'McpHostBlockRequest',
    'FileLoginRequest',
    'McpCopySourceRequest',
    'McpSshHostRequest',
    'McpStagingTargetRequest',
    'SqlcmdHostRequest',
    'McpSqlcmdHostRequest',
    'DockerHostRequest',
    'McpDockerHostRequest',
    'ShareLoginRequest',
    'McpShareLoginRequest',
    'CopyFileRequest',
    'CopyEncryptionRequest',
    'VerifiedFileRequest',
    'EmptyFolderRequest',
    'StagedFileRequest',
    'IncomingFileRequest',
    'BackupInstanceRequest',
    'McpBackupInstanceRequest',
    'AuthorizedByRequest',
    'MaintenanceWindowRequest',
    'McpWaitFactsRequest',
    'McpWaitServiceRequest',
    'McpWaitRestartRequest',
    'McpWaitUpdatesRequest',
    'TargetProfileRequest',
    'LastRunRequest',
    'SchemaSideRequest',
    'McpSchemaSideRequest',
    'DatabaseSideRequest',
    'McpDatabaseSideRequest',
    'RelaySideRequest',
    'McpRelaySideRequest',
    'TaskSourceRequest',
    'TaskProgramRequest',
    'TaskParameterRequest',
    'TaskNotifyRequest',
    'MetricClockRequest',
    'MetricItemRequest',
    'SeverityRemapRequest',
    'McpEncryptFileRequest',
    'McpBuildShowcaseRequest',
    'FinishStagingRequest',
    'PrepareStagingAnswer',
    'FinishStagingAnswer',
    'PruneStagedBackupsRequest',
    'RefusedCommandAnswer',
    'RegistrationAnswer',
    'LoginAtNewAddressAnswer',
    'ReplacedFieldAnswer',
    'ConfigEditAnswer',
    'SecretSetAnswer',
    'SecretRemoveAnswer',
    'SealSshKeyAnswer',
    'SealedFileAnswer',
    'EntryRemoveRequest',
    'EntryRemoveAnswer',
    'CredentialRemoveRequest',
    'CredentialRemoveAnswer',
    'InstanceRemoveRequest',
    'InstanceRemoveAnswer',
    'ReportServerRemoveRequest',
    'ReportServerRemoveAnswer',
    'AiKeyAnswer',
    'KeyRequestAnswer',
    'KeyStatusAnswer',
    'RunSqlAnswer',
    'McpAnswerAnswer',
    'McpRunSelectRequest',
    'McpRunSelectAnswer',
    'McpRunSelectDataAnswer',
    'McpRunSelectResultSetAnswer',
    'McpRunSelectMetricsAnswer',
    'McpRunSelectRenderedAnswer',
    'McpRunSelectFileAnswer',
    'McpListTargetsAnswer',
    'McpListObjectsDatabasesAnswer',
    'McpListObjectsSchemasAnswer',
    'McpListObjectsJobsAnswer',
    'McpListFilesFolderAnswer',
    'McpListFilesShareFolderAnswer',
    'McpListFilesBackupSetsAnswer',
    'McpListFilesPrunePlanAnswer',
    'McpReadInstanceStatusAnswer',
    'McpReadInstanceActivityAnswer',
    'McpReadInstanceTransactionsAnswer',
    'McpReadObjectTableAnswer',
    'McpReadObjectSourceAnswer',
    'McpReadQueryPlanAnswer',
    'McpReadFileContentAnswer',
    'McpReadFileSha256Answer',
    'McpReadHostFactsAnswer',
    'McpReadHostPortsAnswer',
    'McpReadNodeStatusAnswer',
    'McpReadNodeKeyAnswer',
    'McpReadConfigReferenceAnswer',
    'McpReadGuideAnswer',
    'McpCheckConfigObjectsAnswer',
    'McpCheckConfigReferencesAnswer',
    'McpCheckConfigCredentialsAnswer',
    'McpCheckConfigSecretsAnswer',
    'McpCheckConfigSecretLiteralsAnswer',
    'McpCheckConfigIdentifiersAnswer',
    'McpCheckInstanceMetadataAnswer',
    'McpCheckInstancePatchPrecheckAnswer',
    'McpCheckInstancePatchBuildAnswer',
    'McpCheckInstanceCompareDatabasesAnswer',
    'McpRunSqlScriptAnswer',
    'McpRunCmdAnswer',
    'McpRunBackupStopAnswer',
    'McpRunBackupStartAnswer',
    'McpManageStagingFinishAnswer',
    'McpManageStagingPrepareAnswer',
    'McpManageInstanceRemoveAnswer',
    'McpManageInstanceRemoveFromReportAnswer',
    'McpManageInstanceSetActiveAnswer',
    'McpManageInstanceAddAnswer',
    'McpManageCredentialRotatePasswordAnswer',
    'McpManageCredentialRemoveAnswer',
    'McpManageCredentialAddHostLoginAnswer',
    'McpManageCredentialAddShareLoginAnswer',
    'McpManageCredentialSealSshKeyAnswer',
    'McpManageSqlTaskAddCommandAnswer',
    'McpManageSqlTaskAddTargetAnswer',
    'McpManageMetricSwitchAnswer',
    'McpManageMetricSetSeverityAnswer',
    'McpManageMetricSetEnvAnswer',
    'McpManageAppCommandSetAnswer',
    'McpManageConfigRemoveEntryAnswer',
    'McpManageConfigUpgradeAnswer',
    'McpManageConfigStandardizeNamesAnswer',
    'McpManageConfigLiftExampleAnswer',
    'McpManageConfigEncryptSecretsAnswer',
    'McpManageHostRestartHostAnswer',
    'McpManageHostInstallUpdatesAnswer',
    'McpManageHostServiceAnswer',
    'McpManageJobDisableAnswer',
    'McpManageJobStartAnswer',
    'McpManageLabDatabaseMoveAnswer',
    'McpManageLabDatabaseCreateAnswer',
    'McpKillSessionAnswer',
    'McpShrinkLogAnswer',
    'McpApplyPatchAnswer',
    'McpCopySchemaAnswer',
    'McpCopyInstanceMetadataReplayAnswer',
    'McpCopyInstanceMetadataExportAnswer',
    'McpCopyFilesDirectAnswer',
    'McpCopyFilesRelayAnswer',
    'McpSendFileFileAnswer',
    'McpSendFileArchiveAnswer',
    'McpDeleteFilesStrayFileAnswer',
    'McpDeleteFilesVerifiedAnswer',
    'McpDeleteFilesEmptyFoldersAnswer',
    'McpDeleteFilesShareFileAnswer',
    'McpEncryptFileAnswer',
    'McpRequestKeyAnswer',
    'McpCreateToolRootAnswer',
    'McpExportConfigAnswer',
    'McpImportConfigAnswer',
    'McpBuildShowcaseAnswer',
    'McpBuildInventorySummaryAnswer',
    'McpReadQueryPlanDataAnswer',
    'McpRunSqlWriteAnswer',
    'McpRunSqlWriteRenderedAnswer',
    'McpCheckInstanceRestoreAnswer',
    'McpRunRestoreEntryPlanAnswer',
    'McpRunRestoreEntryStartedAnswer',
    'McpReadStoreSchemaAnswer',
    'McpReadStoreQueryAnswer',
    'McpPrintedTextAnswer',
    'McpListObjectsDatabasesRequest',
    'McpListObjectsSchemasRequest',
    'McpListObjectsJobsRequest',
    'McpListFilesFolderRequest',
    'McpListFilesShareFolderRequest',
    'McpListFilesBackupSetsRequest',
    'McpListFilesPrunePlanRequest',
    'McpReadInstanceStatusRequest',
    'McpReadInstanceRequestsRequest',
    'McpReadInstanceBlockingRequest',
    'McpReadInstanceWaitsRequest',
    'McpReadInstanceTopQueriesRequest',
    'McpReadInstanceDeadlocksRequest',
    'McpReadInstanceErrorlogRequest',
    'McpReadInstanceTransactionsRequest',
    'McpReadObjectTableRequest',
    'McpReadObjectSourceRequest',
    'McpReadQueryPlanRequest',
    'McpReadFileContentRequest',
    'McpReadFileSha256Request',
    'McpReadHostFactsRequest',
    'McpReadHostPortsRequest',
    'McpReadNodeStatusRequest',
    'McpReadNodeKeyRequest',
    'McpCheckConfigObjectsRequest',
    'McpCheckConfigReferencesRequest',
    'McpCheckConfigCredentialsRequest',
    'McpCheckConfigSecretsRequest',
    'McpCheckConfigSecretLiteralsRequest',
    'McpCheckConfigIdentifiersRequest',
    'McpCheckInstanceMetadataRequest',
    'McpCheckInstancePatchPrecheckRequest',
    'McpCheckInstancePatchBuildRequest',
    'McpCheckInstanceCompareDatabasesRequest',
    'McpRunSqlWriteRequest',
    'McpRunSqlScriptRequest',
    'McpRunCmdRequest',
    'McpRunBackupStopRequest',
    'McpRunBackupStartRequest',
    'McpManageStagingFinishRequest',
    'McpManageStagingPrepareRequest',
    'McpManageInstanceRemoveRequest',
    'McpManageInstanceRemoveFromReportRequest',
    'McpManageInstanceSetActiveRequest',
    'McpManageInstanceAddRequest',
    'McpManageCredentialRotatePasswordRequest',
    'McpManageCredentialRemoveRequest',
    'McpManageCredentialAddHostLoginRequest',
    'McpManageCredentialAddShareLoginRequest',
    'McpManageCredentialSealSshKeyRequest',
    'McpManageSqlTaskAddCommandRequest',
    'McpManageSqlTaskAddTargetRequest',
    'McpManageMetricSwitchRequest',
    'McpManageMetricSetSeverityRequest',
    'McpManageMetricSetEnvRequest',
    'McpManageAppCommandSetRequest',
    'McpManageConfigRemoveEntryRequest',
    'McpManageConfigUpgradeRequest',
    'McpManageConfigStandardizeNamesRequest',
    'McpManageConfigLiftExampleRequest',
    'McpManageConfigEncryptSecretsRequest',
    'McpManageHostRestartHostRequest',
    'McpManageHostInstallUpdatesRequest',
    'McpManageHostStopServiceRequest',
    'McpManageHostRestartServiceRequest',
    'McpManageHostStartServiceRequest',
    'McpManageJobDisableRequest',
    'McpManageJobStartRequest',
    'McpManageLabDatabaseMoveRequest',
    'McpManageLabDatabaseCreateRequest',
    'McpKillSessionRequest',
    'McpShrinkLogRequest',
    'McpApplyPatchRequest',
    'McpCopySchemaRequest',
    'McpCopyInstanceMetadataReplayRequest',
    'McpCopyInstanceMetadataExportRequest',
    'McpCopyFilesDirectRequest',
    'McpCopyFilesRelayRequest',
    'McpCopyOneFileRequest',
    'McpCopyArchiveRequest',
    'McpDeleteFilesStrayFileRequest',
    'McpDeleteFilesVerifiedRequest',
    'McpDeleteFilesEmptyFoldersRequest',
    'McpDeleteFilesShareFileRequest',
    'McpCheckInstanceRestoreRequest',
    'McpRunRestoreEntryRequest',
    'McpReadStoreSchemaRequest',
    'McpReadStoreQueryRequest',
    'RunCmdAnswer',
    'TraceSessionAnswer',
    'DbStatusAnswer',
    'ProbeHostAnswer',
    'TargetListAnswer',
    'InventorySummaryAnswer',
    'SelfStatusAnswer',
    'SelfStatusStoreAnswer',
    'SecretCheckAnswer',
    'IdentifierScanAnswer',
    'ExampleLiftAnswer',
    'ShowcaseAnswer',
    'CompareDatabasesAnswer',
    'CopySchemaAnswer',
    'CopySchemaDestinationAnswer',
    'AuthorizeRequest',
    'AskRequest',
    'HostOperationRequest',
    'SqlserverEmergencyRequest',
    'SqlserverPatchRequest',
    'SqlserverInstanceRequest',
    'FileTransferRequest',
    'BackupPackRequest',
    'BuildDigestRequest',
    'FileChecksumRequest',
    'CopyFilesRequest',
    'BackupStopRequest',
    'BackupFilesRequest',
    'FileDeleteRequest',
    'FolderDeleteEmptyRequest',
    'FoldersDeleteEmptyRequest',
    'ReadFileRequest',
    'FileEncryptRequest',
    'FileVerifyEncryptedRequest',
    'FileFetchDecryptedRequest',
    'FileDecryptOnHostRequest',
    'FileDeleteVerifiedRequest',
    'FilesDeleteVerifiedRequest',
    'CatalogRequest',
    'TableLoadRequest',
    'DescribeObjectRequest',
    'DueCheckRequest',
    'ConfigCheckRequest',
    'CredentialsCheckRequest',
    'ConfigMigrationRequest',
    'RestoreStepRequest',
    'RemoteTargetRequest',
    'RestoreKeyRequest',
    'RestoreMetadataRequest',
    'VerifyRestoreRequest',
    'BackupDatabaseRequest',
    'CreateDbDockerRequest',
    'MoveDbDockerRequest',
    'RunSqlcmdRequest',
    'SmbRequest',
    'SmbListAnswer',
    'SmbGetAnswer',
    'SmbDeleteAnswer',
    'SmbCredentialAnswer',
    'InstanceAddRequest',
    'RemoteCredentialAddRequest',
    'SqlCommandAddRequest',
    'SqlTargetAddRequest',
    'AddSqlRequest',
    'MetricToggleRequest',
    'MetricSeverityRequest',
    'InstanceActiveRequest',
    'MetricEnvRequest',
    'AppCommandSetRequest',
    'SecretSetRequest',
    'SecretRemoveRequest',
    'SealSshKeyRequest',
    'SealedFileRequest',
    'AiKeyRequest',
    'KeyRequestRequest',
    'KeyStatusRequest',
    'RunSqlRequest',
    'RunCmdRequest',
    'TraceSessionRequest',
    'DbStatusRequest',
    'ProbeHostRequest',
    'ListingRequest',
    'SelfStatusRequest',
    'InventorySummaryRequest',
    'CheckSecretRequest',
    'RotatePasswordRequest',
    'IdentifierScanRequest',
    'SecretLiteralsRequest',
    'ExampleLiftRequest',
    'ShowcaseRequest',
    'CompareDatabasesRequest',
    'CopySchemaRequest',
    'InitRequest',
    'InitAnswer',
    'GuideRequest',
    'GuideAnswer',
    'EncryptSecretRequest',
    'EncryptSecretAnswer',
    'ExportDataRequest',
    'ExportDataAnswer',
    'ImportDataRequest',
    'ImportDataAnswer',
    'FlowStepsRequest',
    'FlowStepsAnswer',
    'StepPlanAnswer',
    'StepPlanFactsAnswer',
    'RunStepAnswer',
]
