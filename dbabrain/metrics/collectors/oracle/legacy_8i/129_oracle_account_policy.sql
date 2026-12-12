-- SECURITY_ORACLE_ACCOUNT_POLICY (Oracle 8i - 10g): the password and lock-out limits of each profile
-- an open account uses. The 11g+ file adds the accounts still on a default password
-- (dba_users_with_defpwd, 11g on); see ../129_oracle_account_policy.sql for why both matter.
--
--   profile:<name>   LOGGING when FAILED_LOGIN_ATTEMPTS is UNLIMITED or no password verify function
--                    is set (CIS Oracle benchmark, section 3) - reported for the operator to decide,
--                    not graded; OK otherwise. A limit of DEFAULT is read from the DEFAULT profile.
--   profiles         always one row: the counts, OK
--
-- One file from 8i to 10g: DECODE, no WITH or CASE.
SELECT
    'profile:' || x.profile AS metric_item,
    x.failed_login_attempts AS metric_value,
    'failed_login_attempts' AS metric_unit,
    DECODE(x.failed_login_attempts, 'UNLIMITED', 'LOGGING',
        DECODE(NVL(x.verify_function, 'NULL'), 'NULL', 'LOGGING', 'UNLIMITED', 'LOGGING', 'OK')) AS status,
    'profile=' || x.profile ||
        ', open_accounts=' || u.open_accounts ||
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
        MAX(DECODE(p.resource_name, 'PASSWORD_VERIFY_FUNCTION', DECODE(p.limit, 'DEFAULT', d.limit, p.limit))) AS verify_function
    FROM dba_profiles p, dba_profiles d
    WHERE d.profile = 'DEFAULT'
      AND d.resource_name = p.resource_name
      AND p.resource_type = 'PASSWORD'
    GROUP BY p.profile
) x,
-- The open accounts per profile in their own grouped view: 8i refuses a correlated scalar subquery
-- inside a GROUP BY (ORA-00979, the first run on 1.235 / 1.236, 2026-12-11).
(SELECT profile, COUNT(*) AS open_accounts FROM dba_users WHERE account_status = 'OPEN' GROUP BY profile) u
WHERE u.profile = x.profile
UNION ALL
SELECT
    'profiles',
    TO_CHAR(p.profiles),
    'profiles',
    'OK',
    'profiles=' || p.profiles || ', open_accounts=' || u.accounts
FROM (SELECT COUNT(DISTINCT profile) AS profiles FROM dba_profiles) p,
     (SELECT COUNT(*) AS accounts FROM dba_users WHERE account_status = 'OPEN') u
