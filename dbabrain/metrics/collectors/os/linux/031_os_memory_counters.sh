#!/bin/bash
# OS_MEMORY_COUNTERS (Linux): the kernel's memory event totals since boot, raw and ungraded (2.1.0).
#
# OS_MEMORY_PRESSURE counts OOM kills in the kernel log over its window, and a login that cannot read
# the log gets "not read". The kernel also counts them (/proc/vmstat oom_kill, 4.13+), readable by any
# login: read here once with no wait, so OS_OOM_KILLS_INTERVAL (a store metric, plan
# audits/20261211_plan_metrics_read_from_the_store.md) tells the kills since the last read from two
# collections. Nothing here is graded: every row is LOGGING.
#
# One row per counter, value the total since boot: oom_kill (processes the OOM killer ended), pswpin /
# pswpout (pages swapped in / out), pgmajfault (major page faults). A counter this kernel does not keep
# is value n/a, said - never 0. counters_since is the boot the totals count from (btime);
# counter_clock_s is /proc/uptime when they were read.
# OS_PROC_ROOT replaces /proc in the tests; nothing sets it on a host.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
stamp() { date -u -d "@$1" '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || printf '%s' "$1"; }

printf '['
if [ ! -r "$proc/vmstat" ]; then
  printf '{"metric_item":"oom_kill","metric_value":"UNKNOWN","metric_unit":"count","status":"UNKNOWN","message":"%s"}]\n' \
    "$(json_escape "$proc/vmstat cannot be read.")"
  exit 0
fi
btime=$(awk '/^btime / {print $2}' "$proc/stat" 2>/dev/null)
since=$( [ -n "$btime" ] && stamp "$btime" || printf 'unknown')
clock=$(awk '{print $1; exit}' "$proc/uptime" 2>/dev/null)
[ -n "$clock" ] || clock=unknown
# boot_id names this boot and nothing else. btime is the wall clock less the up time, so a clock set
# back moves it - the worker's steps back a minute every day - and one boot read twice looked like two.
boot_id=$(cat "$proc/sys/kernel/random/boot_id" 2>/dev/null)
[ -n "$boot_id" ] || boot_id=unknown

first=1
for name in oom_kill pswpin pswpout pgmajfault; do
  value=$(awk -v n="$name" '$1 == n { printf "%.0f", $2; found = 1 } END { if (!found) printf "n/a" }' "$proc/vmstat")
  if [ "$value" = "n/a" ]; then
    note="not counted by this kernel (/proc/vmstat has no $name; oom_kill is 4.13+)"
  else
    note="cumulative_since_boot_subtract_two_collections"
  fi
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"count","status":"LOGGING","message":"%s"}' \
    "$name" "$value" \
    "$(json_escape "value=$value, counters_since=$since, boot_id=$boot_id, counter_clock_s=$clock, source=/proc/vmstat, note=$note")"
done
printf ']\n'
