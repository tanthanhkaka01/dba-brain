#!/bin/bash
# OS_MEMORY_PRESSURE (Linux): memory saturation, which OS_MEMORY_USAGE's used % does not show - the
# USE method's second question for memory (Brendan Gregg's Linux checklist: swapping, major faults,
# the OOM killer).
#
# - swapping: pages swapped in + out per second (/proc/vmstat pswpin, pswpout) over the sample. A
#   database host paging at OS_SWAP_WARN_PAGES_PER_SEC (100) is short of memory now: WARNING.
# - major_faults: page faults that had to read from disk, per second - not graded.
# - oom_kills: processes the kernel's OOM killer ended in the last OS_OOM_WINDOW_SECONDS (3600, the
#   metric's interval), from the kernel log (journalctl -k). One is a database or its agent gone:
#   WARNING. Since-boot counter /proc/vmstat oom_kill (kernel 4.13+) in the message. Where journalctl
#   cannot read the kernel log the row says so and is not graded - except that a counter at 0 is
#   read as no kill since boot (2.1.0): it needs no group.
# - memory_pressure: PSI "some avg60" (kernel 4.20+) - not graded.
# Two samples OS_SAMPLE_SECONDS (2) apart. OS_PROC_ROOT / OS_PROC_ROOT_AFTER replace /proc for the
# first and the second sample in the tests; nothing sets them on a host.
# Every comparison inside an awk print is in parentheses: awk reads `print x > y` as "write x to a
# file named y", which is how a first draft of 023 left a file named 0 in the login's home directory.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
proc_after=${OS_PROC_ROOT_AFTER:-$proc}
sample_seconds=${OS_SAMPLE_SECONDS:-2}
swap_warn=${OS_SWAP_WARN_PAGES_PER_SEC:-100}
oom_window=${OS_OOM_WINDOW_SECONDS:-3600}

first=1
row() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$1" "$2" "$3" "$4" "$(json_escape "$5")"
}

printf '['
if [ ! -r "$proc/vmstat" ]; then
  row swapping UNKNOWN pages/s UNKNOWN "$proc/vmstat cannot be read."
  printf ']\n'
  exit 0
fi
counters() { awk '$1 == "pswpin" { i = $2 } $1 == "pswpout" { o = $2 } $1 == "pgmajfault" { f = $2 } $1 == "oom_kill" { k = $2 }
                  END { print i + 0, o + 0, f + 0, (k == "" ? "n/a" : k) }' "$1/vmstat"; }
read -r in1 out1 faults1 _ < <(counters "$proc")
sleep "$sample_seconds"
read -r in2 out2 faults2 oom_boot < <(counters "$proc_after")
read -r swap_in swap_out faults < <(awk -v s="$sample_seconds" -v i="$((in2 - in1))" -v o="$((out2 - out1))" -v f="$((faults2 - faults1))" \
  'BEGIN { if (s <= 0) s = 1; printf "%.2f %.2f %.2f\n", i / s, o / s, f / s }')
swapping=$(awk -v i="$swap_in" -v o="$swap_out" 'BEGIN { printf "%.2f", i + o }')
status=$(awk -v v="$swapping" -v w="$swap_warn" 'BEGIN { print ((v >= w) ? "WARNING" : "OK") }')
row swapping "$swapping" pages/s "$status" "swapping=$swapping pages/s (in=$swap_in, out=$swap_out) over ${sample_seconds}s, warn_at=$swap_warn"
row major_faults "$faults" faults/s OK "major_faults=$faults/s page faults read from disk (not graded)"

# A login outside the systemd-journal / adm groups gets no entries and exit 0 from journalctl, which
# would read as "no OOM kill": the kernel log always holds this boot's first lines, so an empty
# answer means it cannot be read.
if command -v journalctl >/dev/null 2>&1 && [ -n "$(journalctl -k -b -n 1 --no-pager -o cat 2>/dev/null)" ]; then
  killed=$(journalctl -k --since "-${oom_window}s" --no-pager -o cat 2>/dev/null | grep -c 'Killed process [0-9]')
  victims=$(journalctl -k --since "-${oom_window}s" --no-pager -o cat 2>/dev/null | grep -oE 'Killed process [0-9]+ \([^)]*\)' | sed 's/Killed process //' | head -n 5 | paste -sd, - | sed 's/,/, /g')
  status=OK; [ "$killed" -gt 0 ] && status=WARNING
  row oom_kills "$killed" processes "$status" "oom_kills=$killed in the last ${oom_window}s${victims:+: $victims}, since_boot=$oom_boot"
elif [ "$oom_boot" = 0 ]; then
  # The since-boot counter needs no group: zero kills since boot is a reading, not a guess.
  row oom_kills 0 processes OK "no OOM kill since boot (/proc/vmstat oom_kill=0); the kernel log cannot be read here, which only the victims' names would need"
else
  row oom_kills n/a processes LOGGING "not read: the kernel log cannot be read here (journalctl -k), so when the since_boot=$oom_boot kill(s) happened is not known - a grading between two reads of the counter would tell"
fi
if [ -r "$proc/pressure/memory" ]; then
  psi=$(awk '$1 == "some" { for (i = 2; i <= NF; i++) if ($i ~ /^avg60=/) { sub("avg60=", "", $i); print $i } }' "$proc/pressure/memory")
  [ -n "$psi" ] && row memory_pressure "$psi" percent OK "memory_pressure some avg60=$psi% of the last minute with a task stalled on memory (PSI, not graded)"
fi
printf ']\n'
