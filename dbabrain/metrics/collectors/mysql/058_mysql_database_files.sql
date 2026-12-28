-- DATABASE_FILE_INVENTORY (MySQL 8.0 and later): where the server keeps its files and what each place comes to.
--
-- A list, and it grades nothing. The files a person looks after are a row each: the system tablespace, the undo and the
-- temporary ones, each general tablespace. A table has a file of its own (innodb_file_per_table), thousands of them on a
-- large server and none with a limit, so those are one row a schema: how many, and what they come to. The redo log is what
-- the server states of it (8.0.30+, else not listed), and the binary logs no table lists.
--
-- One line a fact, " | " between them and the path last: a path may hold a comma.
SELECT
    CAST(q.item AS CHAR(400)) AS metric_item,
    CAST(ROUND(q.bytes / 1048576, 2) AS CHAR(64)) AS metric_value,
    CAST('MB' AS CHAR(32)) AS metric_unit,
    'LOGGING' AS status,
    CONCAT(q.said, ' | size_mb=', ROUND(q.bytes / 1048576, 2), ' | ', q.grows, ' | path=', COALESCE(q.path, 'not shown to this login')) AS message
FROM (
    SELECT
        1 AS sort_group,
        CONCAT('file:', t.NAME) AS item,
        t.FILE_SIZE AS bytes,
        CONCAT('kind=', CASE t.SPACE_TYPE WHEN 'Undo' THEN 'undo' ELSE 'tablespace' END, ' | group=', t.NAME) AS said,
        'growth=as needed | max_mb=unlimited' AS grows,
        (SELECT MIN(d.PATH) FROM information_schema.INNODB_DATAFILES AS d WHERE d.SPACE = t.SPACE) AS path
    FROM information_schema.INNODB_TABLESPACES AS t
    WHERE t.SPACE_TYPE <> 'Single'
    UNION ALL
    SELECT 2, CONCAT('database:', s.db), s.bytes, CONCAT('kind=database | database=', s.db, ' | files=', s.files),
           'growth=as needed | max_mb=unlimited', CONCAT(@@datadir, s.db)
    FROM (
        SELECT x.db, COUNT(*) AS files, SUM(x.bytes) AS bytes
        FROM (SELECT SUBSTRING_INDEX(NAME, '/', 1) AS db, FILE_SIZE AS bytes
              FROM information_schema.INNODB_TABLESPACES WHERE SPACE_TYPE = 'Single') AS x
        GROUP BY x.db
    ) AS s
    UNION ALL
    SELECT 3, 'redo_log', CAST(g.VARIABLE_VALUE AS SIGNED), 'kind=redo',
           CONCAT('growth=as needed | max_mb=', COALESCE((SELECT ROUND(v.VARIABLE_VALUE / 1048576) FROM performance_schema.global_variables AS v
                                                          WHERE v.VARIABLE_NAME = 'innodb_redo_log_capacity'), 'not stated'),
                  ' (innodb_redo_log_capacity)'),
           CONCAT(@@innodb_log_group_home_dir, '#innodb_redo')
    FROM performance_schema.global_status AS g
    WHERE g.VARIABLE_NAME = 'Innodb_redo_log_physical_size'
) AS q
ORDER BY q.sort_group, q.bytes DESC, q.item;
