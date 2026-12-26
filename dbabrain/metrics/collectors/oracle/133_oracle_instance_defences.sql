-- SECURITY_INSTANCE_DEFENCES (Oracle 12c and later): how this database is guarded and what it opens - one row a fact.
--
--   parameter:<name>           a parameter that lets somebody in, writes down who came, or opens the host's files
--   door:<owner>.<link>        a database link: as whom it logs on over there (the user's name; its password is in no view read here)
--   door:directory <name>      a folder of the host the database reads and writes
--   public:<package>           a package that reaches the host's files or the network and that everybody may run
--   audit:<policy>             each policy of unified auditing that is on; none: 'audit:none'
--   default_password:<user>    an open account that still has the password Oracle shipped it with
--
-- metric_value is the state, and what a change is told of. Always LOGGING: an inventory.
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT 'parameter:' || p.name AS metric_item, NVL(p.value, 'not set') AS metric_value, 'state' AS metric_unit, 'LOGGING' AS status,
           'kind=parameter | what=' || p.name || ' | state=' || NVL(p.value, 'not set') || ' | detail=' || p.description AS message
    FROM v$parameter p
    WHERE p.name IN ('remote_os_authent', 'os_authent_prefix', 'remote_login_passwordfile', 'O7_DICTIONARY_ACCESSIBILITY', 'utl_file_dir', 'sec_case_sensitive_logon',
                     'audit_trail', 'audit_sys_operations', 'sql92_security', 'global_names')
    UNION ALL
    SELECT 'door:' || l.owner || '.' || l.db_link, CASE WHEN l.username IS NULL THEN 'as whoever asks' ELSE 'everybody as ' || l.username END, 'state', 'LOGGING',
           'kind=door out | what=database link ' || l.owner || '.' || l.db_link || ' | state=' || CASE WHEN l.username IS NULL THEN 'as whoever asks' ELSE 'everybody as ' || l.username END
               || ' | detail=' || SUBSTR(REPLACE(REPLACE(l.host, CHR(10), ' '), '|', ' '), 1, 300)
    FROM dba_db_links l
    UNION ALL
    SELECT 'door:directory ' || d.directory_name, 'open', 'state', 'LOGGING', 'kind=door out | what=directory ' || d.directory_name || ' | state=open | detail=' || d.directory_path
    FROM dba_directories d
    WHERE d.owner <> 'SYS' OR d.directory_name NOT IN (SELECT o.object_name FROM dba_objects o WHERE o.object_type = 'DIRECTORY' AND o.oracle_maintained = 'Y')
    UNION ALL
    SELECT 'public:' || t.table_name, 'everybody may run it', 'state', 'LOGGING', 'kind=door out | what=' || t.table_name || ' | state=everybody may run it | detail=EXECUTE is granted to PUBLIC'
               || CASE WHEN t.table_name IN ('UTL_HTTP', 'UTL_TCP', 'UTL_SMTP') THEN '; the network it reaches is what the access control lists allow' END
    FROM dba_tab_privs t
    WHERE t.grantee = 'PUBLIC' AND t.privilege = 'EXECUTE' AND t.owner = 'SYS' AND t.table_name IN ('UTL_FILE', 'UTL_HTTP', 'UTL_TCP', 'UTL_SMTP', 'DBMS_SCHEDULER', 'DBMS_XSLPROCESSOR')
    UNION ALL
    SELECT 'audit:' || a.policy_name, 'on', 'state', 'LOGGING', 'kind=access | what=audit policy ' || a.policy_name || ' | state=on | detail=unified auditing'
    FROM (SELECT DISTINCT policy_name FROM audit_unified_enabled_policies) a
    UNION ALL
    SELECT 'audit:none', 'none on', 'state', 'LOGGING', 'kind=access | what=unified auditing | state=none on | detail=no policy is enabled: who failed to log on is written down only if audit_trail does'
    FROM (SELECT COUNT(*) AS policies FROM audit_unified_enabled_policies) c
    WHERE c.policies = 0
    UNION ALL
    SELECT 'default_password:' || u.username, 'open', 'state', 'LOGGING', 'kind=access | what=account ' || u.username || ' | state=open, on its shipped password | detail=anybody who read the manual can log on'
    FROM dba_users_with_defpwd w JOIN dba_users u ON u.username = w.username
    WHERE u.account_status = 'OPEN'
    UNION ALL
    SELECT 'instance', TO_CHAR(s.sessions), 'summary', 'LOGGING', 'user_sessions=' || s.sessions
    FROM (SELECT COUNT(*) AS sessions FROM v$session WHERE type = 'USER') s
)
ORDER BY metric_item
