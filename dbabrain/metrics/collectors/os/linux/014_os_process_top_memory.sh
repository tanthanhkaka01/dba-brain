#!/bin/bash
# OS_PROCESS_TOP_MEMORY (Linux): the top OS_TOP_N (5) process names by resident memory, WARNING when
# one name holds OS_PROCESS_MEMORY_WARN_PERCENT (60) of RAM - except a database engine's process
# (OS_DB_PROCESS_NAMES, * patterns), which holds most of a dedicated host's memory by design: its
# row is LOGGING (2.1.0; audit 20261211 Windows (d) 5 - no source grades a per-process share, and
# sqlservr above 60 % is a healthy SQL Server host).
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
top_n=${OS_TOP_N:-5}
warn_percent=${OS_PROCESS_MEMORY_WARN_PERCENT:-60}
db_names=${OS_DB_PROCESS_NAMES:-sqlservr,oracle,ora_*,postgres,postmaster,mysqld,mariadbd}
is_db() {
  local pattern
  IFS=',' read -r -a patterns <<< "$db_names"
  for pattern in "${patterns[@]}"; do
    pattern=$(printf '%s' "$pattern" | xargs)
    [ -n "$pattern" ] || continue
    # shellcheck disable=SC2254 - the pattern is a glob on purpose
    case "$1" in $pattern) return 0 ;; esac
  done
  return 1
}
printf '['
first=1
# Group by command name: an application running many worker processes is one line, not N
# lines each below the reporting threshold. rss is KB.
while read -r comm rss_kb mem_pct count; do
  [ -n "$comm" ] || continue
  memory_mb=$(awk -v kb="$rss_kb" 'BEGIN { printf "%.2f", kb/1024 }')
  status=$(awk -v v="$mem_pct" -v w="$warn_percent" 'BEGIN { if (v>=w) print "WARNING"; else print "OK" }')
  note=""
  if [ "$status" != OK ] && is_db "$comm"; then
    note=", graded=LOGGING not $status (a database engine holds memory by design; OS_MEMORY_PRESSURE grades a shortage)"
    status=LOGGING
  fi
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"MB","status":"%s","message":"%s"}' \
    "$(json_escape "$comm")" "$(json_escape "$memory_mb")" "$status" \
    "$(json_escape "process=$comm, memory_mb=$memory_mb, memory_percent=$mem_pct, process_count=$count$note")"
done < <(ps -eo comm=,rss=,%mem= 2>/dev/null |
  awk '{rss[$1]+=$2; pct[$1]+=$3; n[$1]+=1} END {for (c in rss) printf "%s %d %.2f %d\n", c, rss[c], pct[c], n[c]}' |
  sort -k2 -nr | head -n "$top_n")
if [ "$first" -eq 1 ]; then
  printf '{"metric_item":"top_memory","metric_value":"0","metric_unit":"MB","status":"OK","message":"No process was returned."}'
fi
printf ']\n'
