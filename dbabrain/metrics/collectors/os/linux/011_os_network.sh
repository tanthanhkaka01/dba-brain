#!/bin/bash
# OS_NETWORK (Linux): one row per interface (value: its IPv4 addresses) with send / receive Mbps rows,
# from two reads of /sys/class/net/*/statistics OS_SAMPLE_SECONDS (1) apart.
#
# Graded (2.1.0, audit 20261211 Linux 4.2 / Windows (d) 6):
# - errors in the sample: rx + tx errors as % of the packets the sample moved, WARNING at
#   OS_NET_ERROR_WARN_PERCENT (1) once it moved OS_NET_MIN_PACKETS (100) - awesome-prometheus-alerts
#   and the node_exporter mixin grade errors > 1 % of packets. The errors since boot are in the
#   message, never graded: one burst of CRC errors months ago held the interface WARNING until the
#   next reboot, which teaches its reader to ignore the row.
# - a link down: an interface with a device that is administratively up (IFF_UP) and holds an IPv4
#   address but has no carrier is WARNING - the path it is configured for is gone. One without an
#   address, or switched off (admin down), is a spare port: LOGGING. Until 2.1.0 a down interface
#   had no row at all.
# Reported, not graded: utilisation % of the link speed over the 1-s sample, dropped packets, and the
# since-boot totals (rx_packets_total, tx_packets_total, errors_since_boot). The interval between two
# reads - errors, drops, utilisation, a speed lower than the last read - is OS_NETWORK_INTERVAL's, from
# OS_NETWORK_COUNTERS (a store metric, 2.1.0).
# OS_SYS_ROOT / OS_SYS_ROOT_AFTER replace /sys for the two reads in the tests; nothing sets them on a host.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
sys=${OS_SYS_ROOT:-/sys}
sys_after=${OS_SYS_ROOT_AFTER:-$sys}
sample_seconds=${OS_SAMPLE_SECONDS:-1}
error_warn=${OS_NET_ERROR_WARN_PERCENT:-1}
min_packets=${OS_NET_MIN_PACKETS:-100}

# Prefer interfaces backed by a device (physical/virtio NICs, not bridges or veth). A
# container has none of those, so fall back to every non-loopback interface that is up
# rather than reporting the host as having no network at all.
interfaces=""
with_device=yes
for path in "$sys"/class/net/*; do
  iface=$(basename "$path")
  [ "$iface" = "lo" ] && continue
  [ -d "$path/device" ] || continue
  interfaces="$interfaces $iface"
done
if [ -z "$interfaces" ]; then
  with_device=""
  for path in "$sys"/class/net/*; do
    iface=$(basename "$path")
    [ "$iface" = "lo" ] || [ "$iface" = "*" ] && continue
    interfaces="$interfaces $iface"
  done
fi

counter() { cat "$1/class/net/$2/statistics/$3" 2>/dev/null || echo 0; }

# The counters are cumulative since boot: a lifetime count says nothing about what the link is
# doing now. Two reads OS_SAMPLE_SECONDS apart turn them into what it did in the sample.
declare -A tx0 rx0 err0 pkt0
for iface in $interfaces; do
  tx0[$iface]=$(counter "$sys" "$iface" tx_bytes)
  rx0[$iface]=$(counter "$sys" "$iface" rx_bytes)
  err0[$iface]=$(( $(counter "$sys" "$iface" rx_errors) + $(counter "$sys" "$iface" tx_errors) ))
  pkt0[$iface]=$(( $(counter "$sys" "$iface" rx_packets) + $(counter "$sys" "$iface" tx_packets) ))
done
sleep "$sample_seconds"

printf '['
first=1
for iface in $interfaces; do
  path="$sys_after/class/net/$iface"
  operstate=$(cat "$path/operstate" 2>/dev/null || echo "unknown")
  ip=$(ip -4 -o addr show dev "$iface" 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | tr '\n' ' ' | sed 's/ *$//')
  if [ "$operstate" != "up" ] && [ "$operstate" != "unknown" ]; then
    # Without a device (a container's veth), a down interface is not news; with one it gets a row.
    [ -n "$with_device" ] || continue
    flags=$(cat "$path/flags" 2>/dev/null || echo 0)
    admin_up=$(( flags & 1 ))
    if [ "$admin_up" -eq 1 ] && [ -n "$ip" ]; then
      status=WARNING
      why="the link is down (no carrier) on an interface that is up and holds $ip - the path it serves is gone"
    elif [ "$admin_up" -eq 1 ]; then
      status=LOGGING; why="no carrier, and no address is configured on it: a spare port"
    else
      status=LOGGING; why="switched off (administratively down)"
    fi
    [ "$first" -eq 1 ] || printf ','
    first=0
    printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"text","status":"%s","message":"%s"}' \
      "$(json_escape "$iface")" "$(json_escape "$ip")" "$status" \
      "$(json_escape "link=$operstate, admin_up=$([ "$admin_up" -eq 1 ] && echo yes || echo no): $why")"
    continue
  fi
  speed=$(cat "$path/speed" 2>/dev/null || echo "")
  case "$speed" in ''|*[!0-9-]*) speed=0 ;; esac
  sent=$(counter "$sys_after" "$iface" tx_bytes)
  received=$(counter "$sys_after" "$iface" rx_bytes)
  send_mbps=$(awk -v a="$sent" -v b="${tx0[$iface]:-0}" -v s="$sample_seconds" 'BEGIN { if (s <= 0) s = 1; d=(a-b)*8/1000000/s; if (d<0) d=0; printf "%.2f", d }')
  recv_mbps=$(awk -v a="$received" -v b="${rx0[$iface]:-0}" -v s="$sample_seconds" 'BEGIN { if (s <= 0) s = 1; d=(a-b)*8/1000000/s; if (d<0) d=0; printf "%.2f", d }')
  tx_err=$(counter "$sys_after" "$iface" tx_errors)
  rx_err=$(counter "$sys_after" "$iface" rx_errors)
  tx_drop=$(counter "$sys_after" "$iface" tx_dropped)
  rx_drop=$(counter "$sys_after" "$iface" rx_dropped)
  rx_pkts=$(counter "$sys_after" "$iface" rx_packets)
  tx_pkts=$(counter "$sys_after" "$iface" tx_packets)
  errors=$((tx_err + rx_err))
  dropped=$((tx_drop + rx_drop))
  sample_errors=$(( errors - ${err0[$iface]:-0} ))
  sample_packets=$(( rx_pkts + tx_pkts - ${pkt0[$iface]:-0} ))
  [ "$sample_errors" -ge 0 ] || sample_errors=0
  [ "$sample_packets" -ge 0 ] || sample_packets=0
  read -r error_pct status util < <(awk -v e="$sample_errors" -v p="$sample_packets" -v w="$error_warn" -v m="$min_packets" \
    -v sm="$send_mbps" -v rm="$recv_mbps" -v sp="$speed" '
    BEGIN { pct = (p > 0) ? e * 100 / p : 0
            st = (p >= m && pct >= w) ? "WARNING" : "OK"
            hi = (sm > rm) ? sm : rm
            u = (sp > 0) ? sprintf("%.1f", hi * 100 / sp) : "n/a"
            printf "%.2f %s %s\n", pct, st, u }')
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"text","status":"%s","message":"%s"}' \
    "$(json_escape "$iface")" "$(json_escape "$ip")" "$status" \
    "$(json_escape "link=$operstate, speed_mbps=$speed, bytes_sent=$sent, bytes_received=$received, errors=$errors, dropped=$dropped, errors_in_sample=$sample_errors, packets_in_sample=$sample_packets, error_percent=$error_pct, error_warn_percent=$error_warn, utilisation_percent=$util, errors_since_boot=$errors, rx_packets_total=$rx_pkts, tx_packets_total=$tx_pkts, sample_seconds=$sample_seconds")"
  # Throughput gets its own rows so each is a chartable series (the row above carries an IP).
  printf ',{"metric_item":"%s","metric_value":"%s","metric_unit":"Mbps","status":"OK","message":"%s"}' \
    "$(json_escape "$iface send")" "$send_mbps" \
    "$(json_escape "$iface is sending $send_mbps Mbps (link speed $speed Mbps).")"
  printf ',{"metric_item":"%s","metric_value":"%s","metric_unit":"Mbps","status":"OK","message":"%s"}' \
    "$(json_escape "$iface receive")" "$recv_mbps" \
    "$(json_escape "$iface is receiving $recv_mbps Mbps (link speed $speed Mbps).")"
done
if [ "$first" -eq 1 ]; then
  printf '{"metric_item":"network","metric_value":"UNKNOWN","metric_unit":"text","status":"UNKNOWN","message":"No physical network interface is up."}'
fi
printf ']\n'
