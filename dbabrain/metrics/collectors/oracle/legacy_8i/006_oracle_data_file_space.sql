-- Oracle 8i legacy variant - STORAGE_DATA_FILE_SPACE. Datafile sizes per tablespace.
-- A capacity incident once added 9 datafiles (@1000M autoextend), so track datafile
-- size growth here.
SELECT
    tablespace_name || ':' || file_name AS metric_item,
    TO_CHAR(ROUND(bytes / 1024 / 1024, 2)) AS metric_value,
    'MB' AS metric_unit,
    'OK' AS status,
    'tablespace=' || tablespace_name || ', file=' || file_name ||
        ', size_mb=' || ROUND(bytes / 1024 / 1024, 2) AS message
FROM dba_data_files
ORDER BY tablespace_name, file_name;
