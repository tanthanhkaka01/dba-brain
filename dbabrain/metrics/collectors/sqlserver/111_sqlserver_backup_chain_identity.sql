-- BACKUP_CHAIN_IDENTITY (2.1): will the next DIFF and the next LOG taken here build on this server's
-- own backups? A database swapped for a restored copy, restored over, attached from copied files, or
-- dropped and recreated keeps its name, and nothing said so the day it happened.
--
-- Judged from what SQL Server itself records, never from a name: the base of the next DIFF is the
-- primary file's differential_base_guid, the backup_set_uuid of the FULL it builds on; the start of the
-- next LOG is sys.database_recovery_status.last_log_backup_lsn, the last_lsn of the LOG before it.
--
-- "Taken here" is a backupset row no RESTORE wrote. A RESTORE copies the backup's header into msdb as
-- a backupset row of its own, with the source's server name and database_guid, and points
-- restorehistory at it: until 2.1 those rows were read as FULLs of this server, and a lab loaded by
-- restores only (no backup ever taken on it) was CRITICAL on every database. A backup taken here and
-- restored here has one row, the BACKUP's own, which restorehistory points at too: until 2.10.0 it was
-- left out, so a FULL restored on its own server read as one this server never took. The server's name
-- tells the two apart - SERVERPROPERTY('ServerName'), which BACKUP writes, and not @@SERVERNAME, which
-- keeps the old name of a renamed machine.
--
-- A FULL that has just finished has moved the base before its msdb row is written: a base found
-- nowhere in msdb while a BACKUP runs on that database is not judged this time (without VIEW SERVER
-- STATE, while the base is under a day old).
-- Read only: sys.databases, sys.master_files, sys.database_recovery_status, sys.dm_exec_requests,
-- msdb.dbo.backupset, msdb.dbo.restorehistory. No CONCAT / IIF (2012+): 2005 on.
WITH taken_here AS
(
    -- Every backup this server's msdb holds that a BACKUP wrote here, not a RESTORE of another server's.
    SELECT bs.backup_set_id, bs.database_name, bs.type, bs.is_copy_only, bs.backup_set_uuid,
           bs.backup_finish_date, bs.last_lsn
    FROM msdb.dbo.backupset AS bs
    WHERE NOT EXISTS (SELECT 1 FROM msdb.dbo.restorehistory AS rh
                      WHERE rh.backup_set_id = bs.backup_set_id
                        AND bs.server_name COLLATE DATABASE_DEFAULT
                            <> CAST(SERVERPROPERTY('ServerName') AS nvarchar(128)) COLLATE DATABASE_DEFAULT)
),
last_full AS
(
    SELECT th.database_name, th.backup_set_uuid, th.backup_finish_date,
           ROW_NUMBER() OVER (PARTITION BY th.database_name ORDER BY th.backup_finish_date DESC) AS rn
    FROM taken_here AS th
    WHERE th.type = 'D' AND th.is_copy_only = 0
),
last_log AS
(
    SELECT th.database_name, th.last_lsn, th.backup_finish_date,
           ROW_NUMBER() OVER (PARTITION BY th.database_name ORDER BY th.backup_finish_date DESC, th.last_lsn DESC) AS rn
    FROM taken_here AS th
    WHERE th.type = 'L' AND th.is_copy_only = 0
),
facts AS
(
    SELECT
        CAST(d.name COLLATE DATABASE_DEFAULT AS varchar(256)) AS database_name,
        CAST(d.recovery_model_desc COLLATE DATABASE_DEFAULT AS varchar(64)) AS recovery_model,
        mf.file_id AS primary_seen,
        mf.differential_base_guid AS base_guid,
        mf.differential_base_time AS base_time,
        lf.backup_set_uuid AS full_uuid,
        lf.backup_finish_date AS full_finish,
        drs.last_log_backup_lsn AS log_lsn,
        ll.last_lsn AS log_last_lsn,
        ll.backup_finish_date AS log_finish,
        -- The base as a backup this server took (under any name), its name and date: a FULL, or a file /
        -- partial backup of the primary filegroup, which is a differential base as well.
        (SELECT TOP 1 CAST(th.database_name COLLATE DATABASE_DEFAULT AS varchar(256)) FROM taken_here AS th
          WHERE th.backup_set_uuid = mf.differential_base_guid AND th.type IN ('D', 'F', 'P')
          ORDER BY th.backup_finish_date DESC) AS base_here_name,
        (SELECT TOP 1 th.backup_finish_date FROM taken_here AS th
          WHERE th.backup_set_uuid = mf.differential_base_guid AND th.type IN ('D', 'F', 'P')
          ORDER BY th.backup_finish_date DESC) AS base_here_finish,
        -- The base as msdb holds it at all: a RESTORE's row names the server the FULL was taken on.
        (SELECT TOP 1 CAST(bs.server_name AS varchar(256)) FROM msdb.dbo.backupset AS bs
          WHERE bs.backup_set_uuid = mf.differential_base_guid
          ORDER BY bs.backup_finish_date DESC) AS base_seen_server,
        CASE WHEN EXISTS (SELECT 1 FROM sys.dm_exec_requests AS er
                           WHERE er.database_id = d.database_id AND er.command LIKE 'BACKUP%')
             THEN 1 ELSE 0 END AS backup_running,
        CASE WHEN HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW SERVER STATE') = 1 THEN 1 ELSE 0 END AS sees_requests,
        CASE WHEN CAST(SERVERPROPERTY('IsHadrEnabled') AS int) = 1 THEN 1 ELSE 0 END AS hadr
    FROM sys.databases AS d
    JOIN sys.database_recovery_status AS drs
        ON drs.database_id = d.database_id
    LEFT JOIN sys.master_files AS mf
        ON mf.database_id = d.database_id AND mf.file_id = 1
    LEFT JOIN last_full AS lf
        ON lf.database_name = d.name COLLATE DATABASE_DEFAULT AND lf.rn = 1
    LEFT JOIN last_log AS ll
        ON ll.database_name = d.name COLLATE DATABASE_DEFAULT AND ll.rn = 1
    WHERE d.database_id > 4
      AND d.state = 0
      AND d.source_database_id IS NULL
),
judged AS
(
    SELECT f.*,
        CASE
            -- No FULL taken here under this name: nothing to hold it to (BACKUP_AGE judges a missing one).
            WHEN f.full_uuid IS NULL THEN 'none'
            -- The primary file not visible to this login: no fact to judge by.
            WHEN f.primary_seen IS NULL THEN 'unseen'
            -- Never a FULL since it was created or attached: a DIFF now fails outright.
            WHEN f.base_guid IS NULL THEN 'no_base'
            WHEN f.base_guid = f.full_uuid THEN 'same'
            -- A file or partial backup taken here after the last FULL is the base now: the chain is whole.
            WHEN f.base_here_finish IS NOT NULL AND f.base_here_finish >= f.full_finish THEN 'same'
            -- The base is a backup this server took, but older than this name's last FULL.
            WHEN f.base_here_finish IS NOT NULL THEN 'older_base'
            -- A FULL found nowhere in msdb while a BACKUP runs: it has just finished; judged next time.
            WHEN f.base_seen_server IS NULL AND f.backup_running = 1 THEN 'busy'
            -- A login that cannot see other sessions cannot rule that out; a base under a day old is left to
            -- the next collection (a FULL that has just finished cannot leave an older one).
            WHEN f.base_seen_server IS NULL AND f.sees_requests = 0
                 AND f.base_time >= DATEADD(hour, -24, GETDATE()) THEN 'busy'
            -- In an availability group the FULL may have been taken on another replica.
            WHEN f.hadr = 1 THEN 'replica'
            ELSE 'foreign_base'
        END AS diff_verdict,
        CASE
            WHEN f.recovery_model = 'SIMPLE' OR f.log_last_lsn IS NULL THEN 'none'
            -- FULL / BULK_LOGGED, log backups taken here, and no log chain now: the next LOG fails.
            WHEN f.log_lsn IS NULL THEN 'log_chain'
            -- The next LOG starts before the end of the last one taken here: the chain forked (restored to
            -- an earlier point, or another database now holds the name). A LOG just finished moves
            -- last_log_backup_lsn forward, never back, so this is no race.
            WHEN f.log_lsn < f.log_last_lsn THEN 'log_fork'
            ELSE 'same'
        END AS log_verdict
    FROM facts AS f
),
graded AS
(
    SELECT j.*,
        CASE
            WHEN j.diff_verdict IN ('no_base', 'foreign_base') THEN 'CRITICAL'
            WHEN j.diff_verdict = 'older_base' OR j.log_verdict IN ('log_chain', 'log_fork') THEN 'WARNING'
            ELSE 'OK'
        END AS status
    FROM judged AS j
)
SELECT
    database_name AS metric_item,
    CAST(CASE WHEN status = 'OK' THEN '0' ELSE '1' END AS varchar(32)) AS metric_value,
    CAST('replaced' AS varchar(32)) AS metric_unit,
    status,
    CAST(
        CASE diff_verdict
            WHEN 'none' THEN
                'Database ' + database_name + ': no FULL taken on this server in msdb (a restore''s record is not one) - '
                + 'nothing to hold it to; BACKUP_AGE judges a missing backup.'
            WHEN 'unseen' THEN
                'Database ' + database_name + ': its primary file is not visible to this login - not judged.'
            WHEN 'no_base' THEN
                'Database ' + database_name + ' has had no FULL since it was created or attached (no differential base), '
                + 'after its last FULL here (' + CONVERT(varchar(19), full_finish, 120) + '): the next DIFF fails '
                + 'and a LOG has no chain until a new FULL.'
            WHEN 'foreign_base' THEN
                'Database ' + database_name + ': the next DIFF builds on a FULL this server never took ('
                + CASE WHEN base_seen_server IS NULL THEN 'not in msdb'
                       ELSE 'taken on ' + base_seen_server + ', restored here' END
                + ', ' + ISNULL(CONVERT(varchar(19), base_time, 120), '?') + '), not on its last FULL here ('
                + CONVERT(varchar(19), full_finish, 120) + '): it was restored over, replaced or attached. '
                + 'Its DIFFs and LOGs cannot be restored from this server''s backups until a new FULL.'
            WHEN 'older_base' THEN
                'Database ' + database_name + ': the next DIFF builds on the backup of ' + base_here_name + ' taken '
                + CONVERT(varchar(19), base_here_finish, 120) + ', not on its last FULL ('
                + CONVERT(varchar(19), full_finish, 120) + '): restored from that FULL, or swapped in under this '
                + 'name. A restore needs that backup; a new FULL makes the last one its base again.'
            WHEN 'busy' THEN
                'Database ' + database_name + ': a backup is finishing - judged at the next collection.'
            WHEN 'replica' THEN
                'Database ' + database_name + ': its DIFF base is not a FULL taken on this replica; in an '
                + 'availability group it may be another replica''s - not judged here.'
            ELSE
                'Database ' + database_name + ': the next DIFF builds on a backup taken here ('
                + CONVERT(varchar(19), ISNULL(base_here_finish, full_finish), 120) + ').'
        END
        + CASE log_verdict
            WHEN 'log_chain' THEN
                ' ' + recovery_model + ' recovery with LOG backups taken here (last ' + CONVERT(varchar(19), log_finish, 120)
                + ') and no log chain now (last_log_backup_lsn NULL - the log truncates as in SIMPLE: the recovery '
                + 'model was switched, or no FULL since): the next LOG fails until a FULL is taken after it.'
            WHEN 'log_fork' THEN
                ' The log chain forked: the next LOG starts at LSN ' + CAST(log_lsn AS varchar(40))
                + ', before the end of the last LOG taken here (' + CAST(log_last_lsn AS varchar(40)) + ', '
                + CONVERT(varchar(19), log_finish, 120) + ') - restored to an earlier point, or another database '
                + 'holds the name; the LOGs after that point are of a database no longer here.'
            ELSE ''
          END
    AS varchar(1000)) AS message
FROM graded
ORDER BY database_name;
