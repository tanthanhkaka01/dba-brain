-- DATABASE_USER_PERMISSIONS (MySQL/MariaDB): account and privilege inventory.
-- One row per account with its aggregated GLOBAL privileges (from
-- information_schema.USER_PRIVILEGES), plus one row per (schema, account) database-level grant
-- (from information_schema.SCHEMA_PRIVILEGES). Status WARNING when a global grant is powerful
-- (SUPER, GRANT OPTION, FILE, SHUTDOWN, RELOAD, PROCESS, CREATE USER) - the MySQL equivalent of
-- the SQL Server high-privilege flag. Requires the monitor user to see the grant catalog
-- (default for its own grants; SELECT on mysql.* or the grant tables for the full picture).
--
-- GRANT OPTION is no privilege of its own there: it is the column IS_GRANTABLE of the others, and looked for as a name it
-- was never found (2.10.0). And a right to write in the schema mysql is a right to give oneself any other, so its rows
-- are listed, WARNING when it can write; they were left out with the server's own schemas.
-- metric_unit says what a row is (dbabrain/lib/principals.py): login, an account; grant, a right on one schema. Whether an account is
-- locked is in mysql.user alone, which this login need not read, so it is not said.
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        CAST(up.GRANTEE AS CHAR(400)) AS metric_item,
        CAST('GLOBAL' AS CHAR(64)) AS metric_value,
        CAST('login' AS CHAR(32)) AS metric_unit,
        CAST(CASE WHEN SUM(up.PRIVILEGE_TYPE IN
                 ('SUPER','FILE','SHUTDOWN','RELOAD','PROCESS','CREATE USER')
                  OR up.IS_GRANTABLE = 'YES') > 0
             THEN 'WARNING' ELSE 'OK' END AS CHAR(16)) AS status,
        -- First, so that a long list cut at the end does not take it away.
        CAST(CONCAT(CASE WHEN SUM(up.PRIVILEGE_TYPE IN ('SUPER','FILE','SHUTDOWN','RELOAD','PROCESS','CREATE USER')
                  OR up.IS_GRANTABLE = 'YES') > 0 THEN 'HIGH_PRIVILEGE | ' ELSE '' END,
             'server_perms=[',
             GROUP_CONCAT(up.PRIVILEGE_TYPE ORDER BY up.PRIVILEGE_TYPE SEPARATOR ','), ']',
             CASE WHEN SUM(up.IS_GRANTABLE = 'YES') > 0 THEN ', may give them on (GRANT OPTION)' ELSE '' END) AS CHAR(1000)) AS message,
        CASE WHEN SUM(up.PRIVILEGE_TYPE IN
                 ('SUPER','FILE','SHUTDOWN','RELOAD','PROCESS','CREATE USER')
                  OR up.IS_GRANTABLE = 'YES') > 0
             THEN 0 ELSE 1 END AS sort_rank
    FROM information_schema.USER_PRIVILEGES up
    GROUP BY up.GRANTEE

    UNION ALL

    SELECT
        CAST(CONCAT(sp.TABLE_SCHEMA, ' / ', sp.GRANTEE) AS CHAR(400)) AS metric_item,
        CAST('DB_GRANT' AS CHAR(64)) AS metric_value,
        CAST('grant' AS CHAR(32)) AS metric_unit,
        CAST(CASE WHEN sp.TABLE_SCHEMA = 'mysql'
                   AND SUM(sp.PRIVILEGE_TYPE IN ('INSERT','UPDATE','DELETE','CREATE','DROP','ALTER')) > 0
             THEN 'WARNING' ELSE 'OK' END AS CHAR(16)) AS status,
        CAST(CONCAT('database=', sp.TABLE_SCHEMA, ', grantee=', sp.GRANTEE, ', priv=',
             GROUP_CONCAT(sp.PRIVILEGE_TYPE ORDER BY sp.PRIVILEGE_TYPE SEPARATOR ','),
             CASE WHEN sp.TABLE_SCHEMA = 'mysql' THEN ', the schema that holds every account and its rights' ELSE '' END) AS CHAR(1000)) AS message,
        CASE WHEN sp.TABLE_SCHEMA = 'mysql' THEN 1 ELSE 2 END AS sort_rank
    FROM information_schema.SCHEMA_PRIVILEGES sp
    WHERE sp.TABLE_SCHEMA NOT IN ('sys', 'performance_schema', 'information_schema')
    GROUP BY sp.TABLE_SCHEMA, sp.GRANTEE
) AS q
ORDER BY q.sort_rank, q.metric_item
LIMIT 200
