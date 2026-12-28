#!/bin/bash
# Oracle RMAN archivelog backup - runs on a short interval (every 15 minutes) to keep the
# recovery point close to now and to stop the FRA filling up between database backups.
#
# Runs on the machine the database is on, shipped over SSH by dbabrain.backup_restore.backup;
# with $DOCKER_CONTAINER set it
# `docker exec`s into $DOCKER_CONTAINER, mirroring the metrics docker collector.
#
# The control file and SPFILE ride along with every archivelog run, not just with the daily
# database backup. They are tiny and they change far more often than the datafiles do (every
# tablespace/redo/parameter change rewrites them), so pairing them with the 15-minute job keeps
# the newest copy minutes old instead of up to a day old. Autobackup is on as well, but it only
# fires after structural changes and RMAN operations - an explicit backup is the guarantee.
#
# DELETE INPUT is deliberately NOT used: a log is removed only by the retention sweep below,
# after it has been backed up.
#
# The deletion policy does NOT include APPLIED ON ALL STANDBY. It did, which is the correct
# policy while Data Guard works - it stops retention from removing a log the standby still
# needs. But this lab's standby stopped receiving logs at sequence 14 (the redo shipper sidecar
# fails every cycle) while the primary passed 2300, so nothing ever satisfied "applied on all
# standby" and retention could delete nothing at all: the archive grew to 13 GB and kept going.
# A policy that silently disables retention is worse than no policy, so this now deletes what
# has been backed up. Restore APPLIED ON ALL STANDBY once the standby is rebuilt and shipping.
#
# Env: DOCKER_CONTAINER (OPTIONAL since 0.21.0 - unset means this host), BACKUP_DIR (required, path inside the container),
#      RETENTION_DAYS (default 7 - archivelog backups are kept shorter than database backups),
#      ORACLE_SID (optional; the container login profile's own when unset - set it when the
#      container serves more than one instance, because `rman target /` connects to whichever
#      SID the profile happens to export),
#      ORACLE_OS_USER (optional OS user inside the container; the image default when
#      unset - the PostgreSQL script pins its own because a backup written by the wrong
#      user is unrestorable),
#      RMAN_CONFIGURE (required: apply|skip - the entry's oracle_rman_configure; see the block that builds
#      the CONFIGURE lines).
#      RMAN_COMPRESSION (required: basic|none - the entry's oracle_rman_compression; basic writes
#      AS COMPRESSED BACKUPSET with the BASIC algorithm, the one that needs no Advanced
#      Compression licence; RMAN decompresses on RESTORE and DUPLICATE by itself).
# Receipt (0.34.0; JSON lines since 2.2 - output_script_line): one {"backup_file": ...} line per backup piece -
# its type from the RMAN tag, its sha256, and RMAN VALIDATE BACKUPSET's verdict on this run's sets - then
# {"result": {"status": "ok", ...}} as the last line; a failure prints {"result": {"status": "error", ...}}.
# Exit: 0 on success, non-zero on failure (the runner records status from this).
set -u

container="${DOCKER_CONTAINER:-}"
readable_by="${BACKUP_FILES_READABLE_BY:-}"
backup_dir="${BACKUP_DIR:-}"
retention_days="${RETENTION_DAYS:-7}"
retention_seconds="${RETENTION_SECONDS:-}"
oracle_sid="${ORACLE_SID:-}"
# When this run began: the receipt validates the backup sets completed since (0.34.0).
run_started="$(date +%s)"
# The same instant as UTC text, for the receipt's start=: one RMAN command writes every piece
# of the run, so the run's start is each piece's.
run_started_utc="$(date -u -d "@${run_started}" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u +%Y-%m-%dT%H:%M:%SZ)"
rman_configure="${RMAN_CONFIGURE:-}"
rman_compression="${RMAN_COMPRESSION:-}"
oracle_os_user="${ORACLE_OS_USER:-}"

# Empty means "the image's default", which is what the Oracle containers it was proven on run as and
# therefore the only behaviour that has ever been exercised. It is a variable rather than a hardcoded
# `-u oracle` for that reason: the PostgreSQL script pins `-u postgres` because getting it wrong there
# writes the backup root-owned and 0700, and PostgreSQL then refuses to start on the restored
# directory - a backup that looks present and is not restorable. Oracle inherits the same shape of
# risk, so the knob exists; picking a default nobody has run would be inventing a fix.
exec_user=""
[ -n "$oracle_os_user" ] && exec_user="-u ${oracle_os_user}"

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

# The entry's oracle_backup_method, handed by dbabrain: an entry that says exp or expdp is never
# backed up by RMAN because its job named this script.
[ "${ORACLE_BACKUP_METHOD:-}" = "rman" ] \
    || die "ORACLE_BACKUP_METHOD must be rman for this RMAN script, got '${ORACLE_BACKUP_METHOD:-}' - the entry's oracle_backup_method."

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

[ -n "$backup_dir" ] || die "BACKUP_DIR is not set."
case "$readable_by" in
    owner|group|everyone) ;;
    "") die "BACKUP_FILES_READABLE_BY is not set - the entry states backup_files_readable_by (owner, group or everyone)." ;;
    *)  die "BACKUP_FILES_READABLE_BY must be owner, group or everyone: '${readable_by}'." ;;
esac

case "$retention_days" in
    ''|*[!0-9]*) die "RETENTION_DAYS must be a whole number of days: '${retention_days}'." ;;
esac
case "$retention_seconds" in
    *[!0-9]*) die "RETENTION_SECONDS must be a whole number of seconds: '${retention_seconds}'." ;;
esac
# How far back an archived log stays on disk once it has been backed up. Days, or - for a window
# under a day - the seconds as a fraction of one: RMAN takes a date expression here. The BACKUPS
# of archivelogs keep the day-based line below: under a day they are removed by the database
# job's sweep after its next level 0 (oracle_rman_database.sh), never ahead of the level 0 that
# makes them unnecessary.
log_age="${retention_days}"
[ -n "$retention_seconds" ] && log_age="${retention_seconds}/86400"
# >>> retention per type (0.35.0; tests/lib/test_oracle_pieces_keep_their_own_windows.py runs this block)
# A job naming types: ARCHIVELOG is how long a backed-up log stays on DISK. The BACKUPS of the logs
# follow RMAN_L0's window, never ARCHIVELOG's: a level 0 is a hot backup and needs the logs written
# during it to become consistent - cutting their backups shorter would leave every older level 0
# unrestorable while it still looked present.
if [ -n "${RETENTION_ARCHIVELOG_SECONDS:-}" ]; then
    case "$RETENTION_ARCHIVELOG_SECONDS" in
        ''|*[!0-9]*) die "RETENTION_ARCHIVELOG_SECONDS must be seconds (at least 60): '${RETENTION_ARCHIVELOG_SECONDS}'." ;;
    esac
    [ "$RETENTION_ARCHIVELOG_SECONDS" -ge 60 ] \
        || die "RETENTION_ARCHIVELOG_SECONDS must be at least 60: '${RETENTION_ARCHIVELOG_SECONDS}'."
    log_age="${RETENTION_ARCHIVELOG_SECONDS}/86400"
fi
if [ -n "${RETENTION_RMAN_L0_SECONDS:-}" ]; then
    case "$RETENTION_RMAN_L0_SECONDS" in
        ''|*[!0-9]*) die "RETENTION_RMAN_L0_SECONDS must be seconds (at least 60): '${RETENTION_RMAN_L0_SECONDS}'." ;;
    esac
    retention_days=$(( RETENTION_RMAN_L0_SECONDS / 86400 ))
    [ "$retention_days" -ge 1 ] || retention_days=1
fi
# <<< retention per type

# Required: the backup entry's oracle_sid. It is exported into a shell inside the container, so it
# has to be an identifier and nothing else.
[ -n "$oracle_sid" ] || die "ORACLE_SID is not set - the backup entry states its oracle_sid."
case "$oracle_sid" in
    *[!A-Za-z0-9_]*) die "ORACLE_SID must be letters, digits and underscores: '${oracle_sid}'." ;;
esac

# Unquoted on the docker command line - it has to be, because an empty value must expand to no
# argument at all rather than to an empty one - so it cannot be allowed to carry a space.
case "$oracle_os_user" in
    *[!A-Za-z0-9_]*) die "ORACLE_OS_USER must be letters, digits and underscores: '${oracle_os_user}'." ;;
esac

case "$rman_compression" in
    basic) as_backupset="AS COMPRESSED BACKUPSET "
           compression_line="SET COMPRESSION ALGORITHM 'BASIC';" ;;
    none)  as_backupset=""
           compression_line="" ;;
    "")    die "RMAN_COMPRESSION is not set - the entry states oracle_rman_compression (basic or none)." ;;
    *)     die "RMAN_COMPRESSION must be basic or none: '${rman_compression}'." ;;
esac

case "$rman_configure" in
    apply|skip) ;;
    "") die "RMAN_CONFIGURE is not set - the entry states oracle_rman_configure (apply or skip)." ;;
    *) die "RMAN_CONFIGURE must be apply or skip: '${rman_configure}'." ;;
esac

# ORACLE_HOME (2.2): Oracle on this host itself - the instance's oracle_home, which dbabrain hands over - exported
# with its bin first on PATH AFTER the login profile, as the SID is below: an SSH command reads no profile, and a
# host may hold two homes, so the profile is not the instance's word. Unused in a container (the image's own).
oracle_home="${ORACLE_HOME:-}"
home_export=""
if [ -z "${DOCKER_CONTAINER:-}" ] && [ -n "$oracle_home" ]; then
    case "$oracle_home" in
        /*[!A-Za-z0-9_./-]*|[!/]*) die "ORACLE_HOME must be an absolute path of letters, digits, _ . / -: '${oracle_home}'." ;;
    esac
    home_export="export ORACLE_HOME='${oracle_home}' PATH='${oracle_home}/bin':\$PATH; "
fi

# $DOCKER_CONTAINER is optional since 0.21.0: set it for a database inside a container, leave it
# unset for one installed on this host. The choice is made once, here, and everything below goes
# through `run_db` (a shell command) and `run_rman` (the same, with RMAN's script on stdin). Before
# this, `docker exec` was written out at each of the four call sites, so there was nothing to switch.
if [ -n "$container" ]; then
    DOCKER="docker"
    $DOCKER info >/dev/null 2>&1 || DOCKER="sudo docker"
    $DOCKER inspect "$container" >/dev/null 2>&1 \
        || die "container '${container}' not found or docker unavailable on host."
    # Present is not running. A stopped container used to fail further on, as whatever the first
    # exec could not do - "no sqlcmd found (container X); install mssql-tools" - which sends the
    # reader to install tools that are there.
    [ "$($DOCKER inspect -f '{{.State.Running}}' "$container" 2>/dev/null)" = "true" ] \
        || die "container '${container}' is not running - start it (docker start ${container}) and run the backup again."
    run_db()   { $DOCKER exec ${exec_user} "$container" bash -lc "$1" </dev/null; }
    run_rman() { $DOCKER exec -i ${exec_user} "$container" bash -lc "$1"; }
    where="container ${container}"
else
    # `bash -l` in both paths, for the reason the container path needs it: the login profile is what
    # sets ORACLE_HOME and puts rman on the PATH. A host install has the same profile and the same
    # need, so running without -l would fail to find rman on a machine that has it.
    if [ -n "$oracle_os_user" ] && [ "$(id -un 2>/dev/null)" != "$oracle_os_user" ]; then
        id "$oracle_os_user" >/dev/null 2>&1 \
            || die "ORACLE_OS_USER '${oracle_os_user}' does not exist on this host."
        command -v su >/dev/null 2>&1 || die "su is not available, so this cannot drop to '${oracle_os_user}'."
        run_db()   { su -s /bin/bash "$oracle_os_user" -c "bash -lc \"$1\"" </dev/null; }
        run_rman() { su -s /bin/bash "$oracle_os_user" -c "bash -lc \"$1\""; }
        where="host as ${oracle_os_user} via su"
    else
        run_db()   { bash -lc "$1" </dev/null; }
        run_rman() { bash -lc "$1"; }
        where="host as $(id -un 2>/dev/null)"
    fi
    # Checked through the same shell the work runs in: `rman` is usually not on the caller's PATH
    # and is put there by the profile, so testing it from here would refuse a host that is fine.
    run_db "${home_export}command -v rman >/dev/null 2>&1" \
        || die "rman is not on PATH for this user's login shell and DOCKER_CONTAINER is not set, so there is no way to reach a database. Set DOCKER_CONTAINER for a containerised database, or set ORACLE_OS_USER to an account whose profile provides rman."
fi
printf 'reaching the database: %s\n' "$where"

# No -i, and stdin closed: this script is fed to `bash -s` over SSH, so a `docker exec -i`
# without its own input would read the *rest of this file* as the container's stdin and the
# shell would silently run out of script (exit 0, no output, nothing backed up). The RMAN call
# below may use -i because its stdin is the pipe from printf, not the script.
# Root where the database runs, for the one thing its own user cannot do: take over a backup
# folder someone else made (see "writable by the database user" below). On a host it never
# prompts - a sudo that wants a password fails, and the folder is named.
if [ -n "$container" ]; then
    run_root() { $DOCKER exec -u 0 "$container" bash -lc "$1" </dev/null; }
else
    run_root() { sudo -n bash -lc "$1" </dev/null; }
fi

# Writable by the database user, not only by whoever made the folder above it. A lab's bind mount
# belongs to the SSH user, and every backup into it once failed "mkdir: Permission denied" until
# the folder was handed over by hand. Made as root where the database runs and given to the user
# it runs as (numeric ids: the su path cannot carry quotes) - the whole folder, because what is
# checked is the folder this job writes, which may sit one level below it.
if ! run_db "mkdir -p '${backup_dir}' && test -w '${backup_dir}'" 2>/dev/null; then
    engine_uid="$(run_db 'id -u' 2>/dev/null)"; engine_gid="$(run_db 'id -g' 2>/dev/null)"
    [ -n "$engine_uid" ] && run_root "mkdir -p '${backup_dir}' && chown -R ${engine_uid}:${engine_gid} '${backup_dir}'" >/dev/null 2>&1
fi

run_db "mkdir -p '${backup_dir}'" </dev/null \
    || die "could not create BACKUP_DIR '${backup_dir}' (${where})."

printf 'container=%s backup_dir=%s retention_days=%s\n' "$container" "$backup_dir" "$retention_days"

# Backup encryption. RMAN password-based encryption (`IDENTIFIED BY ... ONLY`) works on
# Oracle Free — verified on 23.26.2 — and needs no wallet, so the passphrase alone restores
# the set anywhere. Absent $BACKUP_ENCRYPTION_PASSWORD the backups stay unencrypted, which is
# the previous behaviour: turning encryption on silently would produce backups nobody can
# restore once the passphrase is lost.
enc_password="${BACKUP_ENCRYPTION_PASSWORD:-}"
enc_line=""
if [ -n "$enc_password" ]; then
    case "$enc_password" in
        *"'"*) die "BACKUP_ENCRYPTION_PASSWORD must not contain a single quote (it is passed to RMAN quoted)." ;;
    esac
    enc_line="SET ENCRYPTION ON IDENTIFIED BY '${enc_password}' ONLY;"
fi

# Both of these are PERSISTENT: RMAN keeps them in the controlfile, and they apply to every tool
# that connects afterwards, not just to this run. `SHOW ALL` first so the values as they were are in
# the output, and RMAN_CONFIGURE=skip for a database whose configuration is somebody else to set.
#
# The DELETE of archived logs below names an age, and RMAN keeps a log that the ARCHIVELOG DELETION
# POLICY says is not yet safe to remove. Under a permissive policy - `TO NONE` is the default on a fresh
# database, and what `skip` may find - an age alone would remove logs that were never backed up, and the
# recovery window would have a hole in it that nothing reports. So the DELETE itself asks for a log that
# is backed up (2.10): whatever the policy, a log that has not been backed up stays.
if [ "$rman_configure" = "apply" ]; then
    configure_lines="CONFIGURE CONTROLFILE AUTOBACKUP ON;
CONFIGURE ARCHIVELOG DELETION POLICY TO BACKED UP 1 TIMES TO DISK;"
else
    configure_lines="# RMAN_CONFIGURE=skip: the deletes below obey the deletion policy this database
# already has, and an archivelog that has not been backed up stays whatever it says."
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

# --- Each piece's SCNs, read where RMAN ran (2.2) ------------------------------------
# `/ as sysdba` is the root of a CDB, which sees every container's backup sets. Read afterwards over
# the inventory's service (a PDB, FREEPDB1 on the lab), V$BACKUP_DATAFILE held only that PDB's
# datafiles: of a level 0's three pieces only the PDB's got a checkpoint, and CDB$ROOT's and
# PDB$SEED's none. One row per piece of this run: handle|checkpoint|incremental| datafile
# resetlogs|first|next|redo threads|redo resetlogs|thread|first sequence|last sequence -
# lib.chain_coordinates.source_sql's columns, its rule in chain_of. The sequences are what joins one
# archived log to the next in its thread: an SCN may jump between two logs, which Oracle allows.
read_scns() {
    printf '%s\n' 'set heading off feedback off pagesize 0 linesize 32767 trimspool on tab off' \
        "select p.handle||'|'||(select to_char(min(x.checkpoint_change#)) from v\$backup_datafile x where x.set_stamp = p.set_stamp and x.set_count = p.set_count and x.file# > 0 and x.file# not in (select d.file# from v\$datafile d where d.enabled = 'READ ONLY' or d.con_id = 2))||'|'||(select to_char(min(x.incremental_change#)) from v\$backup_datafile x where x.set_stamp = p.set_stamp and x.set_count = p.set_count and x.file# > 0 and x.file# not in (select d.file# from v\$datafile d where d.enabled = 'READ ONLY' or d.con_id = 2) and x.incremental_level = 1 and x.incremental_change# > x.creation_change#)||'|'||(select to_char(max(x.resetlogs_change#)) from v\$backup_datafile x where x.set_stamp = p.set_stamp and x.set_count = p.set_count and x.file# > 0 and x.file# not in (select d.file# from v\$datafile d where d.enabled = 'READ ONLY' or d.con_id = 2))||'|'||(select to_char(min(x.first_change#)) from v\$backup_redolog x where x.set_stamp = p.set_stamp and x.set_count = p.set_count)||'|'||(select to_char(max(x.next_change#)) from v\$backup_redolog x where x.set_stamp = p.set_stamp and x.set_count = p.set_count)||'|'||(select to_char(count(distinct x.thread#)) from v\$backup_redolog x where x.set_stamp = p.set_stamp and x.set_count = p.set_count)||'|'||(select to_char(max(x.resetlogs_change#)) from v\$backup_redolog x where x.set_stamp = p.set_stamp and x.set_count = p.set_count)||'|'||(select to_char(min(x.thread#)) from v\$backup_redolog x where x.set_stamp = p.set_stamp and x.set_count = p.set_count)||'|'||(select to_char(min(x.sequence#)) from v\$backup_redolog x where x.set_stamp = p.set_stamp and x.set_count = p.set_count)||'|'||(select to_char(max(x.sequence#)) from v\$backup_redolog x where x.set_stamp = p.set_stamp and x.set_count = p.set_count) from v\$backup_piece p where p.completion_time >= sysdate - $1/86400;" \
        'exit;' \
        | run_rman "${sid_export}sqlplus -s / as sysdba" 2>/dev/null | tr -d '\r' | grep -F '|' || true
}

# A datafile that is read only - PDB$SEED (con_id 2), a READ ONLY tablespace - is left out of a set's
# checkpoint (2.2): its checkpoint stays where it went read only, recovery applies no redo to it, and one
# seed (SCN 2084622, beside 4406371) put the level 0's roll-forward point where no log is. The receipt's
# chain (output_receipt_chain: lib.chain_coordinates.COLUMNS, digits as text) for piece $1 from read_scns'
# rows in $2: a datafile set by its checkpoint, an archivelog set of one redo thread by its range, its thread
# and its first and last sequence; null for a controlfile or SPFILE piece, or a RAC set of two threads.
chain_of() {
    printf '%s\n' "$2" | awk -F'|' -v h="$1" '
        function v(x) { return x == "" ? "null" : "\"" x "\"" }
        $1 == h && $2 != "" { printf "{\"chain_checkpoint\":%s,\"chain_diff_base\":%s,\"chain_timeline\":%s}", v($2), v($3), v($4); done = 1; exit }
        $1 == h && $7 == "1" && $5 != "" && $6 != "" { printf "{\"chain_first\":%s,\"chain_last\":%s,\"chain_base\":%s,\"chain_timeline\":%s,\"chain_sequence_first\":%s,\"chain_sequence_last\":%s}", v($5), v($6), v($9), v($8), v($10), v($11); done = 1; exit }
        $1 == h { exit }
        END { if (!done) printf "null" }'
}

# --- The receipt (0.34.0): one backup_file line per backup piece this run wrote -----------------
# RMAN names every piece it writes - `piece handle=<file> tag=<TAG>` - and the tag says what it is.
# RMAN then validates the backup sets of those pieces (VALIDATE BACKUPSET reads every block of
# every piece, the RMAN analogue of SQL Server's RESTORE VERIFYONLY), and each piece is hashed
# where it lies. A validation that fails fails the run: the pieces are on disk and unusable.
emit_pieces() {
    # Only what THIS run wrote (a lab drill): a DELETE prints `backup piece handle=<file>
    # RECID=...` for every piece it removes - read as written, a removed piece was catalogued as
    # this run's.
    pieces="$(printf '%s\n' "$1" | grep -v 'RECID=' | sed -n 's/.*piece handle=\([^ ]*\).*/\1/p' | sort -u)"
    [ -n "$pieces" ] || return 0
    elapsed=$(( $(date +%s) - run_started + 60 ))
    # The sets of this run's own pieces, by their names (2.10). RMAN's list by time holds what another job wrote meanwhile too, and a
    # piece of that may be gone already - copied away and removed here - which failed a level 0 whose own pieces were all good.
    keys="$({ printf '%s\n' "$pieces" | sed 's/^/MINE|/'
        printf '%s\n' 'set heading off feedback off pagesize 0 linesize 2000 trimspool on tab off' \
            "select 'SET|'||p.handle||'|'||s.recid from v\$backup_set s, v\$backup_piece p where p.set_stamp = s.set_stamp and p.set_count = s.set_count and p.status <> 'D' and s.completion_time > sysdate - ${elapsed}/86400;" \
            'exit;' | run_rman "${sid_export}sqlplus -s / as sysdba" 2>/dev/null | tr -d '\r'; } \
        | awk -F'|' '$1 == "MINE" { mine[$2] = 1; next } $1 == "SET" && ($2 in mine) && $3 ~ /^[0-9]+$/ { print $3 }' \
        | sort -un | tr '\n' ',' | sed 's/,$//')"
    verify=not_run
    verify_note="no backup set of this run found to validate"
    if [ -n "$keys" ]; then
        val_out="$(printf 'VALIDATE BACKUPSET %s;\nEXIT;\n' "$keys" \
            | run_rman "${sid_export}rman target / log /dev/stdout 2>&1")"
        if printf '%s\n' "$val_out" | grep -qE 'RMAN-00569|RMAN-0600|ORA-19'; then
            verify=failed
            verify_note="VALIDATE BACKUPSET ${keys} reported errors"
            printf '%s\n' "$val_out" >&2
        else
            verify=passed
            verify_note="VALIDATE BACKUPSET ${keys}"
        fi
    fi
    # Its window is measured now, not with `elapsed` above: VALIDATE ran in between, and on one level
    # 0 it took 3.5 minutes - the window slid past the first piece, done 2 minutes in, and that PDB's
    # 1.1 GB set was catalogued with no checkpoint (2.2).
    scns="$(read_scns "$(( $(date +%s) - run_started + 60 ))")"
    for piece in $pieces; do
        tag="$(printf '%s\n' "$1" | grep -F "piece handle=${piece}" | sed -n 's/.* tag=\([^ ]*\).*/\1/p' | head -1)"
        case "$tag" in
            DBOPS_L0) ptype=RMAN_L0 ;;
            DBOPS_L1) ptype=RMAN_L1 ;;
            DBOPS_ARCH) ptype=ARCHIVELOG ;;
            DBOPS_SPFILE) ptype=SPFILE ;;
            *) ptype=CONTROLFILE ;;   # DBOPS_CTL and the controlfile autobackup
        esac
        p_size="$(run_db "stat -c %s '${piece}'" 2>/dev/null | tr -d '[:space:]')"
        p_sha="$(run_db "sha256sum '${piece}'" 2>/dev/null | cut -d' ' -f1 | tr -d '[:space:]')"
        [ "${#p_sha}" -eq 64 ] || { printf 'warning: could not hash %s\n' "$piece" >&2; p_sha=""; }
        # Encrypted exactly when this run SET ENCRYPTION ON - when a passphrase was given.
        p_encrypted=no
        [ -n "$enc_line" ] && p_encrypted=yes
        printf '{"backup_file":{"db":%s,"type":%s,"size":%s,"sha256":%s,"verify":%s,"encrypted":%s,"start":%s,"note":%s,"chain":%s,"host_path":%s,"container":%s,"path":%s}}\n' \
            "$(json_text "${oracle_sid:-database}")" "$(json_text "$ptype")" "$(json_int "${p_size:-}")" "$(json_text "$p_sha")" \
            "$(json_text "$verify")" "$(json_bool "$p_encrypted")" "$(json_text "$run_started_utc")" "$(json_text "$verify_note")" \
            "$(chain_of "$piece" "$scns")" "$(json_text "$(host_path_of "$piece")")" "$(json_text "$container")" "$(json_text "$piece")"
    done
    [ "$verify" = "failed" ] && die "RMAN VALIDATE found a backup set of this run unusable."
    return 0
}

RMAN_IN="$(cat <<RMANEOF
${enc_line}
SHOW ALL;
${configure_lines}
${compression_line}
RUN {
  ALLOCATE CHANNEL c1 DEVICE TYPE DISK FORMAT '${backup_dir}/arch_%d_%T_%U.bkp';
  BACKUP ${as_backupset}FILESPERSET 1 ARCHIVELOG ALL NOT BACKED UP 1 TIMES TAG 'DBOPS_ARCH';
  BACKUP CURRENT CONTROLFILE TAG 'DBOPS_CTL' FORMAT '${backup_dir}/ctl_%d_%T_%U.bkp';
  BACKUP SPFILE TAG 'DBOPS_SPFILE' FORMAT '${backup_dir}/spfile_%d_%T_%U.bkp';
  RELEASE CHANNEL c1;
}
CROSSCHECK ARCHIVELOG ALL;
DELETE NOPROMPT EXPIRED ARCHIVELOG ALL;
DELETE NOPROMPT ARCHIVELOG ALL BACKED UP 1 TIMES TO DEVICE TYPE DISK COMPLETED BEFORE 'SYSDATE-${log_age}';
EXIT;
RMANEOF
)"

# Exported inside the container rather than passed with `docker exec -e`: the call runs under
# `bash -l`, and a login profile that sets ORACLE_SID would overwrite an -e. After the profile is
# the only placement that wins, and unset leaves the profile's own choice alone.
sid_export="${home_export}"
[ -n "$oracle_sid" ] && sid_export="${home_export}export ORACLE_SID='${oracle_sid}'; "
printf 'oracle_sid=%s rman_configure=%s rman_compression=%s\n' "${oracle_sid:-<profile default>}" "$rman_configure" "$rman_compression"

# The SID is the entry's own (0.40.0): stated, and held to the instance that answers - v$instance asked
# through the login RMAN uses. A run without one used to back up whatever the profile exported and name
# the database "database".
instance_said="$(printf 'set heading off feedback off pagesize 0\nselect instance_name from v$instance;\nexit;\n' \
    | run_rman "${sid_export}sqlplus -s / as sysdba" 2>&1 | tr -d '\r')"
# An instance that is down or not open answers no name but an error (2.2): its whole output - the echoed
# SELECT, "ERROR at line 1", ORA-01034 - was squeezed into one word and said as "ORACLE_SID ... is not the
# instance that answers here", a wrong SID, while the server was rebooting.
oracle_error="$(printf '%s\n' "$instance_said" | grep -Eo '(ORA|SP2)-[0-9]+:.*' | head -n 1)"
if [ -n "$oracle_error" ]; then
    die "the instance ${oracle_sid} did not answer - it is down or not open: ${oracle_error}"
fi
answered="$(printf '%s' "$instance_said" | tr -d '[:space:]')"
# No name and no error either: a host that is going down, or too busy to start sqlplus. Nothing answered, so no
# SID is wrong.
if [ -z "$answered" ]; then
    die "the instance ${oracle_sid} did not answer: sqlplus gave neither its name nor an error - the host may be down, starting or overloaded"
fi
if [ "$(printf '%s' "$answered" | tr '[:lower:]' '[:upper:]')" != "$(printf '%s' "$oracle_sid" | tr '[:lower:]' '[:upper:]')" ]; then
    die "ORACLE_SID ${oracle_sid} is not the instance that answers here: v\$instance says '${answered}'."
fi

# What a standby still needs is kept by the database's ARCHIVELOG DELETION POLICY (APPLIED ON ALL STANDBY), and apply would replace it.
if [ "$rman_configure" = "apply" ]; then
    deletion_policy="$(printf '%s\n' 'set heading off feedback off pagesize 0 linesize 400' \
        "select value from v\$rman_configuration where name = 'ARCHIVELOG DELETION POLICY';" 'exit;' \
        | run_rman "${sid_export}sqlplus -s / as sysdba" 2>/dev/null | tr -d '\r')"
    case "$deletion_policy" in
        *STANDBY*) die "the archivelog deletion policy of ${oracle_sid} keeps logs for a standby (${deletion_policy}), and oracle_rman_configure apply would replace it: an archived log could go before the standby has it. State skip on this entry. Nothing was backed up." ;;
    esac
fi

rman_out="$(printf '%s\n' "$RMAN_IN" | run_rman "${sid_export}rman target / log /dev/stdout 2>&1")"
rman_rc=$?

printf '%s\n' "$rman_out"

# RMAN's own verdict first (2.2). A quiet interval with no new archived log used to be read off the text
# before it - "no archived logs to backup" printed the ok receipt and left - so a controlfile or SPFILE
# backup of the same RUN block that failed still read as done, and the pieces it did write were never
# catalogued. No new log is only a note now, and only on a run RMAN itself says went through.
if [ "$rman_rc" -ne 0 ] || printf '%s\n' "$rman_out" | grep -qE 'RMAN-00569|RMAN-03009|ORA-19809|ORA-00257'; then
    # Why, in RMAN's own words: the first errors of its first error stack. "RMAN failed" alone sent its reader to the
    # server for what was already in the run's output.
    rman_stack="$(printf '%s\n' "$rman_out" | tr -d '\r' | sed -n '/RMAN-00569/,$p')"
    rman_error="$(printf '%s\n' "${rman_stack:-$rman_out}" | grep -E '^(RMAN|ORA)-[0-9]+:' | grep -vE '^RMAN-005(69|71):' \
        | sed 's/[[:space:]]*$//' | head -n 3 | tr '\n' ' ' | sed 's/ $//')"
    rman_why="RMAN failed: ${rman_error:-it named no error, and ended with ${rman_rc}}"
    printf '{"result":{"status":"error","reason":%s,"rman_rc":%s}}\n' "$(json_text "$rman_why")" "$(json_int "$rman_rc")" >&2
    exit 1
fi

emit_pieces "$rman_out"

# --- What this tool wrote, told from what others did (2.10) --------------------------------------
# RMAN knows every backup of the database, whoever took it, and its deletes went by age or by its policy over all of them: the first run
# on a database that another job backed up removed that job's backups past the window. So the sets are picked here - by the tags this
# tool gives (DBOPS_...), and the controlfile's autobackup by the folder and name it is written under - and removed by their numbers.
own_set_keys() {  # $1: a condition more, on the set s or its piece p
    printf '%s\n' 'set heading off feedback off pagesize 0 linesize 200 trimspool on tab off' \
        "select distinct 'OWN '||s.recid from v\$backup_set s, v\$backup_piece p where p.set_stamp = s.set_stamp and p.set_count = s.set_count and p.status <> 'D' and (substr(p.tag, 1, 6) = 'DBOPS_' or instr(p.handle, '${backup_dir}/autobackup_') = 1) and ($1);" \
        'exit;' | run_rman "${sid_export}sqlplus -s / as sysdba" 2>/dev/null | tr -d '\r' | awk '$1 == "OWN" && $2 ~ /^[0-9]+$/ {print $2}' | sort -un
}
# "$1 1,2,3;" for the numbers on stdin, a hundred a command: nothing for none.
by_number() {
    awk -v what="$1" '{ line = line (line == "" ? "" : ",") $1; if (++n % 100 == 0) { print what " " line ";"; line = "" } } END { if (line != "") print what " " line ";" }'
}
# Never the backup's verdict: it is taken and good, and what could not be removed is removed by the next run.
remove_own() {  # $1: what it is, for the log; the RMAN commands on stdin
    local commands out
    commands="$(cat)"
    [ -n "$commands" ] || { printf 'retention: %s: nothing\n' "$1"; return 0; }
    out="$(printf '%s\nEXIT;\n' "$commands" | run_rman "${sid_export}rman target / log /dev/stdout 2>&1")" \
        || printf 'warning: %s: RMAN exited non-zero\n' "$1" >&2
    printf 'retention: %s\n%s\n' "$1" "$out"
    if printf '%s\n' "$out" | grep -qE 'RMAN-00569'; then printf 'warning: %s: RMAN reported an error\n' "$1" >&2; fi
}
# The sets whose numbers are on stdin, looked at first: one whose piece is gone from the disk is then a record to remove, not an error.
remove_sets() {  # $1: what they are, for the log
    local keys
    keys="$(cat)"
    [ -z "$keys" ] || { printf '%s\n' "$keys" | by_number 'CROSSCHECK BACKUPSET'; printf '%s\n' "$keys" | by_number 'DELETE NOPROMPT BACKUPSET'; } \
        | remove_own "$1"
    [ -n "$keys" ] || printf 'retention: %s: nothing\n' "$1"
}

# The archived-log backups past the recovery window, in days: never ahead of the level 0 that makes them unnecessary.
own_set_keys "p.tag = 'DBOPS_ARCH' and s.completion_time < sysdate - ${retention_days}" \
    | remove_sets "archived-log backups past ${retention_days} days"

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
run_db "chmod -R ${read_modes} '${backup_dir}'" </dev/null \
    || printf 'warning: could not set who may read %s\n' "$backup_dir" >&2
if [ -z "$container" ] && [ "$readable_by" != everyone ] \
        && [ -n "$(find "$backup_dir" ! -readable -print -quit 2>/dev/null)" ]; then
    printf 'warning: %s, the login that copies from here, cannot read all of %s: state group or everyone in backup_files_readable_by\n' \
        "$(id -un 2>/dev/null)" "$backup_dir" >&2
fi

printf '{"result":{"status":"ok","retention_days":%s}}\n' "$(json_int "$retention_days")"
