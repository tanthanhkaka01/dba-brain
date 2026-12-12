#!/bin/bash
# OS_CPU_SATURATION (Linux): the CPU's saturation, which OS_CPU_USAGE's utilization does not show -
# the USE method's second question (Brendan Gregg's Linux checklist: run queue length beyond the CPU
# count, and on a virtual machine the time the hypervisor gave to someone else).
#
# - run_queue: runnable tasks (/proc/stat procs_running), averaged over the sample and less this
#   script's own reader, per online CPU. Above OS_RUN_QUEUE_WARN_PER_CPU (2) tasks wait for a CPU:
#   WARNING. Load average mixes in tasks blocked on disk (state D), which is why it is not used here.
# - cpu_steal: % of CPU time the hypervisor ran another guest while this one wanted the CPU. A
#   database VM at OS_STEAL_WARN_PERCENT (10) is slowed by its neighbours, not its own load: WARNING.
# - cpu_iowait: % of time idle with I/O outstanding - not graded, as a busy CPU hides it.
# - cpu_pressure: PSI "some avg60" (kernel 4.20+), the share of the last minute a task waited for a
#   CPU - not graded, absent where the kernel has no /proc/pressure.
# Two samples OS_SAMPLE_SECONDS (2) apart. OS_PROC_ROOT / OS_PROC_ROOT_AFTER replace /proc for the
# first and the second sample in the tests; nothing sets them on a host.
# Every comparison inside an awk print is in parentheses: awk reads `print x > y` as "write x to a
# file named y", which is how a first draft of 023 left a file named 0 in the login's home directory.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
proc_after=${OS_PROC_ROOT_AFTER:-$proc}
sample_seconds=${OS_SAMPLE_SECONDS:-2}
steal_warn=${OS_STEAL_WARN_PERCENT:-10}
queue_warn=${OS_RUN_QUEUE_WARN_PER_CPU:-2}

first=1
row() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$1" "$2" "$3" "$4" "$(json_escape "$5")"
}

printf '['
if [ ! -r "$proc/stat" ]; then
  row run_queue UNKNOWN tasks UNKNOWN "$proc/stat cannot be read."
  printf ']\n'
  exit 0
fi
cpus=$(grep -c '^cpu[0-9]' "$proc/stat")
[ "$cpus" -ge 1 ] 2>/dev/null || cpus=1

# user nice system idle iowait irq softirq steal: fields 2-9 of the "cpu" line.
times() { awk '$1 == "cpu" { print $2 + $3 + $4 + $5 + $6 + $7 + $8 + $9, $6, $9 }' "$1/stat"; }
running() { awk '$1 == "procs_running" { print $2 }' "$1/stat"; }

read -r total1 iowait1 steal1 < <(times "$proc")
queue_sum=0
for _ in 1 2 3 4; do
  queue_sum=$((queue_sum + $(running "$proc") - 1))
  sleep "$(awk -v s="$sample_seconds" 'BEGIN { printf "%.2f", s / 4 }')"
done
read -r total2 iowait2 steal2 < <(times "$proc_after")
queue_sum=$((queue_sum + $(running "$proc_after") - 1))

read -r steal iowait < <(awk -v t="$((total2 - total1))" -v s="$((steal2 - steal1))" -v w="$((iowait2 - iowait1))" \
  'BEGIN { if (t <= 0) t = 1; printf "%.2f %.2f\n", s * 100 / t, w * 100 / t }')
read -r queue per_cpu < <(awk -v q="$queue_sum" -v c="$cpus" \
  'BEGIN { if (q < 0) q = 0; printf "%.2f %.2f\n", q / 5, q / 5 / c }')

status=$(awk -v p="$per_cpu" -v w="$queue_warn" 'BEGIN { print ((p > w) ? "WARNING" : "OK") }')
row run_queue "$queue" tasks "$status" "run_queue=$queue runnable tasks (averaged over ${sample_seconds}s), per_cpu=$per_cpu, logical_cpus=$cpus, warn_above_per_cpu=$queue_warn"
status=$(awk -v s="$steal" -v w="$steal_warn" 'BEGIN { print ((s >= w) ? "WARNING" : "OK") }')
row cpu_steal "$steal" percent "$status" "cpu_steal=$steal% of CPU time taken by the hypervisor for another guest, warn_at=$steal_warn%"
row cpu_iowait "$iowait" percent OK "cpu_iowait=$iowait% of CPU time idle with I/O outstanding (not graded)"
if [ -r "$proc/pressure/cpu" ]; then
  psi=$(awk '$1 == "some" { for (i = 2; i <= NF; i++) if ($i ~ /^avg60=/) { sub("avg60=", "", $i); print $i } }' "$proc/pressure/cpu")
  [ -n "$psi" ] && row cpu_pressure "$psi" percent OK "cpu_pressure some avg60=$psi% of the last minute with a task waiting for a CPU (PSI, not graded)"
fi
printf ']\n'
