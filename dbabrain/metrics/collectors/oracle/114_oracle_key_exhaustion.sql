-- DATABASE_KEY_EXHAUSTION (Oracle): how much of its range each sequence has used. A NOCYCLE
-- sequence that reaches MAXVALUE fails every NEXTVAL (ORA-08004), and so every INSERT that takes a
-- key from it; an identity column (12c) is a sequence too (ISEQ$$_...), so it is read here.
-- A sequence created with a small MAXVALUE (an old 9999999 for a document number) is the usual
-- case: the default MAXVALUE, 10^28 - 1, is not reached.
--
-- used_percent: (LAST_NUMBER - MIN_VALUE) of (MAX_VALUE - MIN_VALUE) for an ascending sequence,
-- towards MIN_VALUE for a descending one. LAST_NUMBER is the next value written to disk - with a
-- CACHE it runs up to CACHE_SIZE ahead of the last NEXTVAL, which only reads a key a little fuller
-- than it is. CYCLE sequences (they wrap) and Oracle-maintained schemas are left out. WARNING at
-- 80 %, CRITICAL at 95 %, detail from 50 % (params). One summary row "<db> :: keys" (graded) and
-- one LOGGING row per sequence from the detail share up, as DATABASE_CONSTRAINT_HEALTH splits them. Needs SELECT on DBA_SEQUENCES
-- (SELECT_CATALOG_ROLE).
WITH params AS (
    SELECT 80 AS warning_percent, 95 AS critical_percent, 50 AS detail_percent FROM dual
),
graded AS (
    SELECT s.sequence_owner || '.' || s.sequence_name AS key_name,
           s.last_number,
           CASE WHEN s.increment_by > 0 THEN s.max_value ELSE s.min_value END AS limit_value,
           ROUND(CASE WHEN s.increment_by > 0 THEN
                          (s.last_number - s.min_value) * 100 / NULLIF(s.max_value - s.min_value, 0)
                      ELSE (s.max_value - s.last_number) * 100 / NULLIF(s.max_value - s.min_value, 0) END, 2) AS used_percent
    FROM dba_sequences s
    WHERE s.cycle_flag = 'N'
      AND s.sequence_owner NOT IN ('SYS','SYSTEM','DBSNMP','OUTLN','XDB','CTXSYS','MDSYS','ORDSYS',
                                   'WMSYS','AUDSYS','OLAPSYS','APPQOSSYS','GSMADMIN_INTERNAL','LBACSYS',
                                   'DVSYS','OJVMSYS','ORDDATA','ORDPLUGINS','SI_INFORMTN_SCHEMA',
                                   'MDDATA','EXFSYS','DBSFWUSER','REMOTE_SCHEDULER_AGENT','GGSYS')
),
ranked AS (
    SELECT g.*, ROW_NUMBER() OVER (ORDER BY g.used_percent DESC NULLS LAST) AS rn FROM graded g
),
summary AS (
    SELECT COUNT(*) AS keys,
           SUM(CASE WHEN r.used_percent >= p.warning_percent THEN 1 ELSE 0 END) AS tight,
           MAX(CASE WHEN r.rn = 1 THEN r.used_percent END) AS top_percent,
           MAX(CASE WHEN r.rn = 1 THEN r.key_name || ' ' || TO_CHAR(r.last_number) || ' of ' || TO_CHAR(r.limit_value) END) AS top_text
    FROM ranked r CROSS JOIN params p
)
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT
        CAST(SYS_CONTEXT('USERENV', 'DB_NAME') || ' :: keys' AS varchar2(400)) AS metric_item,
        CAST(TO_CHAR(NVL(s.top_percent, 0), 'FM9990.00') AS varchar2(64)) AS metric_value,
        CAST('percent' AS varchar2(32)) AS metric_unit,
        CAST(CASE WHEN s.top_percent >= p.critical_percent THEN 'CRITICAL'
                  WHEN s.top_percent >= p.warning_percent THEN 'WARNING' ELSE 'OK' END AS varchar2(16)) AS status,
        CAST('keys=' || s.keys || ' at_80_percent=' || NVL(s.tight, 0)
             || CASE WHEN s.top_text IS NOT NULL THEN ' highest=SEQUENCE ' || s.top_text END AS varchar2(1000)) AS message,
        CASE WHEN s.top_percent >= p.warning_percent THEN 0 ELSE 2 END AS sort_rank
    FROM summary s CROSS JOIN params p

    UNION ALL

    SELECT
        CAST(SYS_CONTEXT('USERENV', 'DB_NAME') || '\' || r.key_name AS varchar2(400)) AS metric_item,
        CAST(TO_CHAR(r.used_percent, 'FM9990.00') AS varchar2(64)) AS metric_value,
        CAST('percent' AS varchar2(32)) AS metric_unit,
        CAST('LOGGING' AS varchar2(16)) AS status,
        CAST('SEQUENCE at ' || TO_CHAR(r.last_number) || ' of ' || TO_CHAR(r.limit_value) AS varchar2(1000)) AS message,
        1 AS sort_rank
    FROM ranked r CROSS JOIN params p
    WHERE r.used_percent >= p.detail_percent
)
ORDER BY sort_rank, metric_item
