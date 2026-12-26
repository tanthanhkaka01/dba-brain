-- DATABASE_FILE_INVENTORY (Oracle 12c and later): every physical file of the database - the data and undo files, the temp files,
-- the online and standby redo log members and the control files - with its size, what of it is used, the step it grows by and
-- how far.
--
-- A list, and it grades nothing: whether a tablespace is filling is STORAGE_DATA_FILE_SPACE's and TABLESPACE_FREE_SPACE's. The
-- server page prints it as one table.
--
-- The CDB_ views: in a pluggable database they show its own files, in the root every open container's, and in a database without
-- containers all of it. A closed container's files are not in them.
--
-- One line a fact, " | " between them and the path last: a path may hold a comma.
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT 1 AS sort_group,
           SUBSTR(df.file_name, 1, 256) AS metric_item,
           TO_CHAR(ROUND(df.bytes / 1048576, 2)) AS metric_value,
           'MB' AS metric_unit,
           'LOGGING' AS status,
           'kind=' || CASE ts.contents WHEN 'UNDO' THEN 'undo' ELSE 'data' END
               || CASE WHEN c.name IS NOT NULL THEN ' | container=' || c.name END
               || ' | group=' || df.tablespace_name
               || ' | file=' || TO_CHAR(df.file_id)
               || ' | size_mb=' || TO_CHAR(ROUND(df.bytes / 1048576, 2))
               || ' | used_mb=' || TO_CHAR(ROUND((df.bytes - NVL(fs.free_bytes, 0)) / 1048576, 2))
               || ' | growth=' || CASE df.autoextensible
                      WHEN 'YES' THEN TO_CHAR(ROUND(df.increment_by * ts.block_size / 1048576, 2)) || ' MB' ELSE 'none' END
               || ' | max_mb=' || CASE df.autoextensible
                      WHEN 'YES' THEN TO_CHAR(ROUND(GREATEST(df.maxbytes, df.bytes) / 1048576, 2)) ELSE 'none' END
               || ' | state=' || LOWER(NVL(df.online_status, df.status))
               || ' | read_only=' || CASE ts.status WHEN 'READ ONLY' THEN 'yes' ELSE 'no' END
               || ' | path=' || df.file_name AS message
    FROM cdb_data_files df
    JOIN cdb_tablespaces ts
        ON ts.con_id = df.con_id AND ts.tablespace_name = df.tablespace_name
    LEFT JOIN (
        SELECT con_id, file_id, SUM(bytes) AS free_bytes
        FROM cdb_free_space
        GROUP BY con_id, file_id
    ) fs
        ON fs.con_id = df.con_id AND fs.file_id = df.file_id
    LEFT JOIN v$containers c
        ON c.con_id = df.con_id
    UNION ALL
    -- What a temp file's header says is taken: the extents a sort was given, kept for the next one.
    SELECT 2,
           SUBSTR(tf.file_name, 1, 256),
           TO_CHAR(ROUND(tf.bytes / 1048576, 2)),
           'MB',
           'LOGGING',
           'kind=temp'
               || CASE WHEN c.name IS NOT NULL THEN ' | container=' || c.name END
               || ' | group=' || tf.tablespace_name
               || ' | file=' || TO_CHAR(tf.file_id)
               || ' | size_mb=' || TO_CHAR(ROUND(tf.bytes / 1048576, 2))
               || CASE WHEN h.used_bytes IS NOT NULL THEN ' | used_mb=' || TO_CHAR(ROUND(h.used_bytes / 1048576, 2)) END
               || ' | growth=' || CASE tf.autoextensible
                      WHEN 'YES' THEN TO_CHAR(ROUND(tf.increment_by * ts.block_size / 1048576, 2)) || ' MB' ELSE 'none' END
               || ' | max_mb=' || CASE tf.autoextensible
                      WHEN 'YES' THEN TO_CHAR(ROUND(GREATEST(tf.maxbytes, tf.bytes) / 1048576, 2)) ELSE 'none' END
               || ' | state=' || LOWER(tf.status)
               || ' | path=' || tf.file_name
    FROM cdb_temp_files tf
    JOIN cdb_tablespaces ts
        ON ts.con_id = tf.con_id AND ts.tablespace_name = tf.tablespace_name
    LEFT JOIN (
        SELECT con_id, tablespace_name, file_id, SUM(bytes_used) AS used_bytes
        FROM v$temp_space_header
        GROUP BY con_id, tablespace_name, file_id
    ) h
        ON h.con_id = tf.con_id AND h.tablespace_name = tf.tablespace_name AND h.file_id = tf.file_id
    LEFT JOIN v$containers c
        ON c.con_id = tf.con_id
    UNION ALL
    SELECT 3,
           SUBSTR(f.member, 1, 256),
           TO_CHAR(ROUND(g.bytes / 1048576, 2)),
           'MB',
           'LOGGING',
           'kind=' || CASE f.type WHEN 'STANDBY' THEN 'standby redo' ELSE 'redo' END
               || ' | group=' || TO_CHAR(f.group#)
               || ' | thread=' || TO_CHAR(g.thread#)
               || ' | size_mb=' || TO_CHAR(ROUND(g.bytes / 1048576, 2))
               || ' | growth=none | max_mb=none'
               || ' | state=' || LOWER(g.status) || CASE WHEN f.status IS NOT NULL THEN ' (member ' || LOWER(f.status) || ')' END
               || ' | path=' || f.member
    FROM v$logfile f
    JOIN (
        SELECT group#, thread#, bytes, status FROM v$log
        UNION ALL
        SELECT group#, thread#, bytes, status FROM v$standby_log
    ) g
        ON g.group# = f.group#
    UNION ALL
    SELECT 4,
           SUBSTR(name, 1, 256),
           TO_CHAR(ROUND(block_size * file_size_blks / 1048576, 2)),
           'MB',
           'LOGGING',
           'kind=control'
               || ' | size_mb=' || TO_CHAR(ROUND(block_size * file_size_blks / 1048576, 2))
               || ' | growth=none | max_mb=none'
               || CASE WHEN status IS NOT NULL THEN ' | state=' || LOWER(status) END
               || ' | path=' || name
    FROM v$controlfile
)
ORDER BY sort_group, message;
