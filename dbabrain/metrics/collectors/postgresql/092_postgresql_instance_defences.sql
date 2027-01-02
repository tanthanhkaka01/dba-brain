-- SECURITY_INSTANCE_DEFENCES (PostgreSQL): how this cluster is guarded and what it opens - one row a fact.
--
--   setting:<name>       ssl, how a password is kept, which logons are written down, the addresses it listens on, whether pgaudit is loaded
--   rule:<type> <databases> <users> <address> <method>   each line of pg_hba.conf in force: who may knock, from where, and how one proves who one is.
--                        Named by what it says and not by its number, so that a line put between two others is one row more.
--                        encryption= says whether the line asks for it, where it lets somebody in from another host: host takes both kinds
--   door:<extension>     an extension or language that reaches the host's files, its programs or another server, in the database this check reads
--
-- metric_value is the state, and what a change is told of. Always LOGGING: an inventory. pg_hba_file_rules is a superuser's by default: a login without the
-- right gets one row 'unreadable'. PostgreSQL checks the right when a statement starts, so the view stands inside the text of query_to_xml and is read only
-- where the right was asked first. Its options column is not read: it can hold the password an LDAP server is asked with.
WITH may AS (
    SELECT pg_catalog.has_table_privilege('pg_catalog.pg_hba_file_rules', 'SELECT') AND pg_catalog.has_function_privilege('pg_catalog.pg_hba_file_rules()', 'EXECUTE') AS read_rules
), rules AS (
    SELECT (pg_catalog.xpath('/row/kind/text()', x.r))[1]::text AS kind, (pg_catalog.xpath('/row/dbs/text()', x.r))[1]::text AS dbs, (pg_catalog.xpath('/row/users/text()', x.r))[1]::text AS users,
           (pg_catalog.xpath('/row/address/text()', x.r))[1]::text AS address, (pg_catalog.xpath('/row/method/text()', x.r))[1]::text AS method, (pg_catalog.xpath('/row/line/text()', x.r))[1]::text AS line
    FROM may
    CROSS JOIN LATERAL pg_catalog.unnest(pg_catalog.xpath('/table/row', CASE WHEN may.read_rules THEN pg_catalog.query_to_xml(
        'SELECT type AS kind, array_to_string(database, '','') AS dbs, array_to_string(user_name, '','') AS users, COALESCE(address || CASE WHEN netmask IS NULL THEN '''' ELSE ''/'' || netmask END, ''this host'') AS address, '
        'auth_method AS method, line_number AS line FROM pg_catalog.pg_hba_file_rules WHERE error IS NULL', false, false, '') ELSE '<table/>'::xml END)) AS x(r)
), said AS (
    SELECT 'setting:' || s.name AS item, s.setting AS state, 'state' AS unit, 'setting' AS kind, s.name AS what, s.short_desc AS detail, '' AS encryption
    FROM pg_catalog.pg_settings AS s
    WHERE s.name IN ('ssl', 'ssl_min_protocol_version', 'password_encryption', 'log_connections', 'log_disconnections', 'listen_addresses', 'shared_preload_libraries')
    UNION ALL
    SELECT 'rule:' || pg_catalog.concat_ws(' ', r.kind, r.dbs, r.users, r.address, r.method),
           -- trust for this host alone is the container's and the installer's own default; from anywhere else it is an open door.
           r.method || CASE WHEN r.kind = 'local' OR r.address LIKE '127.%' OR r.address LIKE '::1%' THEN ', from this host alone' ELSE '' END, 'state', 'who may log on', pg_catalog.concat_ws(' ', r.kind, 'to', r.dbs, 'as', r.users, 'from', r.address),
           CASE r.method WHEN 'trust' THEN 'no password is asked' WHEN 'password' THEN 'the password crosses the network as it is typed' WHEN 'md5' THEN 'an old way to prove a password' WHEN 'reject' THEN 'refused' ELSE 'line ' || r.line END,
           CASE WHEN r.method = 'reject' OR r.kind = 'local' OR r.address LIKE '127.%' OR r.address LIKE '::1%' OR r.address IN ('samehost', 'this host') THEN ''
                WHEN r.kind IN ('hostssl', 'hostgssenc') THEN 'required' WHEN pg_catalog.current_setting('ssl') = 'off' THEN 'the server offers none' ELSE 'not asked for' END
    FROM rules AS r
    UNION ALL
    SELECT 'door:' || e.extname, 'installed', 'state', 'door out', 'extension ' || e.extname, 'in database ' || pg_catalog.current_database(), ''
    FROM pg_catalog.pg_extension AS e
    WHERE e.extname IN ('file_fdw', 'dblink', 'postgres_fdw', 'adminpack', 'plpython3u', 'plperlu', 'pltclu', 'plsh', 'oracle_fdw', 'tds_fdw', 'mysql_fdw', 'http', 'pg_net')
)
SELECT pg_catalog.left(s.item, 400)::varchar(400) AS metric_item, pg_catalog.left(COALESCE(NULLIF(s.state, ''), 'empty'), 256)::varchar(256) AS metric_value, s.unit::varchar(32) AS metric_unit, 'LOGGING'::varchar(16) AS status,
       pg_catalog.left('kind=' || s.kind || ' | what=' || pg_catalog.replace(s.what, '|', ' ') || ' | state=' || COALESCE(NULLIF(s.state, ''), 'empty') || CASE WHEN s.encryption <> '' THEN ' | encryption=' || s.encryption ELSE '' END || ' | detail=' || COALESCE(s.detail, ''), 1000)::varchar(1000) AS message
FROM (SELECT DISTINCT * FROM said) AS s
UNION ALL
SELECT 'rule', 'unreadable', 'unreadable', 'LOGGING', 'pg_hba.conf is not read: this login may not select pg_hba_file_rules (a superuser grants it: the view, and EXECUTE on pg_hba_file_rules())'
FROM may WHERE NOT may.read_rules
UNION ALL
SELECT 'instance', pg_catalog.count(*)::text, 'summary', 'LOGGING', 'connections_over_the_network=' || pg_catalog.count(*) || ' | encrypted=' || pg_catalog.count(*) FILTER (WHERE l.ssl)
FROM pg_catalog.pg_stat_activity AS a LEFT JOIN pg_catalog.pg_stat_ssl AS l ON l.pid = a.pid
WHERE a.client_addr IS NOT NULL
ORDER BY 1;
