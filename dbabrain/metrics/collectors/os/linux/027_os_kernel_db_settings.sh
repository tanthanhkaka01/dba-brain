#!/bin/bash
# OS_KERNEL_DB_SETTINGS (Linux): the kernel memory settings every database vendor's Linux checklist
# reads - Oracle's preinstall and MOS notes, PostgreSQL's "Managing Kernel Resources", the SQL Server
# on Linux guide. Each one wrong costs a database stalls or the OOM killer, with no error of its own;
# dbabrain read none of them.
#
# Graded:
# - transparent_hugepage enabled = always: WARNING. khugepaged and direct compaction stall the
#   database's threads for milliseconds to seconds; Oracle (MOS 1557478.1; madvise from UEK7 / 23ai)
#   and every in-memory store say never (or madvise, Ubuntu's default). defrag = always: the same
#   stalls on every allocation, WARNING (the kernel's own documentation).
# - On a host that runs SQL Server (2.1.0, audit 20261211 Linux 4.5) the advice is Microsoft's, which
#   is the opposite: leave THP enabled - the mssql TuneD profile sets always, madvise for several
#   instances on one host. There `always` and `madvise` are OK and `never` is reported LOGGING (not
#   graded: whether to follow the profile is the operator's call). Also there: vm.max_map_count below
#   OS_MAX_MAP_COUNT_MIN (262144, Microsoft's floor; the profile sets 1600000) WARNING, and
#   kernel.numa_balancing = 1 on a host of more than one NUMA node WARNING (the profile sets 0).
#   SQL Server is known from OS_THP_ADVICE (sqlserver / default, set on the target to decide it),
#   else the target (DBABRAIN_DB_TYPE), else a sqlservr process on the host - read, never assumed.
# - vm.overcommit_memory = 1: WARNING. The kernel never refuses memory, so it is the OOM killer that
#   answers a shortage - PostgreSQL's postmaster killed takes every session with it (its docs: 2).
# - vm.zone_reclaim_mode not 0: WARNING. On a NUMA host the kernel reclaims a node's page cache
#   rather than use another node's memory: the database's cache read from disk again, stalls.
# - huge pages reserved and none taken (HugePages_Total > 0, all free, none reserved): WARNING. The
#   memory is held for an Oracle SGA that started without it (memlock limit, use_large_pages) - lost
#   to everything else, while the SGA pays for small pages.
# Reported, not graded: vm.swappiness, vm.dirty_ratio, vm.dirty_background_ratio - each vendor
# advises its own value, and the kernel's defaults would read WARNING on every host.
# OS_PROC_ROOT and OS_SYS_ROOT replace /proc and /sys in the tests; nothing sets them on a host.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
sys=${OS_SYS_ROOT:-/sys}

first=1
row() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$3" "$4" "$(json_escape "$5")"
}
# The word the kernel brackets: "always [madvise] never" -> madvise.
chosen() { sed -n 's/.*\[\([a-z+_]*\)\].*/\1/p' "$1" 2>/dev/null | head -1; }
value() { tr -d ' \r\n' < "$1" 2>/dev/null; }
meminfo() { awk -v k="$1:" '$1 == k { print $2; exit }' "$proc/meminfo" 2>/dev/null; }

advice=${OS_THP_ADVICE:-}
if [ -z "$advice" ]; then
  if [ "${DBABRAIN_DB_TYPE:-}" = sqlserver ]; then advice=sqlserver; why_advice="the target is SQL Server"
  elif grep -qsx sqlservr "$proc"/[0-9]*/comm 2>/dev/null; then advice=sqlserver; why_advice="a sqlservr process runs here"
  else advice=default; why_advice="no SQL Server on this host"
  fi
else
  why_advice="OS_THP_ADVICE"
fi
max_map_min=${OS_MAX_MAP_COUNT_MIN:-262144}

printf '['
thp="$sys/kernel/mm/transparent_hugepage"
[ -d "$thp" ] || thp="$sys/kernel/mm/redhat_transparent_hugepage"     # RHEL 6
if [ -r "$thp/enabled" ]; then
  enabled=$(chosen "$thp/enabled")
  if [ "$advice" = sqlserver ]; then
    status=OK; [ "$enabled" = never ] && status=LOGGING
    right="always or madvise - Microsoft's mssql profile sets always ($why_advice)"
  else
    status=OK; [ "$enabled" = always ] && status=WARNING
    right="never or madvise ($why_advice)"
  fi
  row transparent_hugepage "$enabled" setting "$status" "transparent_hugepage/enabled=$enabled (choices: $(tr -d '\r\n' < "$thp/enabled")), right: $right"
  defrag=$(chosen "$thp/defrag")
  if [ -n "$defrag" ]; then
    status=OK; [ "$defrag" = always ] && status=WARNING
    row transparent_hugepage_defrag "$defrag" setting "$status" "transparent_hugepage/defrag=$defrag (choices: $(tr -d '\r\n' < "$thp/defrag")), right: anything but always"
  fi
else
  row transparent_hugepage n/a setting OK "This kernel has no transparent huge pages ($thp)."
fi

overcommit=$(value "$proc/sys/vm/overcommit_memory")
if [ -n "$overcommit" ]; then
  status=OK; [ "$overcommit" = 1 ] && status=WARNING
  row overcommit_memory "$overcommit" setting "$status" "vm.overcommit_memory=$overcommit, vm.overcommit_ratio=$(value "$proc/sys/vm/overcommit_ratio"), 0 heuristic / 1 never refuse (the OOM killer answers) / 2 strict"
fi

zone=$(value "$proc/sys/vm/zone_reclaim_mode")
if [ -n "$zone" ]; then
  status=OK; [ "$zone" != 0 ] && status=WARNING
  row zone_reclaim_mode "$zone" setting "$status" "vm.zone_reclaim_mode=$zone, right: 0 (a node's cache is not dropped to keep memory local)"
fi

total=$(meminfo HugePages_Total)
if [ -n "$total" ]; then
  free=$(meminfo HugePages_Free); reserved=$(meminfo HugePages_Rsvd); size_kb=$(meminfo Hugepagesize)
  status=OK
  [ "$total" -gt 0 ] && [ "${free:-0}" -eq "$total" ] && [ "${reserved:-0}" -eq 0 ] && status=WARNING
  row hugepages "$total" pages "$status" "HugePages_Total=$total, free=${free:-0}, reserved=${reserved:-0}, size_kb=${size_kb:-0}, held_mb=$(( total * ${size_kb:-0} / 1024 ))$( [ "$status" = WARNING ] && printf ', none taken: the memory is held for nothing')"
fi

max_map=$(value "$proc/sys/vm/max_map_count")
if [ -n "$max_map" ]; then
  status=OK
  if [ "$advice" = sqlserver ] && [ "$max_map" -lt "$max_map_min" ] 2>/dev/null; then status=WARNING; fi
  row max_map_count "$max_map" setting "$status" "vm.max_map_count=$max_map, SQL Server asks at least $max_map_min (graded only where SQL Server runs: $why_advice)"
fi
numa=$(value "$proc/sys/kernel/numa_balancing")
if [ -n "$numa" ]; then
  nodes=$(ls -d "$sys"/devices/system/node/node[0-9]* 2>/dev/null | wc -l | tr -d ' ')
  status=OK
  if [ "$advice" = sqlserver ] && [ "$numa" = 1 ] && [ "${nodes:-0}" -gt 1 ]; then status=WARNING; fi
  row numa_balancing "$numa" setting "$status" "kernel.numa_balancing=$numa, numa_nodes=${nodes:-0}, SQL Server on more than one node asks 0 (graded only where SQL Server runs: $why_advice)"
fi

for name in swappiness dirty_ratio dirty_background_ratio; do
  v=$(value "$proc/sys/vm/$name")
  [ -n "$v" ] && row "$name" "$v" setting OK "vm.$name=$v (reported, not graded: each vendor advises its own value)"
done
printf ']\n'
