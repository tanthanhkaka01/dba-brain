#!/bin/bash
# OS_DISK_COUNTERS (Linux): each whole disk's I/O totals since boot, raw and ungraded (2.1.0).
#
# OS_DISK_LATENCY is two /proc/diskstats reads two seconds apart once an hour: a spot reading. These
# are the totals the kernel keeps, read once with no wait, so OS_DISK_LATENCY_INTERVAL (a store
# metric, plan audits/20261211_plan_metrics_read_from_the_store.md) subtracts two collections and
# grades the whole interval - reads and writes apart. Nothing here is graded: every row is LOGGING.
#
# One row per whole disk (sd*, nvme*n*, vd*, xvd* - as 022: a partition or a device-mapper device
# would count the same I/O twice), value reads + writes since boot, and in the message:
#   reads_total / read_ms_total - /proc/diskstats fields 4 and 7 (reads completed, ms spent reading);
#   writes_total / write_ms_total - fields 8 and 11.
#   counters_since - the boot the totals count from (btime): a pair across two boots is a reset.
#   counter_clock_s - /proc/uptime when the totals were read: the interval is timed by the host's own
#     clock, never the node's (the worker's clock steps back a minute every day).
# A device detached and attached again starts its totals from zero with the same boot: the store
# metric sees a total that went down and refuses that pair.
# OS_PROC_ROOT replaces /proc in the tests; nothing sets it on a host.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
stamp() { date -u -d "@$1" '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || printf '%s' "$1"; }

printf '['
if [ ! -r "$proc/diskstats" ]; then
  printf '{"metric_item":"disks","metric_value":"UNKNOWN","metric_unit":"ios","status":"UNKNOWN","message":"%s"}]\n' \
    "$(json_escape "$proc/diskstats cannot be read.")"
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

rows=$(awk '$3 ~ /^(sd[a-z]+|nvme[0-9]+n[0-9]+|vd[a-z]+|xvd[a-z]+)$/ {
  # printf, not print: mawk prints an integer past 2^31 in exponent form, and these pass it.
  printf "%s\t%.0f\t%.0f\t%.0f\t%.0f\t%.0f\n", $3, $4 + $8, $4, $7, $8, $11 }' "$proc/diskstats")

first=1
while IFS=$'\t' read -r device ios reads read_ms writes write_ms; do
  [ -n "$device" ] || continue
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"ios","status":"LOGGING","message":"%s"}' \
    "$(json_escape "$device")" "$ios" \
    "$(json_escape "device=$device, reads_total=$reads, read_ms_total=$read_ms, writes_total=$writes, write_ms_total=$write_ms, counters_since=$since, boot_id=$boot_id, counter_clock_s=$clock, source=/proc/diskstats, note=cumulative_since_boot_subtract_two_collections")"
done <<< "$rows"
if [ "$first" -eq 1 ]; then
  printf '{"metric_item":"disks","metric_value":"0","metric_unit":"ios","status":"LOGGING","message":"No physical disk (sd, nvme, vd, xvd) in /proc/diskstats."}'
fi
printf ']\n'
