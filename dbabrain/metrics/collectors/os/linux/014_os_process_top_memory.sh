#!/bin/bash
# OS_PROCESS_TOP_MEMORY (Linux): the top OS_TOP_N (5) process names by resident memory, WARNING when
# one name holds OS_PROCESS_MEMORY_WARN_PERCENT (60) of RAM - except a database engine's process
# (OS_DB_PROCESS_NAMES, * patterns), which holds most of a dedicated host's memory by design: its
# row is LOGGING (2.1.0 - no source grades a per-process share, and sqlservr above 60 % is a healthy
# SQL Server host).
#
# Memory that processes share is counted once a name (2.10.0): their resident sizes added up count it once a process, and a
# PostgreSQL with 8 GB of shared buffers and 19 processes read as 65 GB, 208 % of a host of 31. /proc/<pid>/status tells the
# parts apart, to any login: what is a process's own is added up, and of what is shared the largest one process has is taken.
# So the figure may be a little less than the truth, never a multiple of it. The exact one (Pss) is not read: it takes root,
# and makes the kernel walk every page of a large database while it holds the process's memory map. A kernel before 4.5 does
# not tell the parts: then the sum is given as such, without a percentage and without a grade.
# OS_PROC_ROOT stands for /proc in the tests; nothing sets it on a host.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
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
# lines each below the reporting threshold. Sizes are KB.
total_kb=$(awk '$1 == "MemTotal:" { print $2; exit }' "$proc/meminfo" 2>/dev/null)
while IFS=$'\t' read -r name kb own_kb shared_kb count parted; do
  [ -n "$name" ] || continue
  memory_mb=$(awk -v kb="$kb" 'BEGIN { printf "%.2f", kb/1024 }')
  if [ "$parted" = no ]; then
    status=LOGGING
    said="process=$name, memory_mb=$memory_mb, process_count=$count, note=this kernel does not tell shared memory apart, so it is counted once a process and no percentage is given"
  else
    mem_pct=$(awk -v kb="$kb" -v all="${total_kb:-0}" 'BEGIN { printf "%.2f", (all > 0 ? kb * 100 / all : 0) }')
    status=$(awk -v v="$mem_pct" -v w="$warn_percent" 'BEGIN { if (v>=w) print "WARNING"; else print "OK" }')
    note=""
    if [ "$status" != OK ] && is_db "$name"; then
      note=", graded=LOGGING not $status (a database engine holds memory by design; OS_MEMORY_PRESSURE grades a shortage)"
      status=LOGGING
    fi
    said="process=$name, memory_mb=$memory_mb, memory_percent=$mem_pct, process_count=$count, own_mb=$(awk -v kb="$own_kb" 'BEGIN { printf "%.2f", kb/1024 }'), shared_mb=$(awk -v kb="$shared_kb" 'BEGIN { printf "%.2f", kb/1024 }') counted once$note"
  fi
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"MB","status":"%s","message":"%s"}' \
    "$(json_escape "$name")" "$(json_escape "$memory_mb")" "$status" "$(json_escape "$said")"
done < <(cat "$proc"/[0-9]*/status 2>/dev/null | awk '
  function close_one() { if (name != "" && rss > 0) { n[name]++; all[name] += rss
      if (parts) { own[name] += anon; if (file > files[name]) files[name] = file; if (shm > shms[name]) shms[name] = shm } else whole[name] = 1 }
    name = ""; rss = anon = file = shm = parts = 0 }
  $1 == "Name:" { close_one(); name = $0; sub(/^Name:[ \t]*/, "", name) }
  $1 == "VmRSS:" { rss = $2 } $1 == "RssAnon:" { anon = $2; parts = 1 } $1 == "RssFile:" { file = $2 } $1 == "RssShmem:" { shm = $2 }
  END { close_one()
    for (k in n) if (k in whole) printf "%s\t%.0f\t0\t0\t%d\tno\n", k, all[k], n[k]
      else printf "%s\t%.0f\t%.0f\t%.0f\t%d\tyes\n", k, own[k] + files[k] + shms[k], own[k], files[k] + shms[k], n[k] }' |
  sort -t "$(printf '\t')" -k2,2nr | head -n "$top_n")
if [ "$first" -eq 1 ]; then
  printf '{"metric_item":"top_memory","metric_value":"0","metric_unit":"MB","status":"OK","message":"No process was returned."}'
fi
printf ']\n'
