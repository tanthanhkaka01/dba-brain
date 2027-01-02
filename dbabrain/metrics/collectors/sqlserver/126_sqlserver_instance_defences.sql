-- SECURITY_INSTANCE_DEFENCES (SQL Server): how this instance is guarded and what it opens - one row a fact.
--
--   access:authentication      Windows logins only, or SQL logins too
--   access:login auditing      which logins are written to the error log (registry AuditLevel)
--   access:audit <name>        each SQL Server Audit, running or not
--   network:forced encryption  whether a client must encrypt (registry ForceEncryption)
--   network:endpoint <name>    a mirroring or Availability Group endpoint: whether its traffic is encrypted
--   door:linked server <name>  as whom this instance logs on over there
--   door:credential <name>, proxy:<name>   the accounts outside it that it and its jobs may act as (names, never what they log on with)
--   database:<name> ...        TRUSTWORTHY or cross-database chaining, where it is on
--   service:<name>             the account a service of the engine runs as
--
-- metric_value is the state, and what a change is told of. Always LOGGING: an inventory. What this login may not see is one row 'unreadable' a
-- section, never a short list that reads as whole. How many sessions are encrypted now is in the summary: it is another number each time.
--
-- The views 2008 R2 lacks (dm_server_services before its SP1) are read from a text, so that the file still compiles there.
SET NOCOUNT ON;

DECLARE @audit int = NULL, @force int = NULL, @sees_all bit = CASE WHEN HAS_PERMS_BY_NAME(NULL, NULL, 'VIEW ANY DEFINITION') = 1 THEN 1 ELSE 0 END;
DECLARE @sessions int = NULL, @encrypted int = NULL, @sql_logins int = NULL;

IF OBJECT_ID('tempdb..#fact') IS NOT NULL DROP TABLE #fact;
CREATE TABLE #fact (item nvarchar(400) COLLATE DATABASE_DEFAULT, state nvarchar(256) COLLATE DATABASE_DEFAULT, unit varchar(32) COLLATE DATABASE_DEFAULT,
                    kind nvarchar(40) COLLATE DATABASE_DEFAULT, what nvarchar(300) COLLATE DATABASE_DEFAULT, detail nvarchar(1000) COLLATE DATABASE_DEFAULT);

BEGIN TRY
    EXEC master.dbo.xp_instance_regread N'HKEY_LOCAL_MACHINE', N'Software\Microsoft\MSSQLServer\MSSQLServer', N'AuditLevel', @audit OUTPUT, N'no_output';
END TRY BEGIN CATCH SET @audit = NULL; END CATCH;
BEGIN TRY
    EXEC master.dbo.xp_instance_regread N'HKEY_LOCAL_MACHINE', N'Software\Microsoft\MSSQLServer\MSSQLServer\SuperSocketNetLib', N'ForceEncryption', @force OUTPUT, N'no_output';
END TRY BEGIN CATCH SET @force = NULL; END CATCH;

INSERT INTO #fact VALUES
    ('access:authentication', CASE CAST(SERVERPROPERTY('IsIntegratedSecurityOnly') AS int) WHEN 1 THEN 'Windows logins only' ELSE 'Windows and SQL logins' END,
     'state', 'access', 'authentication', 'with SQL logins a password alone lets somebody in, from any machine'),
    ('access:login auditing', CASE @audit WHEN 0 THEN 'none' WHEN 1 THEN 'successful only' WHEN 2 THEN 'failed only' WHEN 3 THEN 'failed and successful' ELSE 'not read' END,
     CASE WHEN @audit IS NULL THEN 'unreadable' ELSE 'state' END, 'access', 'logins written to the error log', 'without the failed ones nobody sees a password being guessed'),
    ('network:forced encryption', CASE @force WHEN 1 THEN 'on' WHEN 0 THEN 'off' ELSE 'not read' END,
     CASE WHEN @force IS NULL THEN 'unreadable' ELSE 'state' END, 'network', 'encryption of every connection', 'off: a client that does not ask for it sends its queries and their rows in the clear');

BEGIN TRY
    INSERT INTO #fact
    SELECT 'access:audit ' + a.name, CASE WHEN s.status = 1 THEN 'running' ELSE 'not running' END, 'state', 'access', 'audit ' + a.name, 'a SQL Server Audit, to ' + LOWER(a.type_desc)
    FROM sys.server_audits AS a
    LEFT JOIN sys.dm_server_audit_status AS s ON s.audit_id = a.audit_id;
END TRY BEGIN CATCH
    INSERT INTO #fact VALUES ('access', 'unreadable', 'unreadable', 'access', 'audits', 'the audits are not read: ' + LEFT(ERROR_MESSAGE(), 300));
END CATCH;

BEGIN TRY
    INSERT INTO #fact
    SELECT 'network:endpoint ' + e.name, CASE WHEN e.is_encryption_enabled = 1 THEN 'encrypted, ' + e.encryption_algorithm_desc ELSE 'not encrypted' END, 'state', 'network',
           'endpoint ' + e.name, LOWER(e.role_desc) + ' of mirroring, ' + LOWER(e.state_desc)
    FROM sys.database_mirroring_endpoints AS e;
END TRY BEGIN CATCH
    INSERT INTO #fact VALUES ('network', 'unreadable', 'unreadable', 'network', 'endpoints', 'the endpoints are not read: ' + LEFT(ERROR_MESSAGE(), 300));
END CATCH;

BEGIN TRY
    INSERT INTO #fact
    SELECT 'door:linked server ' + s.name,
           CASE WHEN l.server_id IS NULL THEN 'no login for the others'
                WHEN l.uses_self_credential = 1 THEN 'each login as itself'
                WHEN ISNULL(l.remote_name, '') = '' THEN 'without a login'
                ELSE 'everybody as ' + l.remote_name END,
           'state', 'door out', 'linked server ' + s.name,
           ISNULL(NULLIF(s.data_source, ''), s.name) + CASE WHEN s.is_rpc_out_enabled = 1 THEN ', may run procedures there' ELSE '' END
               + ISNULL((SELECT ', ' + CAST(COUNT(*) AS nvarchar(12)) + ' login(s) mapped by name' FROM sys.linked_logins AS n WHERE n.server_id = s.server_id AND n.local_principal_id <> 0 HAVING COUNT(*) > 0), '')
    FROM sys.servers AS s
    LEFT JOIN sys.linked_logins AS l ON l.server_id = s.server_id AND l.local_principal_id = 0
    WHERE s.is_linked = 1;

    INSERT INTO #fact
    SELECT 'door:credential ' + c.name, 'as ' + ISNULL(c.credential_identity, '?'), 'state', 'door out', 'credential ' + c.name, 'an account outside SQL Server this instance can log on with'
    FROM sys.credentials AS c;
END TRY BEGIN CATCH
    INSERT INTO #fact VALUES ('door', 'unreadable', 'unreadable', 'door out', 'linked servers and credentials', LEFT(ERROR_MESSAGE(), 300));
END CATCH;

BEGIN TRY
    INSERT INTO #fact
    SELECT 'proxy:' + p.name, CASE WHEN p.enabled = 1 THEN 'enabled' ELSE 'disabled' END, 'state', 'door out', 'Agent proxy ' + p.name, 'a job step may run as this account'
    FROM msdb.dbo.sysproxies AS p;
END TRY BEGIN CATCH
    INSERT INTO #fact VALUES ('proxy', 'unreadable', 'unreadable', 'door out', 'Agent proxies', LEFT(ERROR_MESSAGE(), 300));
END CATCH;

INSERT INTO #fact
SELECT 'database:' + d.name + ' trustworthy', 'on', 'state', 'database', d.name + ': TRUSTWORTHY', 'owned by ' + ISNULL(SUSER_SNAME(d.owner_sid), 'nobody known') + ': whoever owns code in it can act as that owner on the whole instance'
FROM sys.databases AS d WHERE d.is_trustworthy_on = 1 AND d.name <> 'msdb'
UNION ALL
SELECT 'database:' + d.name + ' chaining', 'on', 'state', 'database', d.name + ': cross-database chaining', 'a right in this database reaches objects of the same owner in others that have it on'
FROM sys.databases AS d WHERE d.is_db_chaining_on = 1 AND d.database_id > 4;

BEGIN TRY
    INSERT INTO #fact
    EXEC (N'SELECT ''service:'' + s.servicename, ISNULL(NULLIF(s.service_account, ''''), ''not said''), ''state'', ''service'', s.servicename, ''starts '' + LOWER(s.startup_type_desc) + '', '' + LOWER(s.status_desc) FROM sys.dm_server_services AS s');
END TRY BEGIN CATCH
    INSERT INTO #fact VALUES ('service', 'unreadable', 'unreadable', 'service', 'the accounts of the services', 'not read: ' + LEFT(ERROR_MESSAGE(), 300));
END CATCH;

BEGIN TRY
    SELECT @sessions = COUNT(*), @encrypted = SUM(CASE WHEN c.encrypt_option = 'TRUE' THEN 1 ELSE 0 END), @sql_logins = SUM(CASE WHEN c.auth_scheme = 'SQL' THEN 1 ELSE 0 END)
    FROM sys.dm_exec_connections AS c WHERE c.net_transport <> 'Shared memory' AND c.parent_connection_id IS NULL;
END TRY BEGIN CATCH
    SELECT @sessions = NULL, @encrypted = NULL, @sql_logins = NULL;   -- 'not read' in the summary
END CATCH;

SELECT metric_item, metric_value, metric_unit, status, message
FROM
(
    SELECT 1 AS sort_group, CAST(f.item AS varchar(400)) AS metric_item, CAST(f.state AS varchar(256)) AS metric_value, f.unit AS metric_unit, CAST('LOGGING' AS varchar(16)) AS status,
           CAST(LEFT('kind=' + f.kind + ' | what=' + REPLACE(f.what, '|', ' ') + ' | state=' + REPLACE(f.state, '|', ' ') + ' | detail=' + REPLACE(ISNULL(f.detail, ''), '|', ' '), 1000) AS varchar(1000)) AS message
    FROM #fact AS f
    UNION ALL
    -- Without the right the catalog shows a login its own rows alone: said of each section it cuts.
    SELECT 0, v.section, 'unreadable', 'unreadable', 'LOGGING', 'this login may not see every ' + v.what + ' (VIEW ANY DEFINITION): the rows of this kind are only those it sees'
    FROM (SELECT 'door' AS section, 'linked server''s login and credential' AS what) AS v
    WHERE @sees_all = 0 AND NOT EXISTS (SELECT 1 FROM #fact WHERE item = 'door')
    UNION ALL
    SELECT 2, 'instance', CAST((SELECT COUNT(*) FROM #fact) AS varchar(12)), 'summary', 'LOGGING',
           'connections_over_the_network=' + ISNULL(CAST(@sessions AS varchar(12)), 'not read') + ' | encrypted=' + ISNULL(CAST(@encrypted AS varchar(12)), 'not read')
           + ' | by_a_sql_login=' + ISNULL(CAST(@sql_logins AS varchar(12)), 'not read')
) AS listed
ORDER BY sort_group, metric_item;

IF OBJECT_ID('tempdb..#fact') IS NOT NULL DROP TABLE #fact;
