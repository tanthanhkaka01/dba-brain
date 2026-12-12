-- DATABASE_SAFETY_SETTINGS (Oracle): the parameters that trade a committed transaction, or the
-- detection of a damaged block, for speed - the Oracle half of the PostgreSQL and SQL Server checks.
--
--   db_block_checksum FALSE / OFF   WARNING - DBWR writes no checksum to datafile blocks (SYSTEM
--                                    keeps one), so a block damaged on disk is read as good until
--                                    it breaks a query; RMAN VALIDATE cannot see it either. TYPICAL
--                                    (the default from 10g), TRUE and FULL are right.
--   commit_wait NOWAIT (11g+)       WARNING - a commit returns before its redo is on disk: the last
--   commit_write ...NOWAIT (10gR2)   commits before a crash are lost after the client was told
--                                    they were saved (PostgreSQL's synchronous_commit off).
--   db_block_checking               reported, not graded: FALSE is the default; it costs CPU.
--
-- One row per parameter from v$parameter (the instance's value; a session may still ALTER SESSION
-- its own commit). A parameter this version does not have is simply absent. One file from 8i to
-- 26ai: DECODE, no CASE or WITH; 8i's db_block_checksum is TRUE / FALSE.
SELECT
    p.name AS metric_item,
    NVL(p.value, '(unset)') AS metric_value,
    'setting' AS metric_unit,
    DECODE(p.name,
        'db_block_checksum', DECODE(UPPER(p.value), 'FALSE', 'WARNING', 'OFF', 'WARNING', 'OK'),
        'commit_wait', DECODE(UPPER(p.value), 'NOWAIT', 'WARNING', 'OK'),
        'commit_write', DECODE(INSTR(UPPER(NVL(p.value, ' ')), 'NOWAIT'), 0, 'OK', 'WARNING'),
        'OK') AS status,
    p.name || '=' || NVL(p.value, '(unset)') || ', is_default=' || p.isdefault AS message
FROM v$parameter p
WHERE p.name IN ('db_block_checksum', 'commit_wait', 'commit_write', 'db_block_checking')
ORDER BY p.name
