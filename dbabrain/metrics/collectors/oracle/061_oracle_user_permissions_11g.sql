-- DATABASE_USER_PERMISSIONS (Oracle 9i - 11g): database account (user) inventory with granted-role and
-- system-privilege counts, and a high-privilege flag. Oracle privileges are database-wide, so
-- this lists each non-Oracle-maintained account with its account status, default tablespace,
-- role count, and system-privilege count. Status WARNING when the account holds the DBA role or
-- a powerful system privilege (GRANT ANY, ALTER ANY TABLE, SELECT ANY TABLE, SYSDBA/SYSOPER, ...)
-- - the Oracle equivalent of the SQL Server high-privilege flag. Requires SELECT on the DBA_*
-- views (SELECT_CATALOG_ROLE); when the monitor user lacks it the metric returns a collection
-- warning rather than partial data.
--
-- dba_users has no ORACLE_MAINTAINED column before 12c, so the accounts Oracle creates are left
-- out by name below. 12c and later read the column instead (061_oracle_user_permissions.sql).
--
-- A role may hold DBA, or such a privilege, and a user that role: the user holds it all the same, and only what was given to
-- it directly was looked at (2.10.0). Who reaches it is followed up the grants of roles, which cannot run in a circle; dba=
-- and strong= say whether it is direct or through a role. What is granted to PUBLIC every account holds: a row of its own.
-- metric_unit says what a row is (dbabrain/lib/principals.py): login, an account; grant, what PUBLIC was given.
WITH dba_holder AS (
    SELECT DISTINCT grantee FROM dba_role_privs START WITH granted_role = 'DBA' CONNECT BY PRIOR grantee = granted_role
), strong AS (
    SELECT DISTINCT grantee FROM dba_sys_privs
    WHERE privilege IN ('GRANT ANY PRIVILEGE','GRANT ANY ROLE','ALTER ANY TABLE',
                                          'CREATE ANY PROCEDURE','SELECT ANY TABLE','SYSDBA','SYSOPER',
                                          'CREATE ANY TABLE','DROP ANY TABLE')
), strong_holder AS (
    SELECT DISTINCT grantee FROM dba_role_privs
    START WITH granted_role IN (SELECT grantee FROM strong) CONNECT BY PRIOR grantee = granted_role
), account AS (
    SELECT u.username, u.account_status, u.default_tablespace,
           CASE WHEN EXISTS (SELECT 1 FROM dba_role_privs rp WHERE rp.grantee = u.username AND rp.granted_role = 'DBA') THEN 'direct'
                WHEN u.username IN (SELECT grantee FROM dba_holder) THEN 'through a role' ELSE 'no' END AS dba,
           CASE WHEN u.username IN (SELECT grantee FROM strong) THEN 'direct'
                WHEN u.username IN (SELECT grantee FROM strong_holder) THEN 'through a role' ELSE 'no' END AS strong
    FROM dba_users u
    WHERE u.username NOT IN (
        'SYS','SYSTEM','DBSNMP','OUTLN','XDB','CTXSYS','MDSYS','ORDSYS','ORDPLUGINS','APPQOSSYS',
        'GSMADMIN_INTERNAL','AUDSYS','WMSYS','OLAPSYS','ANONYMOUS','APEX_PUBLIC_USER','FLOWS_FILES',
        'SI_INFORMTN_SCHEMA','DIP','ORACLE_OCM','REMOTE_SCHEDULER_AGENT','LBACSYS','DVSYS','DVF')
)
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        CAST(a.username AS varchar2(400)) AS metric_item,
        CAST(a.account_status AS varchar2(64)) AS metric_value,
        CAST('login' AS varchar2(32)) AS metric_unit,
        CASE WHEN a.dba <> 'no' OR a.strong <> 'no' THEN 'WARNING' ELSE 'OK' END AS status,
        CAST('account=' || a.account_status
             || ' default_ts=' || a.default_tablespace
             || ' roles=' || TO_CHAR((SELECT COUNT(*) FROM dba_role_privs rp WHERE rp.grantee = a.username))
             || ' sys_privs=' || TO_CHAR((SELECT COUNT(*) FROM dba_sys_privs sp WHERE sp.grantee = a.username))
             || ' dba=' || a.dba || ' strong=' || a.strong
             || ', disabled=' || CASE WHEN a.account_status LIKE '%LOCKED%' THEN 'yes' ELSE 'no' END
             || ', server_perms=[' || CASE WHEN a.dba <> 'no' THEN 'DBA ' || a.dba END
             || CASE WHEN a.dba <> 'no' AND a.strong <> 'no' THEN ',' END
             || CASE WHEN a.strong <> 'no' THEN 'a right over any object ' || a.strong END || ']'
             || CASE WHEN a.dba <> 'no' OR a.strong <> 'no' THEN ' | HIGH_PRIVILEGE' END
             AS varchar2(1000)) AS message,
        CASE WHEN a.dba <> 'no' THEN 0 ELSE 1 END AS sort_rank
    FROM account a
    UNION ALL
    SELECT 'PUBLIC', 'every account', 'grant', 'WARNING',
           CAST('database=every one, grantee=PUBLIC, priv=held by every account: ' || MIN(g.what) || CASE WHEN COUNT(*) > 1 THEN ', ' || MAX(g.what) END
                || ' (' || TO_CHAR(COUNT(*)) || ')' AS varchar2(1000)), 0
    FROM (SELECT sp.privilege AS what FROM dba_sys_privs sp
          WHERE sp.grantee = 'PUBLIC' AND sp.privilege IN ('GRANT ANY PRIVILEGE','GRANT ANY ROLE','ALTER ANY TABLE',
                                          'CREATE ANY PROCEDURE','SELECT ANY TABLE','SYSDBA','SYSOPER',
                                          'CREATE ANY TABLE','DROP ANY TABLE')
          UNION ALL
          SELECT 'role ' || rp.granted_role FROM dba_role_privs rp
          WHERE rp.grantee = 'PUBLIC' AND (rp.granted_role = 'DBA' OR rp.granted_role IN (SELECT grantee FROM strong)
                                           OR rp.granted_role IN (SELECT grantee FROM strong_holder)
                                           OR rp.granted_role IN (SELECT grantee FROM dba_holder))) g
    HAVING COUNT(*) > 0
    ORDER BY 6, 1
)
WHERE ROWNUM <= 200
