#!/bin/bash
# SQL Server backup - one script covering FULL, DIFF and LOG, chosen by $BACKUP_LEVEL.
#
# Unlike Oracle/PostgreSQL, SQL Server names the three levels natively, so the level is a job
# setting rather than something the script derives from the weekday: dbabrain schedules a `full`
# job, a `diff` job and a `log` job against the same entry, each with its own time window.
# That is also why retention here is by age alone and safe: a DIFF depends only on the most
# recent FULL, and a LOG chain on the FULL/DIFF before it, so the guard is "never delete a
# backup newer than the oldest one still needed" - see the retention section.
#
# Runs on the container host (shipped over SSH by dbabrain.backup_restore.backup) and
# `docker exec`s into $DOCKER_CONTAINER when one is named, and runs on the host when one is not,
# mirroring the Oracle and PostgreSQL jobs. Windows instances use the .ps1 beside this file.
#
# Layout, one file per backup:
#   $BACKUP_DIR/<DB>/FULL/<DB>_FULL_<YYYYMMDD_HHMMSS>Z.bak   the stamp is UTC, and the Z says so
#   $BACKUP_DIR/<DB>/DIFF/<DB>_DIFF_<YYYYMMDD_HHMMSS>Z.bak
#   $BACKUP_DIR/<DB>/LOG/<DB>_LOG_<YYYYMMDD_HHMMSS>Z.trn
#   $BACKUP_DIR/_cert/<CERT_NAME>.cer + .pvk        the encryption certificate, exported once
#
# ENCRYPTION. With $BACKUP_ENCRYPTION_PASSWORD set, every backup is written
# `WITH ENCRYPTION (ALGORITHM = AES_256, SERVER CERTIFICATE = ...)`. SQL Server needs a
# certificate for that, so the script creates one (and the master key it hangs off) on first
# run and exports it next to the backups - because a backup encrypted with a certificate that
# exists only inside the source instance cannot be restored anywhere else. The exported
# private key is itself protected by the same passphrase. Restoring elsewhere = import that
# .cer/.pvk pair into the target instance first; dbabrain.backup_restore.certificate does this
# for the production flow.
#
# Env: DOCKER_CONTAINER (OPTIONAL since 0.21.0 - unset means this Linux host), BACKUP_DIR (required, path inside the container),
#      BACKUP_LEVEL (required: full|diff|log),
#      MSSQL_USER (required: the SQL login, no default), MSSQL_PASSWORD (required, from env_secrets),
#      MSSQL_DATABASES (optional comma list; default = every online user database), MSSQL_TAKEN_ALREADY
#      (optional, one name a line: databases a retry leaves out), BACKUP_ENCRYPTION_PASSWORD (optional, from
#      env_secrets; absent = unencrypted), BACKUP_CERT_NAME (default dbabrain_backup_cert), RETENTION_DAYS
#      (default 14), RETENTION_SECONDS (optional; a window under a day, which wins over RETENTION_DAYS).
#      RETENTION_FULL_SECONDS, RETENTION_DIFF_SECONDS, RETENTION_LOG_SECONDS (optional, all three or none;
#      seconds or keep): each folder by its own window, instead of the one above (0.35.0).
# Exit: 0 on success, non-zero on failure. Prints {"result":{"status":"ok",...}} only on a completed run.
# Receipt (0.34.0; JSON lines since 2.2 - output_script_line): one {"backup_file": ...} line per backup
# file written - its sha256 taken where it lies, its size, and RESTORE VERIFYONLY's verdict - which
# dbabrain records in its backup catalog; then {"result": ...} as the last line.
set -u

container="${DOCKER_CONTAINER:-}"
readable_by="${BACKUP_FILES_READABLE_BY:-}"
backup_dir="${BACKUP_DIR:-}"
level="$(printf '%s' "${BACKUP_LEVEL:-}" | tr '[:upper:]' '[:lower:]')"
mssql_user="${MSSQL_USER:-}"
mssql_password="${MSSQL_PASSWORD:-}"
export SQLCMDPASSWORD="$mssql_password"
databases_csv="${MSSQL_DATABASES:-}"
enc_password="${BACKUP_ENCRYPTION_PASSWORD:-}"
cert_name="${BACKUP_CERT_NAME:-dbabrain_backup_cert}"
retention_days="${RETENTION_DAYS:-14}"
retention_seconds="${RETENTION_SECONDS:-}"

# The receipt is JSON, one compact object per line (2.2; dbabrain.lib.script_receipt): bash builds no JSON,
# so these print its pieces - a text quoted and escaped, a whole number or null, true / false / null.
json_text() {
    local s="$1"
    s="${s//\\/\\\\}"; s="${s//\"/\\\"}"; s="${s//$'\t'/\\t}"; s="${s//$'\r'/}"; s="${s//$'\n'/\\n}"
    printf '"%s"' "$s"
}
json_int() { case "$1" in ''|*[!0-9]*) printf 'null' ;; *) printf '%s' "$1" | sed 's/^0*\([0-9]\)/\1/' ;; esac; }
json_bool() { case "$1" in yes|true) printf 'true' ;; no|false) printf 'false' ;; *) printf 'null' ;; esac; }

die() { printf '{"result":{"status":"error","reason":%s}}\n' "$(json_text "$1")" >&2; exit 1; }

# Where a stop finds this run (0.34.0): this shell's pid, under the run's tag, removed on exit.
# backup-stop ends the tree under it - killing the engine session alone left the script to start the
# next database a second later (a production SQL Server).
if [ -n "${DBABRAIN_RUN_TAG:-}" ]; then
    # In this login's own folder, closed to every other: whoever makes it first in /tmp owns it, and a link of
    # theirs there would be written through, a pid of theirs ended by the stop.
    run_dir="${TMPDIR:-/tmp}/dbabrain_runs"
    run_file="${run_dir}/${DBABRAIN_RUN_TAG}.pid"
    mkdir -m 700 "$run_dir" 2>/dev/null
    if [ -d "$run_dir" ] && [ ! -L "$run_dir" ] && [ -O "$run_dir" ] && chmod 700 "$run_dir" 2>/dev/null \
            && rm -f "$run_file" 2>/dev/null && printf '%s\n' "$$" > "$run_file" 2>/dev/null; then
        trap 'rm -f "$run_file"' EXIT
    else
        printf 'warning: %s is not a folder of this login alone, so this run left no pid there and backup-stop cannot end it\n' \
            "$run_dir" >&2
    fi
fi
run_host=()
[ -n "${DBABRAIN_RUN_TAG:-}" ] && run_host=(-H "dbabrain:${DBABRAIN_RUN_TAG}")

[ -n "$backup_dir" ]     || die "BACKUP_DIR is not set."
case "$readable_by" in
    owner|group|everyone) ;;
    "") die "BACKUP_FILES_READABLE_BY is not set - the entry states backup_files_readable_by (owner, group or everyone)." ;;
    *)  die "BACKUP_FILES_READABLE_BY must be owner, group or everyone: '${readable_by}'." ;;
esac
[ -n "$mssql_password" ] || die "MSSQL_PASSWORD is not set (declare it in the job's env_secrets)."
[ -n "$mssql_user" ]     || die "MSSQL_USER is not set (state the SQL login in the job's env - there is no default)."
case "$level" in
    full|diff|log) ;;
    *) die "BACKUP_LEVEL must be full, diff or log: '${BACKUP_LEVEL:-}'." ;;
esac
case "$retention_days" in
    ''|*[!0-9]*) die "RETENTION_DAYS must be a whole number of days: '${retention_days}'." ;;
esac
# A window under a day arrives in seconds, because days cannot say it: unset, a two-hour lab
# retention ran on the 14-day default and nothing was ever removed. `find` counts minutes, and
# the age is the file's own on this host's clock - no time zone enters it.
age_test="-mtime +${retention_days}"
retention_window="${retention_days}d"
if [ -n "$retention_seconds" ]; then
    case "$retention_seconds" in
        *[!0-9]*) die "RETENTION_SECONDS must be a whole number of seconds: '${retention_seconds}'." ;;
    esac
    [ "$retention_seconds" -ge 60 ] \
        || die "RETENTION_SECONDS must be at least 60: '${retention_seconds}'."
    age_test="-mmin +$(( retention_seconds / 60 ))"
    retention_window="${retention_seconds}s"
fi
# Per file type (0.35.0): FULL, DIFF and LOG each by its own window. One window over the three
# meant the LOG job - every few minutes, often the shortest - pruned the FULLs and DIFFs its
# sibling jobs meant to keep. All three or none: a folder with no window of its own is not guessed.
per_type=""
for kind in FULL DIFF LOG; do
    eval "window=\${RETENTION_${kind}_SECONDS:-}"
    [ -n "$window" ] && per_type=1
done
if [ -n "$per_type" ]; then
    for kind in FULL DIFF LOG; do
        eval "window=\${RETENTION_${kind}_SECONDS:-}"
        case "$window" in
            keep) ;;
            ''|*[!0-9]*) die "RETENTION_${kind}_SECONDS must be seconds (at least 60) or keep: '${window}'." ;;
            *) [ "$window" -ge 60 ] || die "RETENTION_${kind}_SECONDS must be at least 60, or keep: '${window}'." ;;
        esac
    done
fi
# Only the files written before a moment are the age window's (0.39.0). A backup that goes to the
# repository is not cleaned by age at its source any more; one that does not go there still is, by
# the retention its entry states. An entry whose files are released by the repository copy hands
# RETENTION_ONLY_BEFORE (epoch seconds, UTC) = the moment from which its files go there: a file
# written since is deleted only after its copy is proven, never here.
only_before="${RETENTION_ONLY_BEFORE:-}"
only_before_test=""
only_before_said=""
if [ -n "$only_before" ]; then
    case "$only_before" in
        *[!0-9]*) die "RETENTION_ONLY_BEFORE must be epoch seconds: '${only_before}'." ;;
    esac
    only_before_test="! -newermt @${only_before}"
    only_before_said=" (only files written before @${only_before}: the newer are the repository copy's to release)"
fi

# $DOCKER_CONTAINER is optional since 0.21.0: set it for an instance inside a container, leave it
# unset for one installed on this Linux host. A NARROWER gap than the PostgreSQL and Oracle scripts
# closed - SQL Server on Windows is backed up by mssql_backup_database.ps1 beside this file, so what
# was unreachable was only SQL Server installed natively on Linux.
#
# `exec_here` wraps one command; every sqlcmd call below goes through it, so a call written for one
# of the two paths cannot quietly work in testing and fail on the other.
if [ -n "$container" ]; then
    # docker CLI: plain first, fall back to sudo (host user may not be in the docker group).
    DOCKER="docker"
    $DOCKER info >/dev/null 2>&1 || DOCKER="sudo docker"
    $DOCKER inspect "$container" >/dev/null 2>&1 \
        || die "container '${container}' not found or docker unavailable on host."
    # Present is not running. A stopped container used to fail further on, as whatever the first
    # exec could not do - "no sqlcmd found (container X); install mssql-tools" - which sends the
    # reader to install tools that are there.
    [ "$($DOCKER inspect -f '{{.State.Running}}' "$container" 2>/dev/null)" = "true" ] \
        || die "container '${container}' is not running - start it (docker start ${container}) and run the backup again."
    # stdin is closed on every docker exec: this whole script arrives on the host's `bash -s`
    # stdin, and an exec that keeps it open would eat the rest of the script.
    exec_here() { $DOCKER exec -i -e SQLCMDPASSWORD "$container" "$@" < /dev/null; }
    # The same, reading the caller's stdin: a batch that carries a secret is fed to sqlcmd this way.
    exec_stdin() { $DOCKER exec -i -e SQLCMDPASSWORD "$container" "$@"; }
    probe_here() { $DOCKER exec "$container" sh -c "$1" >/dev/null 2>&1; }
    # Root where the engine runs, for the one thing its own user cannot do: take over a backup
    # folder someone else made (see "writable by the engine" below).
    exec_as_root() { $DOCKER exec -u 0 -i "$container" "$@" < /dev/null; }
    where="container ${container}"
else
    exec_here() { "$@" < /dev/null; }
    exec_stdin() { "$@"; }
    probe_here() { sh -c "$1" >/dev/null 2>&1; }
    # Never prompts: a host whose sudo wants a password fails here and the folder is named below.
    exec_as_root() { sudo -n "$@" < /dev/null; }
    where="this host"
fi
printf 'reaching the instance: %s\n' "$where"

# sqlcmd moved between tool versions; take whichever is present. The same list either way - the
# mssql-tools paths are where a native Linux install puts them too, not only the image.
sqlcmd_bin=""
for candidate in /opt/mssql-tools18/bin/sqlcmd /opt/mssql-tools/bin/sqlcmd sqlcmd; do
    if probe_here "test -x '$candidate'" || probe_here "command -v $candidate"; then
        sqlcmd_bin="$candidate"; break
    fi
done
[ -n "$sqlcmd_bin" ] || die "no sqlcmd found (${where}); install mssql-tools or set DOCKER_CONTAINER."

# -C trusts the self-signed server certificate the image generates; -b makes sqlcmd exit
# non-zero on a SQL error, which is what turns a failed BACKUP into a failed job.
# stdin is closed on every docker exec: this whole script arrives on the host's `bash -s`
# stdin, and an exec that keeps it open would eat the rest of the script.
# The login's password is never an argument: sqlcmd reads SQLCMDPASSWORD (exported above, handed to
# the container by name with `-e SQLCMDPASSWORD`). As `-P` it was in `ps` on the host and in the
# container for every statement. -x: sqlcmd takes the text as it is. Without it a `$(NAME)` in a
# database's name is a variable of sqlcmd's own, put in from the environment - where the login's
# password is.
run_sql() {
    exec_here "$sqlcmd_bin" -C -b -x -S localhost ${run_host[@]+"${run_host[@]}"} -U "$mssql_user" -Q "$1"
}
# A batch that carries a secret (the encryption password) goes in on stdin, not in -Q.
run_sql_secret() {
    printf '%s\n' "$1" | exec_stdin "$sqlcmd_bin" -C -b -x -S localhost ${run_host[@]+"${run_host[@]}"} -U "$mssql_user" -i /dev/stdin
}
query_sql() {   # single column, no headers, trimmed; its exit code is sqlcmd's, not sed's
    exec_here "$sqlcmd_bin" -C -b -x -S localhost ${run_host[@]+"${run_host[@]}"} \
        -U "$mssql_user" -h -1 -W -Q "SET NOCOUNT ON; $1" \
        | sed '/^$/d;/^(.*rows affected)$/d'
    return "${PIPESTATUS[0]}"
}

sql_escape() { printf '%s' "$1" | sed "s/'/''/g"; }
# A name inside [brackets]: `]` is what ends it there, so `]` is what is doubled.
sql_name() { printf '%s' "$1" | sed 's/]/]]/g'; }

run_sql "SELECT 1;" >/dev/null 2>&1 || die "cannot log in to '${container}' as ${mssql_user}."

# The backup folder must be writable by SQL Server itself - uid 10001 in the image - not only by
# whoever made the folder above it. A lab's bind mount belongs to the SSH user, so every backup
# into it once failed "mkdir: Permission denied" until the folder was handed over by hand. So it
# is made as root where the engine runs and given to the user the engine runs as.
backup_dir_writable() { exec_here mkdir -p "$backup_dir" 2>/dev/null && exec_here test -w "$backup_dir"; }
if ! backup_dir_writable; then
    engine_owner="$(exec_here sh -c 'echo "$(id -u):$(id -g)"' 2>/dev/null)"
    [ -n "$engine_owner" ] && exec_as_root \
        sh -c "mkdir -p '${backup_dir}' && chown -R '${engine_owner}' '${backup_dir}'" >/dev/null 2>&1
fi
backup_dir_writable \
    || die "cannot write to ${backup_dir} as the SQL Server user (${where}) - give that folder to the user the engine runs as."

# --------------------------------------------------------------------------- #
# Encryption material: a master key + certificate, created once and exported so
# the backups can be restored on another instance.
# --------------------------------------------------------------------------- #
encrypt_clause=""
if [ -n "$enc_password" ]; then
    esc_pw="$(sql_escape "$enc_password")"
    esc_cert="$(sql_escape "$cert_name")"
    cert_dir="${backup_dir%/}/_cert"
    exec_here mkdir -p "$cert_dir" \
        || die "cannot create ${cert_dir} (${where})."

    run_sql_secret "
IF NOT EXISTS (SELECT 1 FROM sys.symmetric_keys WHERE name = '##MS_DatabaseMasterKey##')
    CREATE MASTER KEY ENCRYPTION BY PASSWORD = '${esc_pw}';
IF NOT EXISTS (SELECT 1 FROM sys.certificates WHERE name = '${esc_cert}')
    CREATE CERTIFICATE [${cert_name}] WITH SUBJECT = 'dbabrain backup encryption';
" >/dev/null || die "could not create the backup master key/certificate."

    # Export once. Without the .cer/.pvk pair beside the backups, an encrypted backup is
    # restorable only on the instance that wrote it — which defeats the point of taking it.
    # 0.37.0: a certificate dbabrain's vault holds (BACKUP_CERT_HELD_THUMBPRINTS, by thumbprint) was
    # taken off this server on purpose - it is not exported again. A thumbprint the vault does not
    # hold (a new certificate) is exported as before, and said, so it is taken too.
    held_by_vault=""
    if [ -n "${BACKUP_CERT_HELD_THUMBPRINTS:-}" ]; then
        thumb="$(query_sql "SELECT LOWER(CONVERT(varchar(40), thumbprint, 2)) FROM sys.certificates WHERE name = N'${esc_cert}';" | head -n 1 | tr -d '[:space:]')"
        case ",$(printf '%s' "$BACKUP_CERT_HELD_THUMBPRINTS" | tr -d '[:space:]' | tr 'A-F' 'a-f')," in
            *",${thumb},"*) [ -n "$thumb" ] && held_by_vault=1 ;;
        esac
        if [ -n "$held_by_vault" ]; then
            printf 'backup certificate %s (thumbprint %s) is kept by dbabrain - not exported\n' "$cert_name" "$thumb"
        else
            printf 'warning: backup certificate %s has thumbprint %s, which dbabrain'"'"'s vault does not hold - exported; take it with take-certificate\n' "$cert_name" "$thumb"
        fi
    fi
    if [ -z "$held_by_vault" ] && ! exec_here test -f "${cert_dir}/${cert_name}.cer"; then
        run_sql_secret "
BACKUP CERTIFICATE [${cert_name}]
    TO FILE = '${cert_dir}/${cert_name}.cer'
    WITH PRIVATE KEY (
        FILE = '${cert_dir}/${cert_name}.pvk',
        ENCRYPTION BY PASSWORD = '${esc_pw}'
    );
" >/dev/null || die "could not export the backup certificate to ${cert_dir}."
        printf 'exported backup certificate: %s/%s.cer\n' "$cert_dir" "$cert_name"
    fi
    encrypt_clause=", ENCRYPTION (ALGORITHM = AES_256, SERVER CERTIFICATE = [${cert_name}])"
fi

# --------------------------------------------------------------------------- #
# Which databases.
# --------------------------------------------------------------------------- #
# A name is whatever a login that may create a database typed. Its files lie in a folder of that name, so
# one that is no folder of its own - it would place them, and the retention's delete, in another's - is
# refused by name; the run goes on to the next database and ends failed. So is one that begins with a space:
# SQL Server drops that space from the file it writes, and the backup is not where its name says.
databases=()
failed=0
refused=""
listed=""
# What the job backed up already before it failed, one name a line: its retry leaves those out, the listed
# and the found alike, and takes the rest.
taken_already="${MSSQL_TAKEN_ALREADY:-}"
is_taken() { case $'\n'"$taken_already"$'\n' in *$'\n'"$1"$'\n'*) return 0 ;; esac; return 1; }
add_database() {
    case "$1" in
        ''|.|..|' '*|*/*|*\\*|*[[:cntrl:]]*)
            shown="'$(printf '%s' "$1" | tr '[:cntrl:]' '?')'"
            printf 'ERROR not backed up, its name cannot be a folder: %s\n' "$shown" >&2
            refused="${refused}${refused:+, }${shown}"
            failed=1 ;;
        *)
            if [ -n "$taken_already" ] && is_taken "$1"; then
                printf -- '-- left out, backed up already before this retry: %s\n' "$1"
            else
                databases+=("$1")
            fi ;;
    esac
}
# One name a line, whatever is in it: split at spaces, `a b` was backed up as `a` and as `b`.
if [ -n "$databases_csv" ]; then
    while IFS= read -r db; do
        [ -n "$db" ] && add_database "$db"
    done <<NAMES
$(printf '%s' "$databases_csv" | tr ',' '\n' | sed 's/^ *//;s/ *$//')
NAMES
else
    # Online user databases only. tempdb is never backed up; model/msdb/master are excluded
    # because restoring them onto a different instance is a different operation entirely.
    # A LOG backup additionally needs FULL recovery — a SIMPLE database has no log chain and
    # BACKUP LOG on it fails, so it is filtered out rather than allowed to fail the job.
    recovery_filter=""
    [ "$level" = "log" ] && recovery_filter="AND recovery_model_desc <> 'SIMPLE'"
    # In brackets, so nothing that trims or filters a line takes a part of a name or a whole one. A line
    # break inside a name becomes a control character: one name, refused, and not two others.
    listed="$(query_sql "
SELECT N'[' + RTRIM(REPLACE(REPLACE(name, NCHAR(13), NCHAR(1)), NCHAR(10), NCHAR(1))) + N']' FROM sys.databases
 WHERE database_id > 4 AND state_desc = 'ONLINE' AND is_read_only = 0
   ${recovery_filter}
 ORDER BY name;")" || die "cannot read which databases this instance has: ${listed}"
    while IFS= read -r line; do
        case "$line" in
            '') ;;
            '['*']') line="${line#\[}"; add_database "${line%\]}" ;;
            *) die "cannot read which databases this instance has: ${line}" ;;
        esac
    done <<NAMES
$listed
NAMES
fi
# Nothing to back up is no success by itself (2.10.0): an instance whose databases are all SUSPECT or
# RECOVERY_PENDING ended `ok` every night. The run fails and names each database it passed over, and why. Two
# cases end ok as they did: a retry whose databases were all taken before it, and a LOG job of an instance whose
# online databases keep no log chain (SIMPLE, read-only).
if [ "${#databases[@]}" -eq 0 ] && [ "$failed" -eq 0 ] && [ -z "$databases_csv" ] && [ -z "$listed" ]; then
    passed_over="$(query_sql "
SELECT N'[' + REPLACE(REPLACE(name, NCHAR(13), NCHAR(1)), NCHAR(10), NCHAR(1)) + N'] ' + state_desc
     + CASE WHEN is_read_only = 1 THEN N', read-only' ELSE N'' END + N', ' + recovery_model_desc
  FROM sys.databases WHERE database_id > 4 ORDER BY CASE WHEN state_desc = 'ONLINE' THEN 1 ELSE 0 END, name;")" \
        || die "cannot read why no database is to be backed up: ${passed_over}"
    if [ "$level" != "log" ] || printf '%s\n' "$passed_over" | grep -v '^$' | grep -qv '\] ONLINE'; then
        die "no database to back up at level ${level}: $(
            if [ -n "$passed_over" ]; then
                printf 'passed over %s' "$(printf '%s' "$passed_over" | tr '\n' ';' | sed 's/;$//; s/;/; /g')"
            else printf 'the instance has no user database, or this login sees none'; fi)."
    fi
fi
if [ "${#databases[@]}" -eq 0 ] && [ "$failed" -eq 0 ]; then
    printf '{"result":{"status":"ok","level":%s,"databases":[],"note":%s}}\n' "$(json_text "$level")" \
        "$(json_text "no database to back up at level ${level}")"
    exit 0
fi

# A DIFF with no FULL behind it cannot be restored; SQL Server would silently promote it to a
# full ("base backup not found" only appears at restore time on some paths). Refuse instead - that database
# alone: one created since the last full stopped the DIFF of every other. The run ends failed.
baseless=""
if [ "$level" = "diff" ]; then
    with_full=()
    for db in ${databases[@]+"${databases[@]}"}; do
        has_full="$(query_sql "
SELECT COUNT(*) FROM msdb.dbo.backupset
 WHERE database_name = '$(sql_escape "$db")' AND type = 'D';")"
        case "$has_full" in
            ''|*[!0-9]*)
                printf 'ERROR not backed up, cannot read the backup history of %s\n' "$db" >&2 ;;
            0)
                printf 'ERROR not backed up, no FULL backup exists for %s; a DIFF would have nothing to restore onto\n' "$db" >&2 ;;
            *) with_full+=("$db"); continue ;;
        esac
        baseless="${baseless}${baseless:+, }'${db}'"
        failed=1
    done
    databases=(${with_full[@]+"${with_full[@]}"})
fi

# The file's path on this server, not inside the container (0.34.0): through the container's
# mount that holds it, the longest one first. Empty for a file in no mount - it then lives only in
# the container's own layer, gone with the container, which is worth the catalog saying.
_dbabrain_mounts=""
if [ -n "$container" ]; then
    _dbabrain_mounts="$($DOCKER inspect -f '{{range .Mounts}}{{.Destination}}|{{.Source}}{{"\n"}}{{end}}' "$container" 2>/dev/null)"
fi
host_path_of() {
    if [ -z "$container" ]; then printf '%s' "$1"; return 0; fi
    _best_dst=""; _best_src=""
    while IFS='|' read -r _dst _src; do
        [ -n "$_dst" ] || continue
        case "$1" in
            "$_dst"|"$_dst"/*)
                if [ "${#_dst}" -gt "${#_best_dst}" ]; then _best_dst="$_dst"; _best_src="$_src"; fi ;;
        esac
    done <<HOSTPATHS
$_dbabrain_mounts
HOSTPATHS
    if [ -n "$_best_dst" ]; then printf '%s%s' "$_best_src" "${1#"$_best_dst"}"; fi
    return 0
}

# One receipt line per file written: the sha256 taken where the file lies - inside the container
# when there is one - so nothing is moved to be hashed. A file that cannot be hashed is still
# listed, with an empty sha256: dbabrain records it as unverified rather than not at all.
emit_file() {
    f_size="$(exec_here stat -c %s "$3" 2>/dev/null | tr -d '[:space:]')"
    f_sha="$(exec_here sha256sum "$3" 2>/dev/null | cut -d' ' -f1 | tr -d '[:space:]')"
    if [ "${#f_sha}" -ne 64 ]; then
        printf 'warning: could not hash %s\n' "$3" >&2
        f_sha=""
    fi
    # Encrypted exactly when this script wrote it WITH ENCRYPTION - when a passphrase was given.
    f_encrypted=no
    [ -n "$encrypt_clause" ] && f_encrypted=yes
    printf '{"backup_file":{"db":%s,"type":%s,"size":%s,"sha256":%s,"verify":%s,"encrypted":%s,"start":%s,"host_path":%s,"container":%s,"path":%s}}\n' \
        "$(json_text "$1")" "$(json_text "$2")" "$(json_int "${f_size:-}")" "$(json_text "$f_sha")" "$(json_text "$4")" \
        "$(json_bool "$f_encrypted")" "$(json_text "${5:-}")" "$(json_text "$(host_path_of "$3")")" "$(json_text "$container")" \
        "$(json_text "$3")"
}

# --------------------------------------------------------------------------- #
# Back up.
# --------------------------------------------------------------------------- #
# Express has no backup compression (0.38.0): `WITH COMPRESSION` is refused there (error 1844). Asked
# of the instance itself - EngineEdition 4 is Express - never assumed from a name.
engine_edition="$(query_sql "SELECT CAST(SERVERPROPERTY('EngineEdition') AS int);" | head -n 1 | tr -d '[:space:]')"
if [ "$engine_edition" = "4" ]; then
    compress_clause=""
    printf -- '-- Express edition: backups are written without compression\n'
else
    compress_clause=", COMPRESSION"
fi

# UTC, and marked: without the Z the name read as local time on a node that runs on +07.
stamp="$(date -u +%Y%m%d_%H%M%SZ)"
for db in ${databases[@]+"${databases[@]}"}; do
    case "$level" in
        full) sub=FULL; ext=bak; clause="" ;;
        diff) sub=DIFF; ext=bak; clause=", DIFFERENTIAL" ;;
        log)  sub=LOG;  ext=trn; clause="" ;;
    esac
    target_dir="${backup_dir%/}/${db}/${sub}"
    target_file="${target_dir}/${db}_${sub}_${stamp}.${ext}"
    exec_here mkdir -p "$target_dir" \
        || { printf 'ERROR mkdir failed: %s\n' "$target_dir" >&2; failed=1; continue; }

    name_sql="$(sql_name "$db")"
    file_sql="$(sql_escape "$target_file")"
    if [ "$level" = "log" ]; then
        statement="BACKUP LOG [${name_sql}] TO DISK = '${file_sql}' WITH INIT, CHECKSUM${compress_clause}${encrypt_clause};"
    else
        statement="BACKUP DATABASE [${name_sql}] TO DISK = '${file_sql}' WITH INIT, CHECKSUM${compress_clause}${clause}${encrypt_clause};"
    fi

    printf -- '-- %s %s -> %s\n' "$db" "$level" "$target_file"
    # When this file's backup began, UTC: the run's start is the first database's, not this one's.
    started="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    # What the engine says names the database's files, and those names are the database owner's to choose:
    # behind a mark, so that no line of it is read as this script's own receipt.
    run_sql "$statement" | sed 's/^/   | /'
    if [ "${PIPESTATUS[0]}" -eq 0 ]; then
        # CHECKSUM on the way in is only half of it: VERIFYONLY re-reads what landed on disk,
        # which is the difference between "the command returned" and "the file is restorable".
        # WITH CHECKSUM (0.34.0): every page checksum the backup carries is checked as it is read.
        verify=passed
        if ! run_sql "RESTORE VERIFYONLY FROM DISK = '${file_sql}' WITH CHECKSUM;" >/dev/null; then
            printf 'ERROR verify failed: %s\n' "$target_file" >&2
            failed=1
            verify=failed
        fi
        emit_file "$db" "$sub" "$target_file" "$verify" "$started"
    else
        printf 'ERROR backup failed: %s (%s)\n' "$db" "$level" >&2
        failed=1
    fi
done

# --------------------------------------------------------------------------- #
# Retention: age-based, but never past the newest FULL.
# --------------------------------------------------------------------------- #
# Deleting by age alone can remove the FULL that every retained DIFF/LOG restores onto, leaving
# a backup set that looks present and cannot be used — the same trap the Oracle and PostgreSQL
# jobs guard against with chain-aware retention. Here the rule is simpler: keep everything at
# or newer than the newest FULL, whatever its age, and apply the age cut only below that.
# A path is handed to `sh -c` as an argument, never written into the text it runs: the text is run, and a
# name in it was. The newest full is told from the others by the file it is (-samefile), as -path reads
# its value as a pattern, and a name with a `[` in it does not match itself.
#
# Only this script's own files (2.10): <DB>_<FULL|DIFF|LOG>_<YYYYMMDD_HHMMSS>Z. Until then every .bak and .trn there went by its age,
# and a copy somebody had taken by hand before a change, or another tool's, went with them; the newest .bak of anybody was taken for the
# newest full, below which the age cuts. A [ or a * in a database's name is put in brackets: there it is itself and no pattern (a
# backslash, which would do it too, is refused in a name before this).
stamp_glob='[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]_[0-9][0-9][0-9][0-9][0-9][0-9]Z'
for db in ${databases[@]+"${databases[@]}"}; do
    db_dir="${backup_dir%/}/${db}"
    db_glob="$(printf '%s' "$db" | sed 's/[][*?]/[&]/g')"
    newest_full="$(exec_here sh -c \
        'find "$1/FULL" -maxdepth 1 -type f -name "$2" -printf "%T@ %p\n" 2>/dev/null | sort -rn | head -1 | cut -d" " -f2-' \
        sh "$db_dir" "${db_glob}_FULL_${stamp_glob}.bak" || true)"
    if [ -z "$newest_full" ]; then
        continue   # nothing to anchor retention to; keep everything
    fi
    # >>> retention per type (tests/lib/test_sqlserver_folders_are_pruned_by_their_own_window.py runs this block)
    if [ -n "$per_type" ]; then
        for kind in FULL DIFF LOG; do
            eval "window=\${RETENTION_${kind}_SECONDS}"
            if [ "$window" = keep ]; then
                printf 'retention: %s %s kept (keep), below its newest full %s\n' "$db" "$kind" "${newest_full##*/}"
                continue
            fi
            pattern="${db_glob}_${kind}_${stamp_glob}.bak"
            [ "$kind" = LOG ] && pattern="${db_glob}_LOG_${stamp_glob}.trn"
            # The newest full itself is never the cut's, whatever its age. `! -newer` does not hold it - a
            # file is not newer than itself - so `! -samefile` does.
            removed="$(exec_here sh -c '
                find "$1" -type f -name "$2" -mmin "+$3" $4 \
                     ! -newer "$5" ! -samefile "$5" -delete -print 2>/dev/null | wc -l
            ' sh "${db_dir}/${kind}" "$pattern" "$(( window / 60 ))" "$only_before_test" "$newest_full" || true)"
            printf 'retention: %s %s removed %s file(s) past its window (%ss), below its newest full %s%s\n' \
                "$db" "$kind" "$(printf '%s' "${removed:-0}" | tr -d '[:space:]')" "$window" "${newest_full##*/}" \
                "$only_before_said"
        done
        continue
    fi
    # <<< retention per type
    # `! -samefile` (0.35.0): `! -newer` matches the newest full itself, so a database whose backups
    # stopped for longer than the window lost its last FULL - the one thing this rule keeps.
    # -delete before -print: find names a file only once it is gone, so the run says what the
    # window removed - PostgreSQL and Oracle always did, and this said nothing (0.27.0).
    removed="$(exec_here sh -c '
        find "$1" -type f \( -name "$5" -o -name "$6" -o -name "$7" \) \
             $2 $3 ! -newer "$4" ! -samefile "$4" -delete -print 2>/dev/null | wc -l
    ' sh "$db_dir" "$age_test" "$only_before_test" "$newest_full" "${db_glob}_FULL_${stamp_glob}.bak" \
        "${db_glob}_DIFF_${stamp_glob}.bak" "${db_glob}_LOG_${stamp_glob}.trn" || true)"
    printf 'retention: %s removed %s file(s) past the window (%s), below its newest full %s%s\n' \
        "$db" "$(printf '%s' "${removed:-0}" | tr -d '[:space:]')" "$retention_window" \
        "${newest_full##*/}" "$only_before_said"
done

# --- Who may read what lies there -----------------------------------------------------------------
# The entry's own word (2.10, backup_files_readable_by). Every run opened the whole folder to every account of the host, so that the
# login that copies the files could read them: whoever may sign in to the host could then take the database with them, and a backup of
# PostgreSQL is not encrypted there. The copy reads as the account that owns them, or inside the container; where its login is neither,
# the entry says group or everyone. Set again by every run: each writes new files.
case "$readable_by" in
    owner) read_modes='go-rwx' ;;
    group) read_modes='g+rX,o-rwx' ;;
    everyone) read_modes='a+rX' ;;
esac
exec_here chmod -R "$read_modes" "$backup_dir" \
    || printf 'warning: could not set who may read %s\n' "$backup_dir" >&2
if [ -z "$container" ] && [ "$readable_by" != everyone ] \
        && [ -n "$(find "$backup_dir" ! -readable -print -quit 2>/dev/null)" ]; then
    printf 'warning: %s, the login that copies from here, cannot read all of %s: state group or everyone in backup_files_readable_by\n' \
        "$(id -un 2>/dev/null)" "$backup_dir" >&2
fi

[ "$failed" -eq 0 ] || die "one or more ${level} backups failed.${baseless:+ Not backed up, no FULL backup of it is known to the server, which a DIFF is restored onto: ${baseless}. Run the full job first.}${refused:+ Not backed up, a name that cannot be a folder ('/', '\\', '.', '..', a control character, a space in front): ${refused}. Rename it.}"
# The databases as a JSON list: names from sys.databases, each quoted and escaped.
databases_json="$(for db in ${databases[@]+"${databases[@]}"}; do json_text "$db"; printf ','; done)"
printf '{"result":{"status":"ok","level":%s,"databases":[%s],"encrypted":%s}}\n' \
    "$(json_text "$level")" "${databases_json%,}" "$([ -n "$enc_password" ] && echo true || echo false)"
