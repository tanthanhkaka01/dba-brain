-- SECURITY_LOGIN_HEALTH (Oracle): the accounts about to stop logging in, or stopped already. WARNING-
-- only, as the SQL Server variant: review signals, read before they are outages. The classic one:
-- the DEFAULT profile has expired passwords after 180 days since 11g, and an application account
-- created with it fails one morning with ORA-28001 (or, after the grace days, cannot connect at all),
-- with nothing to warn of it in the alert log. Per account, from dba_users:
--   password_expiring\<user>        OPEN, and its password expires within 14 days (the params
--                                   below): the days left as the value. No expiry_date (a profile
--                                   with PASSWORD_LIFE_TIME UNLIMITED) never expires: read as a
--                                   century away - SIGN(NULL) would fall to DECODE's default and
--                                   name every such account, as the first run on 8i did.
--   password_grace\<user>           EXPIRED(GRACE): it still logs in, each time warned with
--                                   ORA-28002 - which an application does not read - until the
--                                   grace ends on expiry_date.
--   password_expired\<user>         EXPIRED and not locked: whoever logs in as it is failing now.
--   locked_by_failed_logins\<user>  LOCKED(TIMED): locked by FAILED_LOGIN_ATTEMPTS - a stale
--                                   password in an application, or someone guessing.
-- An account LOCKED on purpose (plain LOCKED, EXPIRED & LOCKED - Oracle's own and the sample schemas
-- ship so) is closed, not failing, and is left out: no name list, every version alike. One summary
-- row "login_health :: summary" always. dba_users has account_status, lock_date and expiry_date
-- from 8i: one file, DECODE, no CASE or WITH. Failed logins over time need the audit trail and are
-- not read here. Each account is classified once, in one view: the summary and the account rows
-- are its two groupings (k.r 0 and 1), so the 14 days are stated once - sql_settings expiring_days.
SELECT metric_item, metric_value, metric_unit, status, message
FROM (
    SELECT k.r AS sort_rank,
           DECODE(k.r, 0, 'login_health :: summary', MAX(a.kind) || '\' || MAX(a.username)) AS metric_item,
           DECODE(k.r, 0, TO_CHAR(COUNT(a.kind)),
                  DECODE(MAX(a.kind), 'password_expiring', TO_CHAR(TRUNC(MAX(a.expiry_date) - SYSDATE)),
                                      'password_grace', TO_CHAR(GREATEST(TRUNC(MAX(a.expiry_date) - SYSDATE), 0)),
                                      '0')) AS metric_value,
           DECODE(k.r, 0, 'accounts',
                  DECODE(MAX(a.kind), 'password_expiring', 'days', 'password_grace', 'days', 'accounts')) AS metric_unit,
           DECODE(k.r, 0, DECODE(COUNT(a.kind), 0, 'OK', 'WARNING'), 'WARNING') AS status,
           DECODE(k.r, 0,
                  'expiring=' || SUM(DECODE(a.kind, 'password_expiring', 1, 0)) ||
                  ' grace=' || SUM(DECODE(a.kind, 'password_grace', 1, 0)) ||
                  ' expired=' || SUM(DECODE(a.kind, 'password_expired', 1, 0)) ||
                  ' locked_by_failed_logins=' || SUM(DECODE(a.kind, 'locked_by_failed_logins', 1, 0)) ||
                  ' accounts_read=' || COUNT(*) || ' (expiring within ' || MAX(a.expiring_days) || ' days)',
                  'account=' || MAX(a.account_status) || ' profile=' || MAX(a.profile) ||
                  ' expiry_date=' || NVL(TO_CHAR(MAX(a.expiry_date), 'YYYY-MM-DD HH24:MI'), 'none') ||
                  ' lock_date=' || NVL(TO_CHAR(MAX(a.lock_date), 'YYYY-MM-DD HH24:MI'), 'none')) AS message
    FROM (
        SELECT u.username, u.account_status, u.profile, u.expiry_date, u.lock_date,
               p.expiring_days,
               DECODE(INSTR(u.account_status, 'LOCKED(TIMED)'), 0,
                   DECODE(u.account_status,
                       'EXPIRED(GRACE)', 'password_grace',
                       'EXPIRED', 'password_expired',
                       'OPEN', DECODE(SIGN(NVL(u.expiry_date, SYSDATE + 36500) - (SYSDATE + p.expiring_days)), 1, NULL, 'password_expiring'),
                       NULL),
                   'locked_by_failed_logins') AS kind
        FROM dba_users u, (
            SELECT
                14 AS expiring_days
            FROM dual
        ) p
    ) a, (SELECT 0 AS r FROM dual UNION ALL SELECT 1 FROM dual) k
    WHERE k.r = 0 OR a.kind IS NOT NULL
    GROUP BY k.r, DECODE(k.r, 0, NULL, a.username)
)
ORDER BY sort_rank, metric_item
