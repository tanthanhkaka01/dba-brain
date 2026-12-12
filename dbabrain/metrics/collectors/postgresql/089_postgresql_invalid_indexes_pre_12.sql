-- POSTGRES_INVALID_INDEXES (PostgreSQL 10 - 11, per database): an index left invalid or not ready.
--
-- 058 without the build-in-progress check: pg_stat_progress_create_index is 12+. WARNING, as 058
-- (audit 2026-12-11, D8); a CREATE INDEX CONCURRENTLY running at the moment of the read is listed.
SELECT schemaname || '.' || indexrelname AS metric_item, '0' AS metric_value, 'boolean' AS metric_unit,
       'WARNING' AS status, 'index is invalid or not ready; table=' || schemaname || '.' || relname ||
       ', valid=' || i.indisvalid || ', ready=' || i.indisready ||
       ', note=a build in progress cannot be told apart before 12' AS message
FROM pg_stat_user_indexes s JOIN pg_index i ON i.indexrelid = s.indexrelid
WHERE NOT i.indisvalid OR NOT i.indisready ORDER BY schemaname, indexrelname LIMIT 50;
