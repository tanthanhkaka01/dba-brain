#!/bin/bash
# Stop one running backup on this Linux host (0.34.0) - common.cli backup-stop runs it.
#
# Order matters. On a production SQL Server the engine session doing the backup was killed first; the script
# driving it reconnected a second later and backed up the next database, 548 GB, for another hour. So:
#   1. the run's own process tree on this host - the backup script, under the pid it wrote to
#      ${TMPDIR:-/tmp}/dbabrain_runs/<tag>.pid - so nothing is left to start the next database;
#   2. then, for SQL Server, every session the run opened: its sqlcmd named each one
#      host_name = dbabrain:<tag>, so a native job's backup on the same instance is never touched;
#   3. then what is left, said.
#
# A pid is ended only when that process started before the pid file was written: a file left behind
# by a run that died must not end whatever process has that number now.
#
# Env: DBABRAIN_RUN_TAG (required), DB_TYPE, and for sqlserver DOCKER_CONTAINER (optional),
# MSSQL_USER, MSSQL_PASSWORD - the run's own login.
# Prints one {"stop_step": ...} JSON line per step (output_receipt_stop_step), then {"result": {"status": "ok"}}
# - STOP<TAB>key=value lines and RESULT=ok until 2.2. A refusal is a JSON error result on stderr.

set -u

# Compact JSON, one object per line (2.2; dbabrain.lib.script_receipt): a text quoted and escaped, a
# whole number or null, true / false / null.
json_text() {
    local s="$1"
    s="${s//\\/\\\\}"; s="${s//\"/\\\"}"; s="${s//$'\t'/\\t}"; s="${s//$'\r'/}"; s="${s//$'\n'/\\n}"
    printf '"%s"' "$s"
}
json_int() { case "$1" in ''|*[!0-9]*) printf 'null' ;; *) printf '%s' "$1" | sed 's/^0*\([0-9]\)/\1/' ;; esac; }
json_bool() { case "$1" in yes|true) printf 'true' ;; no|false) printf 'false' ;; *) printf 'null' ;; esac; }

die() { printf '{"result":{"status":"error","reason":%s}}\n' "$(json_text "$1")" >&2; exit 2; }

# One step of the stop: its name, then pid / found / alive (a process step) or session_id / database (a
# session step); what does not apply is null.
process_step() {
    printf '{"stop_step":{"step":%s,"pid":%s,"found":%s,"alive":%s,"session_id":null,"database":null}}\n' \
        "$(json_text "$1")" "$(json_int "$2")" "$(json_bool "$3")" "$(json_bool "$4")"
}
session_step() {
    printf '{"stop_step":{"step":%s,"pid":null,"found":null,"alive":null,"session_id":%s,"database":%s}}\n' \
        "$(json_text "$1")" "$(json_int "$2")" "$(json_text "$3")"
}

tag="${DBABRAIN_RUN_TAG:-}"
case "$tag" in
    ''|*[!A-Za-z0-9_.-]*) die "DBABRAIN_RUN_TAG is missing or holds a character outside A-Z a-z 0-9 _ . -" ;;
esac

# Children first, then the parent: a parent ended first would leave its children to init.
tree() {
    local child
    for child in $(pgrep -P "$1" 2>/dev/null); do tree "$child"; done
    printf '%s\n' "$1"
}

run_dir="${TMPDIR:-/tmp}/dbabrain_runs"
run_file="${run_dir}/${tag}.pid"
# A folder that is not this login's own is somebody else's word for which process to end: no pid is read out of it.
# The run's sessions are ended all the same, and the stop then says it is not whole.
foreign=""
if [ -e "$run_dir" ] || [ -L "$run_dir" ]; then
    { [ -d "$run_dir" ] && [ ! -L "$run_dir" ] && [ -O "$run_dir" ]; } || foreign=1
fi
finish() {
    [ -z "$foreign" ] || die "${run_dir} is not a folder of this login alone, so the run's own process was not looked for: end it by hand, then remove that folder."
    printf '{"result":{"status":"ok"}}\n'
    exit 0
}
if [ -z "$foreign" ] && [ -f "$run_file" ]; then
    pid="$(tr -dc '0-9' < "$run_file")"
    process_step pid_file "$pid" yes ""
    written="$(stat -c %Y "$run_file" 2>/dev/null || echo 0)"
    started=""
    if [ -n "$pid" ] && [ "$pid" != "$$" ]; then
        started="$(date -d "$(ps -o lstart= -p "$pid" 2>/dev/null)" +%s 2>/dev/null || true)"
    fi
    if [ -n "$started" ] && [ "$started" -le "$written" ]; then
        procs="$(tree "$pid")"
        for p in $procs; do
            kill -TERM "$p" 2>/dev/null && process_step process_killed "$p" "" ""
        done
        sleep 3
        for p in $procs; do
            kill -0 "$p" 2>/dev/null && kill -KILL "$p" 2>/dev/null
        done
        sleep 1
        if kill -0 "$pid" 2>/dev/null; then process_step process_checked "$pid" "" yes; else process_step process_checked "$pid" "" no; fi
    else
        # Not running, or the number belongs to another process now.
        process_step process_checked "$pid" "" no
    fi
    rm -f "$run_file"
else
    process_step pid_file "" no ""
fi

if [ "${DB_TYPE:-}" = "sqlserver" ]; then
    container="${DOCKER_CONTAINER:-}"
    mssql_user="${MSSQL_USER:-}"
    [ -n "$mssql_user" ] || die "MSSQL_USER is not set: the run's sessions cannot be asked for."
    export SQLCMDPASSWORD="${MSSQL_PASSWORD:-}"
    if [ -n "$container" ]; then
        DOCKER="docker"
        $DOCKER info >/dev/null 2>&1 || DOCKER="sudo docker"
        # A stopped container holds no session: nothing to end there, and an exec would only fail.
        if [ "$($DOCKER inspect -f '{{.State.Running}}' "$container" 2>/dev/null)" != "true" ]; then
            process_step container_checked "" "" no
            finish
        fi
        exec_here() { $DOCKER exec -i -e SQLCMDPASSWORD "$container" "$@" < /dev/null; }
        probe_here() { $DOCKER exec "$container" sh -c "$1" >/dev/null 2>&1; }
    else
        exec_here() { "$@" < /dev/null; }
        probe_here() { sh -c "$1" >/dev/null 2>&1; }
    fi
    sqlcmd_bin=""
    for candidate in /opt/mssql-tools18/bin/sqlcmd /opt/mssql-tools/bin/sqlcmd sqlcmd; do
        if probe_here "test -x '$candidate'" || probe_here "command -v $candidate"; then
            sqlcmd_bin="$candidate"; break
        fi
    done
    [ -n "$sqlcmd_bin" ] || die "no sqlcmd found to end the run's sessions."
    # The sessions, asked with sqlcmd's own exit code checked (2.2): a login that failed answered nothing,
    # the second listing came back empty, and the stop said every session was gone while they ran on. One
    # line per session, read whole: a database name may hold a space.
    rows() {
        local out rc
        out="$(exec_here "$sqlcmd_bin" -C -b -h -1 -W -S localhost -U "$mssql_user" -Q "SET NOCOUNT ON;
SELECT CAST(s.session_id AS varchar(10)) + '|' + ISNULL(DB_NAME(r.database_id), '')
FROM sys.dm_exec_sessions s LEFT JOIN sys.dm_exec_requests r ON r.session_id = s.session_id
WHERE s.host_name = 'dbabrain:${tag}' AND s.session_id <> @@SPID;" 2>&1)"
        rc=$?
        [ "$rc" -eq 0 ] || die "sqlcmd could not list the run's sessions (exit ${rc}): $(printf '%s' "$out" | tr '\n' ' ' | cut -c1-300)"
        printf '%s\n' "$out"
    }
    listed="$(rows)" || exit 2
    while IFS= read -r row; do
        spid="${row%%|*}"
        case "$spid" in ''|*[!0-9]*) continue ;; esac
        exec_here "$sqlcmd_bin" -C -b -S localhost -U "$mssql_user" -Q "KILL ${spid};" >/dev/null 2>&1 \
            && session_step session_killed "$spid" "${row#*|}"
    done <<< "$listed"
    sleep 3
    listed="$(rows)" || exit 2
    while IFS= read -r row; do
        spid="${row%%|*}"
        case "$spid" in ''|*[!0-9]*) continue ;; esac
        session_step session_left "$spid" "${row#*|}"
    done <<< "$listed"
fi

finish
