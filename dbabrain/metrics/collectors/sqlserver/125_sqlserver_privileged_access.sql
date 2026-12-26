-- SECURITY_PRIVILEGED_ACCESS (SQL Server): who holds the instance - one row a grant, so that a change is a row.
--
-- SECURITY_SERVER_PRINCIPALS lists the logins, one row a login, its roles inside the message: a login made sysadmin
-- changed nothing that is compared between two reads (its item and its value). Here each membership is an item:
--
--   server_role:<role>:<login>             every member of every server role but public
--   server_permission:<permission>:<login> the server permissions that lead to all the others
--   impersonate:<login>:<grantee>          who may act as another login (IMPERSONATE or CONTROL on it)
--   login:sa                               the first login, by its id, whatever it is called now
--
-- metric_value is what a change is told of: enabled / disabled. Always LOGGING: an inventory, and the comparison of two
-- reads is SECURITY_PRIVILEGED_ACCESS_CHANGE. The members of a Windows group are the domain's and are not read; the row
-- says so. A login that may not see the others (no VIEW ANY DEFINITION) gives each section one row 'unreadable', which
-- the comparison leaves out, beside the rows it does see: never a short list that reads as whole.
--
-- No password, no hash.
SET NOCOUNT ON;

DECLARE @sees_all bit = CASE WHEN HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION') = 1 THEN 1 ELSE 0 END;

WITH granted AS
(
    SELECT
        'server_role:' + r.name COLLATE DATABASE_DEFAULT + ':' + m.name COLLATE DATABASE_DEFAULT AS item,
        m.principal_id,
        'kind=role | right=' + r.name COLLATE DATABASE_DEFAULT AS said
    FROM sys.server_role_members AS rm
    JOIN sys.server_principals AS r ON r.principal_id = rm.role_principal_id
    JOIN sys.server_principals AS m ON m.principal_id = rm.member_principal_id

    UNION ALL

    SELECT
        'server_permission:' + p.permission_name COLLATE DATABASE_DEFAULT + ':' + g.name COLLATE DATABASE_DEFAULT,
        g.principal_id,
        'kind=permission | right=' + p.permission_name COLLATE DATABASE_DEFAULT
            + CASE WHEN p.state = 'W' THEN ' WITH GRANT OPTION' ELSE '' END
    FROM sys.server_permissions AS p
    JOIN sys.server_principals AS g ON g.principal_id = p.grantee_principal_id
    WHERE p.class = 100
      AND p.state IN ('G', 'W')
      -- The engine's own names: each lets its holder give itself the rest, or run code as the service.
      AND p.permission_name IN ('CONTROL SERVER', 'ALTER ANY LOGIN', 'ALTER ANY SERVER ROLE', 'ALTER ANY CREDENTIAL',
                                'IMPERSONATE ANY LOGIN', 'AUTHENTICATE SERVER', 'UNSAFE ASSEMBLY',
                                'EXTERNAL ACCESS ASSEMBLY', 'ALTER ANY LINKED SERVER')

    UNION ALL

    SELECT
        'impersonate:' + t.name COLLATE DATABASE_DEFAULT + ':' + g.name COLLATE DATABASE_DEFAULT,
        g.principal_id,
        'kind=impersonate | right=' + p.permission_name COLLATE DATABASE_DEFAULT + ' ON ' + t.name COLLATE DATABASE_DEFAULT
    FROM sys.server_permissions AS p
    JOIN sys.server_principals AS g ON g.principal_id = p.grantee_principal_id
    JOIN sys.server_principals AS t ON t.principal_id = p.major_id
    WHERE p.class = 101
      AND p.state IN ('G', 'W')
      AND p.permission_name IN ('IMPERSONATE', 'CONTROL')

    UNION ALL

    SELECT 'login:sa', s.principal_id, 'kind=login | right=the first login (sa)'
    FROM sys.server_principals AS s
    WHERE s.principal_id = 1
)
SELECT metric_item, metric_value, metric_unit, status, message
FROM
(
    SELECT
        1 AS sort_group,
        CAST(g.item AS varchar(400)) AS metric_item,
        CAST(CASE WHEN h.is_disabled = 1 THEN 'disabled' ELSE 'enabled' END AS varchar(64)) AS metric_value,
        CAST('privilege' AS varchar(32)) AS metric_unit,
        CAST('LOGGING' AS varchar(16)) AS status,
        CAST(LEFT(g.said
            + ' | holder=' + h.name COLLATE DATABASE_DEFAULT
            + ' | type=' + LOWER(REPLACE(h.type_desc COLLATE DATABASE_DEFAULT, '_', ' '))
            + ' | created=' + CONVERT(varchar(10), h.create_date, 120)
            + ' | note=' + CASE
                WHEN h.name LIKE 'NT SERVICE\%' OR h.name LIKE 'NT AUTHORITY\%' OR h.name LIKE '##%' THEN 'the engine''s own'
                WHEN h.name = SUSER_SNAME() THEN 'the login of this check'
                WHEN h.type = 'G' THEN 'a Windows group: its members are not read'
                ELSE '' END, 1000) AS varchar(1000)) AS message
    FROM granted AS g
    JOIN sys.server_principals AS h ON h.principal_id = g.principal_id

    UNION ALL

    SELECT 0, v.section, 'unreadable', 'unreadable', 'LOGGING',
           'this login may not see the others (VIEW ANY DEFINITION): the rows of this kind are only those it sees'
    FROM (SELECT 'server_role' AS section UNION ALL SELECT 'server_permission' UNION ALL SELECT 'impersonate') AS v
    WHERE @sees_all = 0

    UNION ALL

    SELECT 2, 'holders', CAST(COUNT(DISTINCT principal_id) AS varchar(64)), 'summary', 'LOGGING',
           'grants=' + CAST(COUNT(*) AS varchar(12))
           + ' | sysadmin=' + CAST(SUM(CASE WHEN item LIKE 'server[_]role:sysadmin:%' THEN 1 ELSE 0 END) AS varchar(12))
           + ' | whole_list=' + CASE WHEN @sees_all = 1 THEN 'yes' ELSE 'no' END
    FROM granted
) AS listed
ORDER BY sort_group, metric_item;
