#!/bin/bash
# OS_PROCESS_TOP_CPU (Linux): the top OS_TOP_N (5) process names by the CPU time they took between two reads of /proc,
# OS_SAMPLE_SECONDS (2) apart - as a share of the whole host, 0 to 100, the scale of the Windows file.
#
# It was ps's %cpu (2.10.0), which is CPU time over the process's whole life and of one CPU: a database that had worked hard
# after its start read 77 % an hour later, taking 3. And a row a process under the process's name: of five "python" only the
# last was kept by the page, and the chart drew that one. Now a name is one row, its processes together, and the busiest is named.
#
# A process that was not there at both reads is under no name: its time is a row of its own, "(came and went)" - what the host was busy with beyond
# the names, interrupts too. A database that starts a process a connection had 40 % of a host's busy time since its boot and 0.6 % in the list, whose
# five rows added up to a third of what the host did (2.11). WARNING when one name takes 90 % of the host. OS_PROC_ROOT / OS_PROC_ROOT_AFTER stand for /proc at the two reads in
# the tests; nothing sets them on a host.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
proc_after=${OS_PROC_ROOT_AFTER:-$proc}
top_n=${OS_TOP_N:-5}
sample_seconds=${OS_SAMPLE_SECONDS:-2}
logical=$(grep -c '^processor' "$proc/cpuinfo" 2>/dev/null)
[ "${logical:-0}" -ge 1 ] || logical=1
ticks=$(getconf CLK_TCK 2>/dev/null || echo 100)

# "pid<TAB>name<TAB>ticks": the name stands in brackets and may hold blanks and brackets, so the fields are counted from the
# last one. A process that ends meanwhile is a file that is gone: said to nobody.
snapshot() {
  cat "$1"/[0-9]*/stat 2>/dev/null | awk '
    { open_at = index($0, "("); close_at = 0
      for (i = length($0); i > open_at; i--) if (substr($0, i, 1) == ")") { close_at = i; break }
      if (!open_at || !close_at) next
      split(substr($0, close_at + 2), field, " ")
      printf "%s\t%s\t%.0f\n", $1, substr($0, open_at + 1, close_at - open_at - 1), field[12] + field[13] }'
}
# The host's own count of its busy time, in ticks: user, nice, system, irq, softirq. Not idle, not waiting for a disk, not stolen.
busy_now() { awk '$1 == "cpu" { print $2 + $3 + $4 + $7 + $8; exit }' "$1/stat" 2>/dev/null; }
uptime_now() { awk '{ print $1 }' "$1/uptime" 2>/dev/null; }
busy_before=$(busy_now "$proc"); before=$(snapshot "$proc"); from=$(uptime_now "$proc")
sleep "$sample_seconds"
after=$(snapshot "$proc_after"); to=$(uptime_now "$proc_after"); busy_after=$(busy_now "$proc_after")
# The time that passed by the host's own clock: a loaded host sleeps longer than it was asked to.
seconds=$(awk -v a="${from:-0}" -v b="${to:-0}" -v s="$sample_seconds" 'BEGIN { d = b - a; printf "%.2f", (d > 0 ? d : s > 0 ? s : 1) }')

printf '['
first=1
while IFS=$'\t' read -r name share count busiest; do
  [ -n "$name" ] || continue
  if [ "$name" = "(came and went)" ]; then
    [ "$first" -eq 1 ] || printf ','
    first=0
    printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"percent","status":"OK","message":"%s"}' "$name" "$share" \
      "host_cpu_percent=$count, of it in processes that lived through the sample=$busiest, the rest came or went within $seconds s or was the kernel's own: a server that starts a process a connection, a job of many short commands"
    continue
  fi
  status=$(awk -v v="$share" 'BEGIN { print (v >= 90 ? "WARNING" : "OK") }')
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"percent","status":"%s","message":"%s"}' \
    "$(json_escape "$name")" "$share" "$status" \
    "$(json_escape "process=$name, pid=$busiest, cpu_percent=$share, process_count=$count, logical_cpus=$logical, sampled_seconds=$seconds")"
done < <(printf '%s\n\t\t\n%s\n' "$before" "$after" | awk -F'\t' -v hz="$ticks" -v s="$seconds" -v cpus="$logical" -v b1="$busy_before" -v b2="$busy_after" '
  $1 == "" { second = 1; next }
  !second { was[$1] = $3; next }
  ($1 in was) { took = $3 - was[$1]; if (took <= 0) next
    used[$2] += took; named += took; n[$2]++; if (took > most[$2]) { most[$2] = took; pid[$2] = $1 } }
  END { for (name in used) printf "%s\t%.2f\t%d\t%s\n", name, used[name] * 100 / hz / s / cpus, n[name], pid[name]
    if (b1 != "" && b2 != "") { all = (b2 - b1) * 100 / hz / s / cpus; mine = named * 100 / hz / s / cpus
      if (all - mine >= 1) printf "(came and went)\t%.2f\t%.2f\t%.2f\n", all - mine, all, mine } }' |
  sort -t "$(printf '\t')" -k2,2nr | awk -F'\t' -v most="$top_n" '$1 == "(came and went)" || ++shown <= most')
if [ "$first" -eq 1 ]; then
  printf '{"metric_item":"top_cpu","metric_value":"0","metric_unit":"percent","status":"OK","message":"No process is consuming CPU."}'
fi
printf ']\n'
