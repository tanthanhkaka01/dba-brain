SELECT
    CAST(d.name COLLATE DATABASE_DEFAULT AS varchar(256)) AS metric_item,
    CAST(d.log_reuse_wait_desc COLLATE DATABASE_DEFAULT AS varchar(256)) AS metric_value,
    CAST('desc' AS varchar(32)) AS metric_unit,
    CASE
        -- An AUTO_CLOSE database is shut after its last connection and recovered again at the next one, so a
        -- collection that falls into that second reads RECOVERING (2.7.0.74: one test database, 37 CRITICAL readings
        -- in six days, each gone at the next). Every other state, and RECOVERING without AUTO_CLOSE, is as below.
        WHEN d.state_desc = 'RECOVERING' AND d.is_auto_close_on = 1 THEN 'LOGGING'

        WHEN d.state_desc <> 'ONLINE' THEN 'CRITICAL'

        WHEN d.log_reuse_wait_desc IN (
            'NOTHING',
            'CHECKPOINT'
        ) THEN 'OK'

        WHEN d.log_reuse_wait_desc IN (
            'LOG_BACKUP',
            'ACTIVE_BACKUP_OR_RESTORE',
            'ACTIVE_TRANSACTION',
            'OLDEST_PAGE',
            'REPLICATION',
            'AVAILABILITY_REPLICA',
            -- Kept in step with the modern variant: Microsoft documents this as "routine, and
            -- typically brief", DBCC CHECKDB is what usually causes it, and the value outlives
            -- the check because log_reuse_wait_desc is only recomputed when truncation is next
            -- attempted. See the comment there for the measurement behind it.
            'DATABASE_SNAPSHOT_CREATION'
        ) THEN 'LOGGING'

        -- An unrecognised reason stays CRITICAL: it is worth a look precisely because nobody has
        -- decided what it means yet.
        ELSE 'CRITICAL'
    END AS status,
    CAST(
        'database=' + d.name COLLATE DATABASE_DEFAULT
        + ', state=' + d.state_desc COLLATE DATABASE_DEFAULT
        + ', recovery_model=' + d.recovery_model_desc COLLATE DATABASE_DEFAULT
        + ', log_reuse_wait=' + d.log_reuse_wait_desc COLLATE DATABASE_DEFAULT
        + ', auto_close=' + CAST(d.is_auto_close_on AS varchar(1))
        + CASE WHEN d.state_desc = 'RECOVERING' AND d.is_auto_close_on = 1
               THEN ', note=AUTO_CLOSE is on: read while the database opens for its next connection' ELSE '' END
        AS varchar(4000)
    ) AS message
FROM sys.databases d
WHERE d.database_id > 4;