-- Oracle 8i (8.1.7) legacy variant - INSTANCE_CLOCK (2.1.0, 1.505, the operator 2026-12-09: the time
-- is read both ways, by SQL and by the OS).
-- 8i has SYSDATE only, the host's local time with no zone in it - so the row says server_local, and the
-- metrics app reads it in the zone the host's own OS_CLOCK reported last. The bridge connects and runs
-- in one call, so the reading is timed around both and graded beyond that uncertainty.
-- No comment here holds a semicolon or a quote, so no client between this file and the server
-- has to read one correctly to find where the statement ends.
SELECT
    TO_CHAR(SYSDATE, 'YYYY-MM-DD HH24:MI:SS') AS server_local
FROM dual
