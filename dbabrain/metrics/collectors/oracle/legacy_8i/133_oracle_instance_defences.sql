-- SECURITY_INSTANCE_DEFENCES (Oracle 8i to 11g): how this database is guarded and what it opens - one row a fact.
--
--   parameter:<name>           a parameter that lets somebody in, writes down who came, or opens the host's files
--   door:<owner>.<link>        a database link: as whom it logs on over there (the user's name; its password is in no view read here)
--   door:directory <name>      a folder of the host the database reads and writes
--   public:<package>           a package that reaches the host's files or the network and that everybody may run
--
-- metric_value is the state, and what a change is told of. Always LOGGING: an inventory.
-- 8i knows no ANSI join and no CASE in every place: DECODE.
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT 'parameter:' || p.name AS metric_item, NVL(p.value, 'not set') AS metric_value, 'state' AS metric_unit, 'LOGGING' AS status,
           'kind=parameter | what=' || p.name || ' | state=' || NVL(p.value, 'not set') || ' | detail=' || p.description AS message
    FROM v$parameter p
    WHERE p.name IN ('remote_os_authent', 'os_authent_prefix', 'remote_login_passwordfile', 'O7_DICTIONARY_ACCESSIBILITY', 'utl_file_dir', 'sec_case_sensitive_logon',
                     'audit_trail', 'audit_sys_operations', 'sql92_security', 'global_names')
    UNION ALL
    SELECT 'door:' || l.owner || '.' || l.db_link, DECODE(l.username, NULL, 'as whoever asks', 'everybody as ' || l.username), 'state', 'LOGGING',
           'kind=door out | what=database link ' || l.owner || '.' || l.db_link || ' | state=' || DECODE(l.username, NULL, 'as whoever asks', 'everybody as ' || l.username)
               || ' | detail=' || SUBSTR(REPLACE(REPLACE(l.host, CHR(10), ' '), '|', ' '), 1, 300)
    FROM dba_db_links l
    UNION ALL
    SELECT 'door:directory ' || d.directory_name, 'open', 'state', 'LOGGING', 'kind=door out | what=directory ' || d.directory_name || ' | state=open | detail=' || d.directory_path
    FROM dba_directories d
    UNION ALL
    SELECT 'public:' || t.table_name, 'everybody may run it', 'state', 'LOGGING', 'kind=door out | what=' || t.table_name || ' | state=everybody may run it | detail=EXECUTE is granted to PUBLIC'
    FROM dba_tab_privs t
    WHERE t.grantee = 'PUBLIC' AND t.privilege = 'EXECUTE' AND t.owner = 'SYS' AND t.table_name IN ('UTL_FILE', 'UTL_HTTP', 'UTL_TCP', 'UTL_SMTP', 'DBMS_JOB')
    UNION ALL
    SELECT 'instance', TO_CHAR(COUNT(*)), 'summary', 'LOGGING', 'user_sessions=' || TO_CHAR(COUNT(*))
    FROM v$session
    WHERE type = 'USER'
)
ORDER BY metric_item
