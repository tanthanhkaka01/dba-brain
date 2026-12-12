-- CONTROL_REDO_MULTIPLEXING (Oracle): are the control file and each online redo group kept twice,
-- in two places? Oracle's own advice since 7 (the Administrator's Guide, MAA): lose the only control
-- file and the instance stops, to be started again from a backup of it; lose the only member of the
-- current redo group and the transactions it holds are gone - an incomplete recovery. Nothing
-- dbabrain read showed how many copies there are.
--
--   controlfiles   files in v$controlfile: fewer than 2 WARNING; 2 or more all in one location (the
--                  same directory, or the same ASM disk group) WARNING - one disk lost takes them all.
--   redo_members   online redo groups (v$log, standby logs left out) with a single member: any is
--                  WARNING, unless the member is on ASM (+GROUP), which mirrors it itself (normal or
--                  high redundancy - external redundancy is the operator's to know). Groups whose
--                  members all sit in one directory are counted in the message, WARNING too.
--
-- Location: for an ASM name the disk group (+DATA), for a file the directory (/ or \ on Windows).
-- One file from 8i to 26ai: DECODE / SIGN / GREATEST, no CASE or WITH.
SELECT
    'controlfiles' AS metric_item,
    TO_CHAR(c.files) AS metric_value,
    'files' AS metric_unit,
    DECODE(SIGN(c.files - 2), -1, 'WARNING', DECODE(SIGN(c.locations - 2), -1, 'WARNING', 'OK')) AS status,
    'controlfiles=' || c.files || ', locations=' || c.locations || ', first=' || c.first_name ||
        DECODE(SIGN(c.files - 2), -1, ', a single control file: lose it and the instance stops',
            DECODE(SIGN(c.locations - 2), -1, ', all in one location: one disk takes them all', '')) AS message
FROM (
    SELECT COUNT(*) AS files, COUNT(DISTINCT loc) AS locations, MIN(name) AS first_name
    FROM (
        SELECT name,
               DECODE(SUBSTR(name, 1, 1), '+', SUBSTR(name, 1, INSTR(name || '/', '/') - 1),
                      SUBSTR(name, 1, GREATEST(INSTR(name, '/', -1), INSTR(name, '\', -1)))) AS loc
        FROM v$controlfile
    )
) c
UNION ALL
SELECT
    'redo_members',
    TO_CHAR(r.single_unmirrored),
    'groups',
    DECODE(r.single_unmirrored + r.one_location, 0, 'OK', 'WARNING'),
    'redo_groups=' || r.groups || ', single_member=' || r.single_member ||
        ', single_member_not_on_asm=' || r.single_unmirrored ||
        ', multiplexed_in_one_directory=' || r.one_location || ', fewest_members=' || r.fewest
FROM (
    SELECT COUNT(*) AS groups,
           NVL(SUM(DECODE(members, 1, 1, 0)), 0) AS single_member,
           NVL(SUM(DECODE(members, 1, DECODE(on_asm, 1, 0, 1), 0)), 0) AS single_unmirrored,
           NVL(SUM(DECODE(members, 1, 0, DECODE(locations, 1, DECODE(on_asm, 1, 0, 1), 0))), 0) AS one_location,
           MIN(members) AS fewest
    FROM (
        SELECT f.group# AS group_no,
               COUNT(*) AS members,
               COUNT(DISTINCT DECODE(SUBSTR(f.member, 1, 1), '+', SUBSTR(f.member, 1, INSTR(f.member || '/', '/') - 1),
                      SUBSTR(f.member, 1, GREATEST(INSTR(f.member, '/', -1), INSTR(f.member, '\', -1))))) AS locations,
               MIN(DECODE(SUBSTR(f.member, 1, 1), '+', 1, 0)) AS on_asm
        FROM v$logfile f
        WHERE f.group# IN (SELECT l.group# FROM v$log l)
        GROUP BY f.group#
    )
) r
