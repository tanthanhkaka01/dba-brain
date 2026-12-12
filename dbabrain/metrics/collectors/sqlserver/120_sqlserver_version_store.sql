-- STORAGE_VERSION_STORE (SQL Server, every version): the tempdb version store, the snapshot
-- transaction that holds it, and the persistent version store of each ADR database (2019+).
--
-- The 2026-12-11 SQL Server audit, gap 7: STORAGE_TEMP_SPACE prints version_store_mb and grades only
-- tempdb's fullness. The version store cannot be cleaned past the oldest active snapshot transaction,
-- so one forgotten session under SNAPSHOT / READ_COMMITTED_SNAPSHOT grows it until tempdb is full -
-- and by then the fullness alarm names tempdb, not the session. With Accelerated Database Recovery
-- (2019+) the versions live inside the user database instead (the persistent version store), where
-- tempdb's numbers never show them; Microsoft's guidance is to watch its size when ADR is on.
--
-- Rows:
-- * version_store - tempdb's version store in MB and as a share of tempdb's data files. Recorded, not
--   graded: its size follows the workload; the row below names what keeps it from shrinking.
-- * oldest_snapshot_transaction - sys.dm_tran_active_snapshot_database_transactions' oldest, in
--   seconds, with its session, login, host and client address: >= @snapshot_warning_seconds WARNING,
--   >= @snapshot_critical_seconds CRITICAL (the same hour / four hours LOCK_TRANSACTION_HOLDERS uses
--   for a lock holder - no published source gives a number for this one). None open is OK.
-- * pvs :: <database> - one row per database with ADR on: persistent_version_store_size_kb in MB and
--   as a share of the database's data files. Recorded, not graded (no published number). Read through
--   dynamic SQL only where sys.dm_tran_persistent_version_store_stats exists, so the file compiles on
--   2008 R2 - 2017; a read that fails is one LOGGING row saying why, never a failed metric.
--
-- tempdb's size is summed from tempdb.sys.database_files, not dm_db_file_space_usage.total_page_count,
-- which does not exist before 2012. No CONCAT / IIF: this file runs on 2008 R2.
SET NOCOUNT ON;
DECLARE @snapshot_warning_seconds int = 3600;
DECLARE @snapshot_critical_seconds int = 14400;

DECLARE @results TABLE (
    metric_item varchar(256) NOT NULL,
    metric_value varchar(64) NULL,
    metric_unit varchar(32) NULL,
    status varchar(16) NOT NULL,
    message varchar(2000) NOT NULL
);

DECLARE @version_store_mb decimal(19,2), @tempdb_data_mb decimal(19,2);
SELECT @version_store_mb = SUM(version_store_reserved_page_count) * 8.0 / 1024.0
FROM tempdb.sys.dm_db_file_space_usage;
SELECT @tempdb_data_mb = SUM(CAST(size AS bigint)) * 8.0 / 1024.0
FROM tempdb.sys.database_files
WHERE type = 0;

INSERT INTO @results (metric_item, metric_value, metric_unit, status, message)
SELECT
    'version_store',
    ISNULL(CAST(@version_store_mb AS varchar(32)), '-1'),
    'MB',
    'OK',
    'version_store_mb=' + ISNULL(CAST(@version_store_mb AS varchar(32)), 'N/A')
    + ', tempdb_data_mb=' + ISNULL(CAST(@tempdb_data_mb AS varchar(32)), 'N/A')
    + ', share_of_tempdb_pct=' + ISNULL(CAST(CAST(@version_store_mb * 100.0 / NULLIF(@tempdb_data_mb, 0) AS decimal(10,2)) AS varchar(32)), 'N/A')
    + ', graded=no - its size follows the workload; oldest_snapshot_transaction names what holds it';

DECLARE @snap_count int;
SELECT @snap_count = COUNT(*) FROM sys.dm_tran_active_snapshot_database_transactions;

INSERT INTO @results (metric_item, metric_value, metric_unit, status, message)
SELECT TOP (1)
    'oldest_snapshot_transaction',
    CAST(t.elapsed_time_seconds AS varchar(32)),
    'seconds',
    CASE
        WHEN t.elapsed_time_seconds >= @snapshot_critical_seconds THEN 'CRITICAL'
        WHEN t.elapsed_time_seconds >= @snapshot_warning_seconds THEN 'WARNING'
        ELSE 'OK'
    END,
    'elapsed_seconds=' + CAST(t.elapsed_time_seconds AS varchar(20))
    + ', spid=' + CAST(t.session_id AS varchar(20))
    + ', transaction_id=' + CAST(t.transaction_id AS varchar(32))
    + ', snapshot_transactions_open=' + CAST(@snap_count AS varchar(10))
    + ', session_status=' + ISNULL(CAST(s.status AS varchar(30)), '')
    + ', login=' + ISNULL(REPLACE(CAST(s.login_name AS varchar(128)), ',', ' '), '')
    + ', host=' + ISNULL(REPLACE(CAST(s.host_name AS varchar(128)), ',', ' '), '')
    + ', client_ip=' + ISNULL(CAST(c.client_net_address AS varchar(48)), '')
    + ', program=' + ISNULL(REPLACE(CAST(s.program_name AS varchar(128)), ',', ' '), '')
    + ', warning_seconds=' + CAST(@snapshot_warning_seconds AS varchar(10))
    + ', critical_seconds=' + CAST(@snapshot_critical_seconds AS varchar(10))
FROM sys.dm_tran_active_snapshot_database_transactions AS t
LEFT JOIN sys.dm_exec_sessions AS s
    ON s.session_id = t.session_id
LEFT JOIN sys.dm_exec_connections AS c
    ON c.session_id = t.session_id
   AND c.parent_connection_id IS NULL
ORDER BY t.elapsed_time_seconds DESC;

IF NOT EXISTS (SELECT 1 FROM @results WHERE metric_item = 'oldest_snapshot_transaction')
    INSERT INTO @results (metric_item, metric_value, metric_unit, status, message)
    VALUES ('oldest_snapshot_transaction', '0', 'seconds', 'OK',
            'No snapshot transaction is open.');

-- The persistent version store, only where the view exists (SQL Server 2019 and later).
IF OBJECT_ID('sys.dm_tran_persistent_version_store_stats') IS NOT NULL
BEGIN
    BEGIN TRY
        INSERT INTO @results (metric_item, metric_value, metric_unit, status, message)
        EXEC sys.sp_executesql N'
            SELECT
                CAST(''pvs :: '' + d.name COLLATE DATABASE_DEFAULT AS varchar(256)),
                CAST(CAST(p.persistent_version_store_size_kb / 1024.0 AS decimal(19,2)) AS varchar(64)),
                ''MB'',
                ''OK'',
                CAST(''database='' + d.name COLLATE DATABASE_DEFAULT
                    + '', pvs_mb='' + CAST(CAST(p.persistent_version_store_size_kb / 1024.0 AS decimal(19,2)) AS varchar(32))
                    + '', data_mb='' + ISNULL(CAST(CAST(f.data_mb AS decimal(19,2)) AS varchar(32)), ''N/A'')
                    + '', share_of_data_pct='' + ISNULL(CAST(CAST(p.persistent_version_store_size_kb / 1024.0 * 100.0
                                                         / NULLIF(f.data_mb, 0) AS decimal(10,2)) AS varchar(32)), ''N/A'')
                    + '', aborted_transactions='' + ISNULL(CAST(p.current_aborted_transaction_count AS varchar(20)), ''N/A'')
                    + '', oldest_active_transaction_id='' + ISNULL(CAST(p.oldest_active_transaction_id AS varchar(32)), ''none'')
                    + '', graded=no - no published threshold'' AS varchar(2000))
            FROM sys.dm_tran_persistent_version_store_stats AS p
            JOIN sys.databases AS d
                ON d.database_id = p.database_id
            LEFT JOIN (SELECT database_id, SUM(CAST(size AS bigint)) * 8.0 / 1024.0 AS data_mb
                       FROM sys.master_files WHERE type = 0 GROUP BY database_id) AS f
                ON f.database_id = p.database_id
            WHERE d.is_accelerated_database_recovery_on = 1;';
    END TRY
    BEGIN CATCH
        INSERT INTO @results (metric_item, metric_value, metric_unit, status, message)
        VALUES ('pvs', 'UNREADABLE', NULL, 'LOGGING',
                'The persistent version store could not be read: ' + LEFT(REPLACE(ERROR_MESSAGE(), ',', ' '), 900));
    END CATCH
END

SELECT metric_item, metric_value, metric_unit, status, message
FROM @results;
