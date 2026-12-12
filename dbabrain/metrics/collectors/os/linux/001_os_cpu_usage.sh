#!/bin/bash
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
row() {
  printf '[{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}]\n' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "$(json_escape "$4")" "$(json_escape "$5")"
}
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "$4" "$(json_escape "$5")"
}
# OS_CPU_USAGE (Linux): % of CPU time busy over a 1-second /proc/stat sample, WARNING 80 / CRITICAL 90.
# iowait is idle here (2.1.0): a CPU waiting on the disk is free to run anything else, OS_CPU_COUNTERS
# and the node_exporter rules count it the same way, and OS_DISK_LATENCY grades the disk itself - a
# host read two different CPU figures until 2.1.0 (audit 20261211, Linux 4.1).
# Steal is left out of the total as before. The interval between two reads is graded by
# OS_CPU_BUSY_INTERVAL from OS_CPU_COUNTERS' since-boot totals (a store metric, 2.1.0).
# OS_PROC_ROOT / OS_PROC_ROOT_AFTER replace /proc for the two reads in the tests; nothing sets them on a host.
proc=${OS_PROC_ROOT:-/proc}
proc_after=${OS_PROC_ROOT_AFTER:-$proc}
sample_seconds=${OS_SAMPLE_SECONDS:-1}
read_cpu() {
  awk '/^cpu / {print $2+$3+$4+$5+$6+$7+$8, $5+$6}' "$1/stat"
}
if [ ! -r "$proc/stat" ]; then
  row "cpu_usage" "UNKNOWN" "percent" "UNKNOWN" "$proc/stat is not readable."
  exit 0
fi
read total1 idle1 < <(read_cpu "$proc")
sleep "$sample_seconds"
read total2 idle2 < <(read_cpu "$proc_after")
delta_total=$((total2 - total1))
delta_idle=$((idle2 - idle1))
if [ "$delta_total" -le 0 ]; then
  row "cpu_usage" "UNKNOWN" "percent" "UNKNOWN" "CPU counters did not advance."
  exit 0
fi
usage=$(awk -v total="$delta_total" -v idle="$delta_idle" 'BEGIN { printf "%.2f", ((total-idle)/total)*100 }')
status=$(awk -v v="$usage" 'BEGIN { if (v>=90) print "CRITICAL"; else if (v>=80) print "WARNING"; else print "OK" }')

logical=$(grep -c '^processor' "$proc/cpuinfo" 2>/dev/null || echo 0)
# Counted socket by socket, never multiplied out. This used to take the first socket's "cpu cores"
# times the number of sockets, and the logical count when that line was missing: a virtual machine
# can present sockets of different sizes (a Windows guest on the estate has 8 + 6 + 3 cores,
# 2026-10-26), and the first socket says nothing about the others. A host whose /proc/cpuinfo has
# no "physical id" at all reports no sockets and no cores rather than one invented socket.
topology=$(awk -F': *' '
  /^physical id/ { p = $2; if (!(p in logical_of)) order[++n] = p; logical_of[p]++ }
  /^core id/     { if (!((p SUBSEP $2) in seen)) { seen[p SUBSEP $2] = 1; cores_of[p]++ } }
  END {
    if (n == 0) exit
    total = 0; per_cores = ""; per_logical = ""
    for (i = 1; i <= n; i++) {
      k = order[i]; total += cores_of[k]
      per_cores = per_cores (i > 1 ? "+" : "") (cores_of[k] + 0)
      per_logical = per_logical (i > 1 ? "+" : "") logical_of[k]
    }
    printf "sockets=%d, ", n
    if (total > 0) printf "cores=%d, cores_per_socket=%s, ", total, per_cores
    printf "logical_per_socket=%s, ", per_logical
  }' "$proc/cpuinfo" 2>/dev/null)
model=$(awk -F': ' '/^model name/ {print $2; exit}' "$proc/cpuinfo" 2>/dev/null)
[ -n "$model" ] || model="unknown"

read load1 load5 load15 rest < "$proc/loadavg"
load_status=$(awk -v l="$load1" -v c="$logical" 'BEGIN { if (c>0 && l >= 2*c) print "WARNING"; else print "OK" }')

printf '['
first=1
emit "cpu_usage" "$usage" "percent" "$status" "Average CPU usage is $usage percent over ${sample_seconds}s, iowait counted as idle. model=$model, ${topology}logical_cpus=$logical"
emit "load_average" "$load1" "processes" "$load_status" "load_1m=$load1, load_5m=$load5, load_15m=$load15, logical_cpus=$logical"
printf ']\n'
