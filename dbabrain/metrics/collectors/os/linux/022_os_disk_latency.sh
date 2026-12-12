#!/bin/bash
# OS_DISK_LATENCY (Linux): how long each physical disk takes to answer, which OS_DISK_USAGE's
# throughput and IOPS do not show - the USE method's saturation question for storage (Brendan
# Gregg's Linux checklist: iostat await, avgqu-sz, %util).
#
# One row per whole disk (sd*, nvme*n*, vd*, xvd*: partitions, loop and device-mapper devices would
# count the same I/O twice), from two /proc/diskstats samples OS_SAMPLE_SECONDS (2) apart.
# Reads and writes are graded apart (2.1.0, audit 20261211 Linux 4.3): a log volume's slow writes
# hid in a read-heavy average. r_await and w_await, each once the sample held OS_DISK_MIN_IOS (10)
# I/Os of its kind - a single slow I/O on an idle disk is not a finding: WARNING at
# OS_DISK_AWAIT_WARN_MS (20 - Zabbix's line; Microsoft calls 10-15 ms sustained a SQL Server I/O
# bottleneck), CRITICAL at OS_DISK_AWAIT_CRITICAL_MS (50). The value is the worse of the two that
# were graded (the combined await when neither was), the message says which.
# The sample is two seconds once an interval: a spot reading, not "for 15 minutes". The since-boot
# totals (reads_total, read_ms_total, writes_total, write_ms_total) are in the message; the interval
# between two reads is graded by OS_DISK_LATENCY_INTERVAL from OS_DISK_COUNTERS (a store metric, 2.1.0).
# - util (% of the sample the disk was busy) and avg_queue (iostat's aqu-sz) in the message, not
#   graded: an SSD or NVMe serves many I/Os at once, so 100 % busy there is not saturation.
# OS_PROC_ROOT / OS_PROC_ROOT_AFTER replace /proc for the first and the second sample in the tests;
# nothing sets them on a host.
# Every comparison inside an awk print is in parentheses: awk reads `print x > y` as "write x to a
# file named y", which is how a first draft of 023 left a file named 0 in the login's home directory.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
proc_after=${OS_PROC_ROOT_AFTER:-$proc}
sample_seconds=${OS_SAMPLE_SECONDS:-2}
await_warn=${OS_DISK_AWAIT_WARN_MS:-20}
await_critical=${OS_DISK_AWAIT_CRITICAL_MS:-50}
min_ios=${OS_DISK_MIN_IOS:-10}

printf '['
if [ ! -r "$proc/diskstats" ]; then
  printf '{"metric_item":"disks","metric_value":"UNKNOWN","metric_unit":"ms","status":"UNKNOWN","message":"%s"}]\n' \
    "$(json_escape "$proc/diskstats cannot be read.")"
  exit 0
fi
# Fields: 4 reads completed, 7 ms reading, 8 writes completed, 11 ms writing, 13 ms doing I/O,
# 14 weighted ms doing I/O.
snapshot() { awk '$3 ~ /^(sd[a-z]+|nvme[0-9]+n[0-9]+|vd[a-z]+|xvd[a-z]+)$/ { print $3, $4, $7, $8, $11, $13, $14 }' "$1/diskstats"; }
before=$(snapshot "$proc")
sleep "$sample_seconds"
after=$(snapshot "$proc_after")

rows=$(awk -v s="$sample_seconds" -v warn="$await_warn" -v crit="$await_critical" -v min="$min_ios" '
  function grade(v) { return (v >= crit) ? "CRITICAL" : ((v >= warn) ? "WARNING" : "OK") }
  function rank(st) { return (st == "CRITICAL") ? 2 : ((st == "WARNING") ? 1 : 0) }
  NR == FNR { r[$1] = $2; rms[$1] = $3; w[$1] = $4; wms[$1] = $5; io[$1] = $6; wt[$1] = $7; next }
  ($1 in r) {
    dr = $2 - r[$1]; drms = $3 - rms[$1]; dw = $4 - w[$1]; dwms = $5 - wms[$1]
    dio = $6 - io[$1]; dwt = $7 - wt[$1]; ms = (s > 0 ? s : 1) * 1000
    ios = dr + dw
    await = ios > 0 ? (drms + dwms) / ios : 0
    r_await = dr > 0 ? drms / dr : 0
    w_await = dw > 0 ? dwms / dw : 0
    util = dio * 100 / ms; if (util > 100) util = 100
    status = "OK"; value = await; on = "none (fewer than " min " reads and " min " writes)"
    if (dr >= min) { status = grade(r_await); value = r_await; on = "read" }
    if (dw >= min && (on ~ /^none/ || rank(grade(w_await)) > rank(status) || (rank(grade(w_await)) == rank(status) && w_await > value))) {
      status = grade(w_await); value = w_await; on = "write"
    }
    printf "%s\t%.2f\t%s\tdevice=%s, graded_on=%s, r_await_ms=%.2f, w_await_ms=%.2f, await_ms=%.2f, reads_in_sample=%d, writes_in_sample=%d, iops=%.1f, util_percent=%.1f, avg_queue=%.2f, ios_in_sample=%d, warn_at_ms=%s, critical_at_ms=%s, reads_total=%s, read_ms_total=%s, writes_total=%s, write_ms_total=%s\n",
      $1, value, status, $1, on, r_await, w_await, await, dr, dw, ios / (ms / 1000), util, dwt / ms, ios, warn, crit, $2, $3, $4, $5
  }' <(printf '%s\n' "$before") <(printf '%s\n' "$after"))

first=1
while IFS=$'\t' read -r device await status message; do
  [ -n "$device" ] || continue
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"ms","status":"%s","message":"%s"}' \
    "$(json_escape "$device")" "$await" "$status" "$(json_escape "$message")"
done <<< "$rows"
if [ "$first" -eq 1 ]; then
  printf '{"metric_item":"disks","metric_value":"0","metric_unit":"ms","status":"OK","message":"No physical disk (sd, nvme, vd, xvd) in /proc/diskstats."}'
fi
printf ']\n'
