#!/bin/bash
# OS_TCP_HEALTH (Linux): the network's errors and saturation as TCP sees them, which OS_NETWORK's
# interface counters do not show - Brendan Gregg's Linux checklist: retransmits, listen-queue
# overflows, and the socket counts behind them.
#
# - tcp_retransmit: segments retransmitted as % of segments sent, over the sample (/proc/net/snmp
#   RetransSegs / OutSegs). Lost packets between the database and its clients read as slow queries:
#   WARNING at OS_TCP_RETRANS_WARN_PERCENT (5) once the sample sent OS_TCP_MIN_SEGMENTS (200).
# - tcp_listen_overflows: connections dropped because a listening socket's accept queue was full
#   (/proc/net/netstat ListenOverflows), in the sample - WARNING on any - and since boot in the message.
# - tcp_established and tcp_sockets: CurrEstab, and /proc/net/sockstat's in-use / TIME_WAIT /
#   orphaned sockets - not graded.
# - conntrack_table: the netfilter connection-tracking table, nf_conntrack_count of
#   nf_conntrack_max. Full, the kernel drops every new connection's first packet ("nf_conntrack:
#   table full, dropping packet" in dmesg, nothing to the application but timeouts) - a classic of
#   Docker and NAT hosts, where every container's connection is tracked. WARNING at
#   OS_CONNTRACK_WARN_PERCENT (80), CRITICAL at OS_CONNTRACK_CRITICAL_PERCENT (95); packets dropped
#   by conntrack between the samples (/proc/net/stat/nf_conntrack, the drop column, hex per CPU) are
#   WARNING at least, since boot in the message - where the kernel has that file: Ubuntu's 6.x
#   kernels are built without it (CONFIG_NF_CONNTRACK_PROCFS), and the message says the drops were
#   not read; the table's fill is the signal there. No row where the module is not loaded.
# These are the host's own network: a container with a network of its own keeps its counters there, and the
# rows say so on a host that has such networks (one connection was shown where the containers held 72).
# Two samples OS_SAMPLE_SECONDS (2) apart. OS_PROC_ROOT / OS_PROC_ROOT_AFTER replace /proc for the
# first and the second sample in the tests; nothing sets them on a host.
# Every comparison inside an awk print is in parentheses: awk reads `print x > y` as "write x to a
# file named y", which is how a first draft of 023 left a file named 0 in the login's home directory.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
proc=${OS_PROC_ROOT:-/proc}
proc_after=${OS_PROC_ROOT_AFTER:-$proc}
sample_seconds=${OS_SAMPLE_SECONDS:-2}
retrans_warn=${OS_TCP_RETRANS_WARN_PERCENT:-5}
min_segments=${OS_TCP_MIN_SEGMENTS:-200}
conntrack_warn=${OS_CONNTRACK_WARN_PERCENT:-80}
conntrack_critical=${OS_CONNTRACK_CRITICAL_PERCENT:-95}

# The drop column of /proc/net/stat/nf_conntrack, summed over its per-CPU lines (hexadecimal).
conntrack_drops() {
  [ -r "$1" ] || return 0
  local line name col=0 i=0 total=0
  {
    read -r line
    for name in $line; do i=$((i + 1)); [ "$name" = drop ] && col=$i; done
    [ "$col" -gt 0 ] || return 0
    while read -r line; do
      set -- $line
      total=$((total + 16#${!col}))
    done
  } < "$1"
  printf '%s' "$total"
}

first=1
row() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$1" "$2" "$3" "$4" "$(json_escape "$5")"
}

# The host's end of a container's network is an interface called veth...
apart=""; if grep -q '^ *veth' "$proc/net/dev" 2>/dev/null; then apart=", of=the host's own network: what its containers hold in networks of their own is not in it"; fi

printf '['
if [ ! -r "$proc/net/snmp" ]; then
  row tcp_retransmit UNKNOWN percent UNKNOWN "$proc/net/snmp cannot be read."
  printf ']\n'
  exit 0
fi
# A "Tcp:" / "TcpExt:" header line names the fields of the value line under it.
field() { awk -v section="$2" -v name="$3" '$1 == section { if (!seen) { for (i = 2; i <= NF; i++) col[$i] = i; seen = 1 } else { print ((name in col) ? $(col[name]) : "") } }' "$1"; }
out1=$(field "$proc/net/snmp" Tcp: OutSegs); retrans1=$(field "$proc/net/snmp" Tcp: RetransSegs)
overflow1=$(field "$proc/net/netstat" TcpExt: ListenOverflows 2>/dev/null)
drops1=$(conntrack_drops "$proc/net/stat/nf_conntrack")
sleep "$sample_seconds"
out2=$(field "$proc_after/net/snmp" Tcp: OutSegs); retrans2=$(field "$proc_after/net/snmp" Tcp: RetransSegs)
overflow2=$(field "$proc_after/net/netstat" TcpExt: ListenOverflows 2>/dev/null)
established=$(field "$proc_after/net/snmp" Tcp: CurrEstab)

sent=$((out2 - out1)); resent=$((retrans2 - retrans1))
percent=$(awk -v r="$resent" -v s="$sent" 'BEGIN { printf "%.2f", ((s > 0) ? r * 100 / s : 0) }')
status=$(awk -v p="$percent" -v s="$sent" -v w="$retrans_warn" -v m="$min_segments" 'BEGIN { print ((s >= m && p >= w) ? "WARNING" : "OK") }')
row tcp_retransmit "$percent" percent "$status" "tcp_retransmit=$percent% ($resent of $sent segments sent in ${sample_seconds}s), warn_at=$retrans_warn% from $min_segments segments$apart"
if [ -n "$overflow2" ]; then
  new_overflows=$((overflow2 - ${overflow1:-$overflow2}))
  status=OK; [ "$new_overflows" -gt 0 ] && status=WARNING
  row tcp_listen_overflows "$new_overflows" connections "$status" "tcp_listen_overflows=$new_overflows in ${sample_seconds}s (a listening socket's accept queue full), since_boot=$overflow2"
fi
row tcp_established "${established:-0}" connections OK "tcp_established=${established:-0} (not graded)$apart"
if [ -r "$proc_after/net/sockstat" ]; then
  read -r inuse orphan tw < <(awk '$1 == "TCP:" { for (i = 2; i < NF; i += 2) v[$i] = $(i + 1); print v["inuse"] + 0, v["orphan"] + 0, v["tw"] + 0 }' "$proc_after/net/sockstat")
  row tcp_sockets "$inuse" sockets OK "tcp_sockets in_use=$inuse, time_wait=$tw, orphaned=$orphan (not graded)$apart"
fi
netfilter="$proc_after/sys/net/netfilter"
if [ -r "$netfilter/nf_conntrack_count" ] && [ -r "$netfilter/nf_conntrack_max" ]; then
  ct_count=$(tr -d ' \r\n' < "$netfilter/nf_conntrack_count"); ct_max=$(tr -d ' \r\n' < "$netfilter/nf_conntrack_max")
  drops2=$(conntrack_drops "$proc_after/net/stat/nf_conntrack")
  new_drops=$(( ${drops2:-0} - ${drops1:-${drops2:-0}} ))
  ct_percent=$(awk -v c="$ct_count" -v m="$ct_max" 'BEGIN { printf "%.2f", ((m > 0) ? c * 100 / m : 0) }')
  status=$(awk -v p="$ct_percent" -v w="$conntrack_warn" -v k="$conntrack_critical" 'BEGIN { print ((p >= k) ? "CRITICAL" : ((p >= w) ? "WARNING" : "OK")) }')
  [ "$status" = OK ] && [ "$new_drops" -gt 0 ] && status=WARNING
  if [ -n "$drops2" ]; then
    dropped="dropped_in_sample=$new_drops, dropped_since_boot=$drops2"
  else
    dropped="drops not read (this kernel has no /proc/net/stat/nf_conntrack; dmesg says 'table full')"
  fi
  row conntrack_table "$ct_percent" percent "$status" "conntrack_table=$ct_count of $ct_max ($ct_percent%), $dropped, warn_at=$conntrack_warn%, critical_at=$conntrack_critical%"
fi
printf ']\n'
