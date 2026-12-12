#!/bin/bash
# OS_NETWORK_COUNTERS (Linux): each interface's packet, error, drop and byte totals since it came up,
# and its link speed - raw and ungraded (2.1.0).
#
# OS_NETWORK grades errors over a one-second sample once an hour. These are the totals the kernel keeps
# (/sys/class/net/<if>/statistics), read once with no wait, so OS_NETWORK_INTERVAL (a store metric,
# plan audits/20261211_plan_metrics_read_from_the_store.md) subtracts two collections and grades the
# whole interval: errors and drops as a share of the packets, utilisation of the link speed, and a
# speed lower than the last read's. Nothing here is graded: every row is LOGGING.
#
# The interfaces are OS_NETWORK's: those backed by a device (physical or virtio NICs, not bridges or
# veth), else - in a container, which has none - every non-loopback one. One row per interface,
# value rx + tx packets, and in the message rx_/tx_ packets, errors, dropped and bytes totals,
# speed_mbps (/sys/class/net/<if>/speed; -1 or unreadable on a virtual NIC is "unknown", never 0), the
# link state, counters_since (the boot - an interface reset or re-created starts again from zero, which
# the store metric sees as a total that went down) and counter_clock_s (/proc/uptime when read).
# OS_SYS_ROOT and OS_PROC_ROOT replace /sys and /proc in the tests; nothing sets them on a host.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
sys=${OS_SYS_ROOT:-/sys}
proc=${OS_PROC_ROOT:-/proc}
stamp() { date -u -d "@$1" '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || printf '%s' "$1"; }

interfaces=""
for path in "$sys"/class/net/*; do
  iface=$(basename "$path")
  [ "$iface" = "lo" ] && continue
  [ -d "$path/device" ] || continue
  interfaces="$interfaces $iface"
done
if [ -z "$interfaces" ]; then
  for path in "$sys"/class/net/*; do
    iface=$(basename "$path")
    [ "$iface" = "lo" ] || [ "$iface" = "*" ] && continue
    interfaces="$interfaces $iface"
  done
fi
btime=$(awk '/^btime / {print $2}' "$proc/stat" 2>/dev/null)
since=$( [ -n "$btime" ] && stamp "$btime" || printf 'unknown')
clock=$(awk '{print $1; exit}' "$proc/uptime" 2>/dev/null)
[ -n "$clock" ] || clock=unknown
# boot_id names this boot and nothing else. btime is the wall clock less the up time, so a clock set
# back moves it - the worker's steps back a minute every day - and one boot read twice looked like two.
boot_id=$(cat "$proc/sys/kernel/random/boot_id" 2>/dev/null)
[ -n "$boot_id" ] || boot_id=unknown

counter() { cat "$sys/class/net/$1/statistics/$2" 2>/dev/null || echo unknown; }

printf '['
first=1
for iface in $interfaces; do
  path="$sys/class/net/$iface"
  rx_packets=$(counter "$iface" rx_packets); tx_packets=$(counter "$iface" tx_packets)
  case "$rx_packets$tx_packets" in *unknown*) continue ;; esac
  speed=$(cat "$path/speed" 2>/dev/null || echo "")
  case "$speed" in ''|-*|*[!0-9]*) speed=unknown ;; esac
  operstate=$(cat "$path/operstate" 2>/dev/null || echo unknown)
  total=$(awk -v a="$rx_packets" -v b="$tx_packets" 'BEGIN { printf "%.0f", a + b }')
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"packets","status":"LOGGING","message":"%s"}' \
    "$(json_escape "$iface")" "$total" \
    "$(json_escape "interface=$iface, link=$operstate, speed_mbps=$speed, rx_packets_total=$rx_packets, tx_packets_total=$tx_packets, rx_errors_total=$(counter "$iface" rx_errors), tx_errors_total=$(counter "$iface" tx_errors), rx_dropped_total=$(counter "$iface" rx_dropped), tx_dropped_total=$(counter "$iface" tx_dropped), rx_bytes_total=$(counter "$iface" rx_bytes), tx_bytes_total=$(counter "$iface" tx_bytes), counters_since=$since, boot_id=$boot_id, counter_clock_s=$clock, source=/sys/class/net, note=cumulative_since_boot_subtract_two_collections")"
done
if [ "$first" -eq 1 ]; then
  printf '{"metric_item":"network","metric_value":"0","metric_unit":"packets","status":"LOGGING","message":"No network interface with counters in /sys/class/net."}'
fi
printf ']\n'
