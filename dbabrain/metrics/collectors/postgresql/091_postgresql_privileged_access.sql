-- SECURITY_PRIVILEGED_ACCESS (PostgreSQL): who holds the cluster - one row a right, so that a change is a row.
--
--   attribute:<attribute>:<role>   superuser, createrole, replication, bypassrls
--   member:<predefined role>:<role> the predefined roles that reach the host's files and programs, or every table
--
-- metric_value is what a change is told of: login / no login. Always LOGGING: an inventory, and the comparison of two reads is
-- SECURITY_PRIVILEGED_ACCESS_CHANGE. A predefined role this version does not have has no member and no row. Roles are the
-- cluster's, so any database answers, and pg_roles needs no right; it holds no password.
--
-- A role in a role is followed to everyone it reaches (2.10.0): who may read the server's files through a role of one's own
-- was no row, only that role was. Such a row says through=, the role it came by. A superuser is a member of everything by
-- its attribute, and stands under that alone.
WITH granted AS (
    SELECT 'attribute:' || a.attribute || ':' || r.rolname AS item, 'attribute' AS kind, a.attribute AS held, r.oid AS holder, NULL::text AS through
    FROM pg_catalog.pg_roles AS r
    CROSS JOIN LATERAL (VALUES ('superuser', r.rolsuper), ('createrole', r.rolcreaterole),
                               ('replication', r.rolreplication), ('bypassrls', r.rolbypassrls)) AS a(attribute, has)
    WHERE a.has
    UNION ALL
    SELECT 'member:' || g.rolname || ':' || r.rolname, 'member of', g.rolname::text, r.oid, NULL::text
    FROM pg_catalog.pg_auth_members AS m
    JOIN pg_catalog.pg_roles AS g ON g.oid = m.roleid
    JOIN pg_catalog.pg_roles AS r ON r.oid = m.member
    WHERE g.rolname IN ('pg_execute_server_program', 'pg_read_server_files', 'pg_write_server_files',
                        'pg_read_all_data', 'pg_write_all_data', 'pg_signal_backend', 'pg_maintain')
       OR g.rolsuper
    UNION ALL
    SELECT 'member:' || g.rolname || ':' || r.rolname, 'member of', g.rolname::text, r.oid, min(v.rolname::text)
    FROM pg_catalog.pg_roles AS g
    JOIN pg_catalog.pg_roles AS r ON r.oid <> g.oid AND NOT r.rolsuper AND pg_has_role(r.oid, g.oid, 'MEMBER')
    JOIN pg_catalog.pg_auth_members AS m ON m.member = r.oid AND m.roleid <> g.oid
    JOIN pg_catalog.pg_roles AS v ON v.oid = m.roleid AND pg_has_role(v.oid, g.oid, 'MEMBER')
    WHERE (g.rolname IN ('pg_execute_server_program', 'pg_read_server_files', 'pg_write_server_files',
                         'pg_read_all_data', 'pg_write_all_data', 'pg_signal_backend', 'pg_maintain')
           OR g.rolsuper)
      AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members AS d WHERE d.member = r.oid AND d.roleid = g.oid)
    GROUP BY g.rolname, r.rolname, r.oid
)
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT 1 AS sort_group,
           left(g.item, 400)::varchar(400) AS metric_item,
           (CASE WHEN r.rolcanlogin THEN 'login' ELSE 'no login' END)::varchar(64) AS metric_value,
           'privilege'::varchar(32) AS metric_unit,
           'LOGGING'::varchar(16) AS status,
           left('kind=' || g.kind || ' | right=' || g.held || COALESCE(' | through=' || g.through, '') || ' | holder=' || r.rolname || ' | type=role | note='
                || CASE WHEN r.oid = 10 THEN 'the role the cluster was made with'
                        WHEN r.rolname = session_user THEN 'the login of this check' ELSE '' END, 1000)::varchar(1000) AS message
    FROM granted AS g
    JOIN pg_catalog.pg_roles AS r ON r.oid = g.holder
    UNION ALL
    SELECT 2, 'holders', count(DISTINCT holder)::text, 'summary', 'LOGGING',
           'grants=' || count(*) || ' | superuser=' || count(*) FILTER (WHERE item LIKE 'attribute:superuser:%')
    FROM granted
) AS listed
ORDER BY sort_group, metric_item;
