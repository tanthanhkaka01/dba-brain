-- SQL_CONFIGURATION: instance-level sp_configure values for the inventory
-- config_warnings block. Logging only (status always OK, no alert) — the values
-- are collected so the inventory/report can derive warnings. A value that is another than at the read before is a
-- row of SQL_CONFIGURATION_CHANGE.
SELECT
    c.name COLLATE DATABASE_DEFAULT AS metric_item,
    CAST(c.value_in_use AS varchar(32)) AS metric_value,
    CAST(NULL AS varchar(32)) AS metric_unit,
    CAST('OK' AS varchar(16)) AS status,
    CAST(c.description AS varchar(256)) AS message
FROM sys.configurations AS c
WHERE c.name IN (
    'max degree of parallelism',
    'cost threshold for parallelism',
    'min server memory (MB)',
    'max server memory (MB)',
    'backup compression default',
    'optimize for ad hoc workloads',
    'remote admin connections',
    'blocked process threshold (s)',
    'clr enabled',
    'xp_cmdshell',
    'max worker threads',
    -- What opens the instance to the host, to other servers or to code. All are off as shipped but remote access, the
    -- default trace and clr strict security.
    'Ole Automation Procedures',
    'Ad Hoc Distributed Queries',
    'cross db ownership chaining',
    'scan for startup procs',
    'external scripts enabled',
    'contained database authentication',
    'Database Mail XPs',
    'remote access',
    'default trace enabled',
    'clr strict security'
)
ORDER BY c.name;
