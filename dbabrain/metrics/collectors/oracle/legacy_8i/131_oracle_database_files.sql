-- DATABASE_FILE_INVENTORY (Oracle 8i and 9i): every physical file of the database - the data files, the temp files, the online
-- redo log members and the control files - with its size, what of it is used, the step it grows by and how far.
--
-- A list, and it grades nothing: whether a tablespace is filling is STORAGE_DATA_FILE_SPACE's and TABLESPACE_FREE_SPACE's. The
-- server page prints it as one table.
--
-- 8i knows no ANSI join and no CASE in every place, so (+) and DECODE. V$CONTROLFILE says no size before 10g: a control
-- file is listed without one.
--
-- One line a fact, " | " between them and the path last: a path may hold a comma.
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT 1 AS sort_group,
           SUBSTR(df.file_name, 1, 256) AS metric_item,
           TO_CHAR(ROUND(df.bytes / 1048576, 2)) AS metric_value,
           'MB' AS metric_unit,
           'LOGGING' AS status,
           'kind=data | group=' || df.tablespace_name
               || ' | file=' || TO_CHAR(df.file_id)
               || ' | size_mb=' || TO_CHAR(ROUND(df.bytes / 1048576, 2))
               || ' | used_mb=' || TO_CHAR(ROUND((df.bytes - NVL(fs.free_bytes, 0)) / 1048576, 2))
               || ' | growth=' || DECODE(df.autoextensible, 'YES',
                      TO_CHAR(ROUND(df.increment_by * d.block_size / 1048576, 2)) || ' MB', 'none')
               || ' | max_mb=' || DECODE(df.autoextensible, 'YES',
                      TO_CHAR(ROUND(GREATEST(df.maxbytes, df.bytes) / 1048576, 2)), 'none')
               || ' | state=' || LOWER(d.status)
               || ' | read_only=' || DECODE(d.enabled, 'READ ONLY', 'yes', 'no')
               || ' | path=' || df.file_name AS message
    FROM dba_data_files df,
         v$datafile d,
         (SELECT file_id, SUM(bytes) AS free_bytes FROM dba_free_space GROUP BY file_id) fs
    WHERE d.file# = df.file_id
      AND fs.file_id (+) = df.file_id
    UNION ALL
    SELECT 2,
           SUBSTR(tf.file_name, 1, 256),
           TO_CHAR(ROUND(tf.bytes / 1048576, 2)),
           'MB',
           'LOGGING',
           'kind=temp | group=' || tf.tablespace_name
               || ' | file=' || TO_CHAR(tf.file_id)
               || ' | size_mb=' || TO_CHAR(ROUND(tf.bytes / 1048576, 2))
               || DECODE(h.used_bytes, NULL, '', ' | used_mb=' || TO_CHAR(ROUND(h.used_bytes / 1048576, 2)))
               || ' | growth=' || DECODE(tf.autoextensible, 'YES',
                      TO_CHAR(ROUND(tf.increment_by * t.block_size / 1048576, 2)) || ' MB', 'none')
               || ' | max_mb=' || DECODE(tf.autoextensible, 'YES',
                      TO_CHAR(ROUND(GREATEST(tf.maxbytes, tf.bytes) / 1048576, 2)), 'none')
               || ' | state=' || LOWER(t.status)
               || ' | path=' || tf.file_name
    FROM dba_temp_files tf,
         v$tempfile t,
         (SELECT file_id, SUM(bytes_used) AS used_bytes FROM v$temp_space_header GROUP BY file_id) h
    WHERE t.file# = tf.file_id
      AND h.file_id (+) = tf.file_id
    UNION ALL
    SELECT 3,
           SUBSTR(f.member, 1, 256),
           TO_CHAR(ROUND(g.bytes / 1048576, 2)),
           'MB',
           'LOGGING',
           'kind=redo | group=' || TO_CHAR(f.group#)
               || ' | thread=' || TO_CHAR(g.thread#)
               || ' | size_mb=' || TO_CHAR(ROUND(g.bytes / 1048576, 2))
               || ' | growth=none | max_mb=none'
               || ' | state=' || LOWER(g.status) || DECODE(f.status, NULL, '', ' (member ' || LOWER(f.status) || ')')
               || ' | path=' || f.member
    FROM v$logfile f,
         v$log g
    WHERE g.group# = f.group#
    UNION ALL
    SELECT 4,
           SUBSTR(name, 1, 256),
           NULL,
           'MB',
           'LOGGING',
           'kind=control | growth=none | max_mb=none'
               || DECODE(status, NULL, '', ' | state=' || LOWER(status))
               || ' | path=' || name
    FROM v$controlfile
)
ORDER BY sort_group, message;
