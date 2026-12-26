-- SECURITY_PRIVILEGED_ACCESS (Oracle 12c and later): who holds the database - one row a grant, so that a change is a row.
--
--   role:<role>:<grantee>              who was given DBA, or a role that imports a whole database
--   sys_privilege:<privilege>:<grantee> the system privileges that lead to all the others
--   password_file:<privilege>:<user>   who may connect as SYSDBA and its like: they stand in the password file, and
--                                      in no view of privileges
--
-- metric_value is what a change is told of: open / locked, or 'role' for a grantee that is one. Always LOGGING: an
-- inventory, and the comparison of two reads is SECURITY_PRIVILEGED_ACCESS_CHANGE.
-- The privileges Oracle gives its own accounts and roles are counted in the 'holders' row and not listed: a hundred of
-- them, the same on every database. A role given to one of them is listed: nobody but a person does that.
-- The rows are of the container the login connects to.
WITH privileged_role AS (
    SELECT 'DBA' AS name FROM dual UNION ALL SELECT 'CDB_DBA' FROM dual UNION ALL SELECT 'PDB_DBA' FROM dual
    UNION ALL SELECT 'IMP_FULL_DATABASE' FROM dual UNION ALL SELECT 'DATAPUMP_IMP_FULL_DATABASE' FROM dual
    UNION ALL SELECT 'JAVA_ADMIN' FROM dual
), privileged_right AS (
    SELECT 'ALTER SYSTEM' AS name FROM dual UNION ALL SELECT 'ALTER USER' FROM dual
    UNION ALL SELECT 'BECOME USER' FROM dual UNION ALL SELECT 'GRANT ANY PRIVILEGE' FROM dual
    UNION ALL SELECT 'GRANT ANY ROLE' FROM dual UNION ALL SELECT 'GRANT ANY OBJECT PRIVILEGE' FROM dual
    UNION ALL SELECT 'CREATE ANY PROCEDURE' FROM dual UNION ALL SELECT 'EXECUTE ANY PROCEDURE' FROM dual
    UNION ALL SELECT 'CREATE ANY TRIGGER' FROM dual UNION ALL SELECT 'CREATE ANY LIBRARY' FROM dual
    UNION ALL SELECT 'CREATE ANY DIRECTORY' FROM dual UNION ALL SELECT 'CREATE EXTERNAL JOB' FROM dual
), holder AS (
    SELECT username AS name, CASE WHEN account_status LIKE '%LOCKED%' THEN 'locked' ELSE 'open' END AS state,
           oracle_maintained, TO_CHAR(created, 'YYYY-MM-DD') AS created
    FROM dba_users
    UNION ALL
    SELECT role, 'role', oracle_maintained, NULL FROM dba_roles
), granted AS (
    SELECT 'role:' || p.granted_role || ':' || p.grantee AS item, 'kind=role | right=' || p.granted_role
               || CASE WHEN p.admin_option = 'YES' THEN ' WITH ADMIN OPTION' END AS said, p.grantee, 1 AS listed
    FROM dba_role_privs p JOIN privileged_role r ON r.name = p.granted_role
    WHERE p.grantee NOT IN ('SYS')
    UNION ALL
    SELECT 'sys_privilege:' || p.privilege || ':' || p.grantee, 'kind=privilege | right=' || p.privilege
               || CASE WHEN p.admin_option = 'YES' THEN ' WITH ADMIN OPTION' END, p.grantee,
           CASE WHEN h.oracle_maintained = 'Y' THEN 0 ELSE 1 END
    FROM dba_sys_privs p JOIN privileged_right r ON r.name = p.privilege LEFT JOIN holder h ON h.name = p.grantee
    UNION ALL
    SELECT 'password_file:' || f.privilege || ':' || f.username, 'kind=password file | right=' || f.privilege, f.username, 1
    FROM (SELECT username, 'SYSDBA' AS privilege FROM v$pwfile_users WHERE sysdba = 'TRUE'
          UNION ALL SELECT username, 'SYSOPER' FROM v$pwfile_users WHERE sysoper = 'TRUE'
          UNION ALL SELECT username, 'SYSASM' FROM v$pwfile_users WHERE sysasm = 'TRUE'
          UNION ALL SELECT username, 'SYSBACKUP' FROM v$pwfile_users WHERE sysbackup = 'TRUE'
          UNION ALL SELECT username, 'SYSDG' FROM v$pwfile_users WHERE sysdg = 'TRUE'
          UNION ALL SELECT username, 'SYSKM' FROM v$pwfile_users WHERE syskm = 'TRUE') f
)
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT SUBSTR(g.item, 1, 400) AS metric_item, NVL(h.state, 'not an account here') AS metric_value, 'privilege' AS metric_unit,
           'LOGGING' AS status,
           g.said || ' | holder=' || g.grantee || ' | type=' || CASE WHEN h.state = 'role' THEN 'role' ELSE 'user' END
               || ' | created=' || h.created
               || ' | note=' || CASE WHEN h.oracle_maintained = 'Y' THEN 'Oracle''s own' END AS message
    FROM granted g LEFT JOIN holder h ON h.name = g.grantee
    WHERE g.listed = 1
    UNION ALL
    SELECT 'holders', TO_CHAR(COUNT(DISTINCT CASE WHEN listed = 1 THEN grantee END)), 'summary', 'LOGGING',
           'grants=' || SUM(listed) || ' | dba=' || COUNT(CASE WHEN item LIKE 'role:DBA:%' THEN 1 END)
               || ' | oracle_own_not_listed=' || SUM(1 - listed)
    FROM granted
)
ORDER BY metric_item
