-- SECURITY_ORACLE_ACCOUNT_POLICY (Oracle 11g+): open accounts still on a default password, and the
-- lock-out and password limits of the profiles open accounts use. Gap 10 of
-- audits/20261211_audit_metrics_oracle_gap.md (2.1.0).
--
-- A default password (SCOTT/TIGER, DBSNMP/DBSNMP, an application's install password) is the first
-- thing anyone tries: CIS Oracle benchmark 4.1, "ensure all default passwords are changed".
-- dba_users_with_defpwd (11g+) names the accounts whose password is still the one Oracle shipped.
-- SECURITY_LOGIN_HEALTH reads expiry and lock-outs; nothing read either of these.
--
--   default_password:<user>   WARNING - an OPEN account with a default password; a locked or expired
--                             one cannot log in and is left out
--   profile:<name>            LOGGING when FAILED_LOGIN_ATTEMPTS is UNLIMITED or no password verify
--                             function is set (CIS section 3) - reported for the operator to decide,
--                             not graded; OK otherwise. A limit of DEFAULT is read from the DEFAULT
--                             profile.
--   profiles                  always one row: the counts, OK
--
-- Read-only, no thresholds. In a PDB the views show that container's accounts (common users too).
SELECT
    'default_password:' || u.username AS metric_item,
    u.account_status AS metric_value,
    'account_status' AS metric_unit,
    'WARNING' AS status,
    'user=' || u.username || ', account_status=' || u.account_status || ', profile=' || u.profile ||
        ', the password is still the default Oracle shipped for this account: change it or lock the account' AS message
FROM dba_users_with_defpwd w, dba_users u
WHERE u.username = w.username
  AND u.account_status = 'OPEN'
UNION ALL
SELECT
    'profile:' || x.profile AS metric_item,
    x.failed_login_attempts AS metric_value,
    'failed_login_attempts' AS metric_unit,
    DECODE(x.failed_login_attempts, 'UNLIMITED', 'LOGGING',
        DECODE(NVL(x.verify_function, 'NULL'), 'NULL', 'LOGGING', 'UNLIMITED', 'LOGGING', 'OK')) AS status,
    'profile=' || x.profile ||
        ', open_accounts=' || x.open_accounts ||
        ', failed_login_attempts=' || x.failed_login_attempts ||
        ', password_life_time=' || x.password_life_time ||
        ', password_lock_time=' || x.password_lock_time ||
        ', password_reuse_max=' || x.password_reuse_max ||
        ', password_verify_function=' || NVL(x.verify_function, 'NULL') ||
        DECODE(x.failed_login_attempts, 'UNLIMITED', ', no lock-out: a password can be guessed for ever', '') ||
        DECODE(NVL(x.verify_function, 'NULL'), 'NULL', ', no password verify function: any password is accepted', '') AS message
FROM (
    SELECT
        p.profile,
        MAX(DECODE(p.resource_name, 'FAILED_LOGIN_ATTEMPTS', DECODE(p.limit, 'DEFAULT', d.limit, p.limit))) AS failed_login_attempts,
        MAX(DECODE(p.resource_name, 'PASSWORD_LIFE_TIME', DECODE(p.limit, 'DEFAULT', d.limit, p.limit))) AS password_life_time,
        MAX(DECODE(p.resource_name, 'PASSWORD_LOCK_TIME', DECODE(p.limit, 'DEFAULT', d.limit, p.limit))) AS password_lock_time,
        MAX(DECODE(p.resource_name, 'PASSWORD_REUSE_MAX', DECODE(p.limit, 'DEFAULT', d.limit, p.limit))) AS password_reuse_max,
        MAX(DECODE(p.resource_name, 'PASSWORD_VERIFY_FUNCTION', DECODE(p.limit, 'DEFAULT', d.limit, p.limit))) AS verify_function,
        (SELECT COUNT(*) FROM dba_users u WHERE u.profile = p.profile AND u.account_status = 'OPEN') AS open_accounts
    FROM dba_profiles p, dba_profiles d
    WHERE d.profile = 'DEFAULT'
      AND d.resource_name = p.resource_name
      AND p.resource_type = 'PASSWORD'
    GROUP BY p.profile
) x
WHERE x.open_accounts > 0
UNION ALL
SELECT
    'profiles',
    TO_CHAR(COUNT(DISTINCT profile)),
    'profiles',
    'OK',
    'profiles=' || COUNT(DISTINCT profile) ||
        ', open_accounts=' || (SELECT COUNT(*) FROM dba_users WHERE account_status = 'OPEN')
FROM dba_profiles
