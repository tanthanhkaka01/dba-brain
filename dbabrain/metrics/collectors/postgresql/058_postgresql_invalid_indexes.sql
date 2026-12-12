-- POSTGRES_INVALID_INDEXES (PostgreSQL 12+, per database): an index left invalid or not ready.
--
-- What a failed CREATE INDEX CONCURRENTLY / REINDEX CONCURRENTLY leaves behind: no query uses it and
-- every write still maintains it. WARNING, not CRITICAL (audit 2026-12-11, D8): it costs writes, it
-- does not stop service (awesome-prometheus-alerts grades it WARNING), and MAINTENANCE_INDEX_USAGE
-- grades the same index WARNING - one fact, one severity. An index being built right now is not
-- valid yet either: one with a pg_stat_progress_create_index row (12+) in this database is left
-- out, so a build in progress does not page. 10 - 11 run 089, without that view.
SELECT schemaname || '.' || indexrelname AS metric_item, '0' AS metric_value, 'boolean' AS metric_unit,
       'WARNING' AS status, 'index is invalid or not ready; table=' || schemaname || '.' || relname ||
       ', valid=' || i.indisvalid || ', ready=' || i.indisready AS message
FROM pg_stat_user_indexes s JOIN pg_index i ON i.indexrelid = s.indexrelid
WHERE (NOT i.indisvalid OR NOT i.indisready)
  AND NOT EXISTS (
      SELECT 1 FROM pg_stat_progress_create_index AS b
      WHERE b.datname = current_database()
        AND (b.index_relid = i.indexrelid OR (b.relid = i.indrelid AND b.index_relid = 0)))
ORDER BY schemaname, indexrelname LIMIT 50;
