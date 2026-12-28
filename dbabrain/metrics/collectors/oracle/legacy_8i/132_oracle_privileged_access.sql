-- SECURITY_PRIVILEGED_ACCESS (Oracle 8i to 11g): who holds the database - one row a grant, so that a change is a row.
--
--   role:<role>:<grantee>              who was given DBA, or a role that imports a whole database
--   sys_privilege:<privilege>:<grantee> the system privileges that lead to all the others
--   password_file:<privilege>:<user>   who may connect as SYSDBA and its like: they stand in the password file, and
--                                      in no view of privileges
--
-- metric_value is what a change is told of: open / locked, or 'role' for a grantee that is one. Always LOGGING: an
-- inventory, and the comparison of two reads is SECURITY_PRIVILEGED_ACCESS_CHANGE.
-- These versions do not say which accounts are Oracle's own, so nothing is hidden but what SYS, and the roles the database is
-- made with, hold by themselves. A role given to a role is followed two steps up, each such row with through= (2.10.0): 8i
-- refuses CONNECT BY over a view that joins (ORA-01437), so the steps are written out. 8i knows no ANSI join, no WITH and no CASE in every place: (+) and DECODE.
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT 'role:' || p.granted_role || ':' || p.grantee AS metric_item,
           DECODE(u.username, NULL, 'role', DECODE(INSTR(u.account_status, 'LOCKED'), 0, 'open', 'locked')) AS metric_value,
           'privilege' AS metric_unit, 'LOGGING' AS status,
           'kind=role | right=' || p.granted_role || DECODE(p.admin_option, 'YES', ' WITH ADMIN OPTION', '')
               || ' | holder=' || p.grantee || ' | type=' || DECODE(u.username, NULL, 'role', 'user')
               || ' | created=' || TO_CHAR(u.created, 'YYYY-MM-DD') || ' | note=' AS message
    FROM dba_role_privs p, dba_users u
    WHERE u.username (+) = p.grantee
      AND p.granted_role IN ('DBA', 'IMP_FULL_DATABASE', 'JAVA_ADMIN')
      AND p.grantee <> 'SYS'
    UNION ALL
    SELECT 'role:' || c.held || ':' || c.grantee,
           DECODE(u.username, NULL, 'role', DECODE(INSTR(u.account_status, 'LOCKED'), 0, 'open', 'locked')),
           'privilege', 'LOGGING',
           'kind=role | right=' || c.held || ' | through=' || c.through || ' | holder=' || c.grantee
               || ' | type=' || DECODE(u.username, NULL, 'role', 'user') || ' | created=' || TO_CHAR(u.created, 'YYYY-MM-DD') || ' | note='
    FROM (SELECT held, grantee, MIN(through) AS through
          FROM (SELECT a.granted_role AS held, b.grantee AS grantee, a.grantee AS through
                FROM dba_role_privs a, dba_role_privs b
                WHERE b.granted_role = a.grantee AND a.granted_role IN ('DBA', 'IMP_FULL_DATABASE', 'JAVA_ADMIN')
                  AND a.grantee NOT IN ('DBA', 'IMP_FULL_DATABASE', 'JAVA_ADMIN')
                UNION ALL
                SELECT a.granted_role, d.grantee, b.grantee
                FROM dba_role_privs a, dba_role_privs b, dba_role_privs d
                WHERE b.granted_role = a.grantee AND d.granted_role = b.grantee
                  AND a.granted_role IN ('DBA', 'IMP_FULL_DATABASE', 'JAVA_ADMIN')
                  AND a.grantee NOT IN ('DBA', 'IMP_FULL_DATABASE', 'JAVA_ADMIN')
                  AND b.grantee NOT IN ('DBA', 'IMP_FULL_DATABASE', 'JAVA_ADMIN'))
          GROUP BY held, grantee) c, dba_users u
    WHERE u.username (+) = c.grantee AND c.grantee <> 'SYS'
      AND NOT EXISTS (SELECT 1 FROM dba_role_privs e WHERE e.grantee = c.grantee AND e.granted_role = c.held)
    UNION ALL
    SELECT 'sys_privilege:' || p.privilege || ':' || p.grantee,
           DECODE(u.username, NULL, 'role', DECODE(INSTR(u.account_status, 'LOCKED'), 0, 'open', 'locked')),
           'privilege', 'LOGGING',
           'kind=privilege | right=' || p.privilege || DECODE(p.admin_option, 'YES', ' WITH ADMIN OPTION', '')
               || ' | holder=' || p.grantee || ' | type=' || DECODE(u.username, NULL, 'role', 'user')
               || ' | created=' || TO_CHAR(u.created, 'YYYY-MM-DD') || ' | note='
    FROM dba_sys_privs p, dba_users u
    WHERE u.username (+) = p.grantee
      AND p.privilege IN ('ALTER SYSTEM', 'ALTER USER', 'BECOME USER', 'GRANT ANY PRIVILEGE', 'GRANT ANY ROLE',
                          'GRANT ANY OBJECT PRIVILEGE', 'CREATE ANY PROCEDURE', 'EXECUTE ANY PROCEDURE', 'CREATE ANY TRIGGER',
                          'CREATE ANY LIBRARY', 'CREATE ANY DIRECTORY', 'CREATE EXTERNAL JOB')
      AND p.grantee NOT IN ('SYS', 'DBA', 'IMP_FULL_DATABASE', 'EXP_FULL_DATABASE')
    UNION ALL
    SELECT 'password_file:' || DECODE(n.which, 1, 'SYSDBA', 'SYSOPER') || ':' || f.username,
           DECODE(u.username, NULL, 'not an account here', DECODE(INSTR(u.account_status, 'LOCKED'), 0, 'open', 'locked')),
           'privilege', 'LOGGING',
           'kind=password file | right=' || DECODE(n.which, 1, 'SYSDBA', 'SYSOPER')
               || ' | holder=' || f.username || ' | type=user | created=' || TO_CHAR(u.created, 'YYYY-MM-DD') || ' | note='
    FROM v$pwfile_users f, dba_users u, (SELECT 1 AS which FROM dual UNION ALL SELECT 2 FROM dual) n
    WHERE u.username (+) = f.username
      AND DECODE(n.which, 1, f.sysdba, f.sysoper) = 'TRUE'
    UNION ALL
    SELECT 'holders', TO_CHAR(COUNT(DISTINCT grantee)), 'summary', 'LOGGING', 'grants=' || TO_CHAR(COUNT(*)) || ' | dba=' || TO_CHAR(COUNT(*))
    FROM dba_role_privs
    WHERE granted_role = 'DBA' AND grantee <> 'SYS'
)
ORDER BY metric_item
