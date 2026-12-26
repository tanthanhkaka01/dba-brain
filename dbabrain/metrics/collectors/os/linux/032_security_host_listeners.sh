#!/bin/bash
# SECURITY_HOST_LISTENERS (Linux): which ports this host listens on, on which addresses, held by which program.
#
# OS_TCP_PORT_STATUS asks whether the ports somebody named answer; a port nobody named was seen by nothing. Rows:
#
#   listen:<proto>:<port>       one a port below the range the kernel gives out by itself. The value is the widest scope it
#                               is bound to: any (every address), address (some of them) or loopback (this host alone)
#   dynamic:<proto>:<program>   the ports inside that range (/proc/sys/net/ipv4/ip_local_port_range), one row a program:
#                               the number is another one after each start, and a row a number would be news every time.
#                               A second such port of the same program is not told apart; its number is in the message
#   published:<proto>:<port>    a port Docker publishes for a container: without its proxy there is no socket to see
#   owner:<proto>:<port>        the program again, on a row of its own, for the comparison of two reads: who holds a socket
#                               is read as root alone, and a login that loses its sudo must not turn into a change
#
# Listening is not reachable: a firewall, here or on the way, may still refuse the caller, and that is not read here. UDP has no
# listening state: a UDP socket bound to a port below the range is listed, one inside it is a client's and is counted only.
#
# Always LOGGING: an inventory. The comparison of two reads is SECURITY_HOST_LISTENERS_CHANGE. Nothing is changed on the host; sudo
# is used where the login already has it without a password, never asked for. A process id is in no row: it changes with a restart.
# SS_OUTPUT, DOCKER_OUTPUT and PORT_RANGE stand for the commands in the tests; nothing sets them on a host.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first=1
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"LOGGING","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "$(json_escape "$4")"
}

me=$(id -un 2>/dev/null || echo unknown)
as_root=no
if [ "$(id -u)" -eq 0 ]; then as_root=yes; run() { "$@"; }
elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then as_root=yes; run() { sudo -n "$@"; }
else run() { "$@"; }
fi

range=${PORT_RANGE:-$(cat /proc/sys/net/ipv4/ip_local_port_range 2>/dev/null)}
low=$(printf '%s' "$range" | awk '{print $1}'); high=$(printf '%s' "$range" | awk '{print $2}')
low=${low:-32768}; high=${high:-60999}

# --- the sockets, as "proto address port program program ..." --------------------------------------------------------------
if [ -n "${SS_OUTPUT:-}" ]; then raw=$SS_OUTPUT; read_by=ss
elif command -v ss >/dev/null 2>&1; then raw=$(run ss -ltnup 2>/dev/null); read_by=ss
else raw=""; read_by="/proc/net"
fi
if [ "$read_by" = ss ]; then
  sockets=$(printf '%s\n' "$raw" | awk '
    $1 == "tcp" || $1 == "udp" {
      at = $5; n = match(at, /:[0-9]+$/); if (!n) next
      port = substr(at, n + 1); address = substr(at, 1, n - 1); gsub(/[\[\]]/, "", address); sub(/%.*/, "", address)
      names = ""; rest = $0
      while (match(rest, /\("[^"]+"/)) { name = substr(rest, RSTART + 2, RLENGTH - 3); rest = substr(rest, RSTART + RLENGTH)
        gsub(/[ ,|=]/, "_", name); if (index(" " names " ", " " name " ") == 0) names = names (names == "" ? "" : " ") name }
      print $1, address, port, names }')
else
  # No ss: the kernel own tables. Ports and addresses in hex, no program.
  sockets=$(for table in tcp tcp6 udp udp6; do [ -r "/proc/net/$table" ] && awk -v p="${table%6}" '
    function dec(h,  i, v) { v = 0; for (i = 1; i <= length(h); i++) v = v * 16 + index("0123456789ABCDEF", substr(h, i, 1)) - 1; return v }
    FNR > 1 && (p == "udp" || $4 == "0A") { split($2, at, ":"); a = at[1]
      if (a ~ /^0+$/) address = "0.0.0.0"
      else if (a ~ /7F$/ && length(a) == 8 || a == "00000000000000000000000001000000") address = "127.0.0.1"
      else if (length(a) == 8) address = dec(substr(a, 7, 2)) "." dec(substr(a, 5, 2)) "." dec(substr(a, 3, 2)) "." dec(substr(a, 1, 2))
      else address = "an-ipv6-address"
      print p, address, dec(at[2]) }' "/proc/net/$table"; done)
fi

printf '['
if [ "$read_by" = ss ] && [ -z "$raw" ]; then
  emit "listen" "unreadable" "unreadable" "ss is on this host and answered nothing as $me"
  emit "listeners" "unknown" "summary" "read_by=ss, account=$me, root_access=$as_root"
  printf ']\n'; exit 0
fi

# One line a port: proto|port or program|scope|addresses|programs|ports|kind
listed=$(printf '%s\n' "$sockets" | awk -v low="$low" -v high="$high" '
  function widest(a, b) { return (a == "any" || b == "any") ? "any" : (a == "address" || b == "address") ? "address" : "loopback" }
  function add(list, word) { return index(" " list " ", " " word " ") ? list : list (list == "" ? "" : " ") word }
  NF >= 3 {
    proto = $1; address = $2; port = $3 + 0
    scope = (address == "0.0.0.0" || address == "::" || address == "*") ? "any" : (address ~ /^127\./ || address == "::1" || address ~ /^::ffff:127\./) ? "loopback" : "address"
    names = ""; for (i = 4; i <= NF; i++) names = names (names == "" ? "" : " ") $i
    inside = (port >= low && port <= high)
    if (inside && proto == "udp") { clients++; next }
    key = inside ? "dynamic|" proto "|" (names == "" ? "?" : names) : "listen|" proto "|" port
    if (!(key in seen)) { seen[key] = scope; order[++n] = key } else seen[key] = widest(seen[key], scope)
    where[key] = add(where[key], address); ports[key] = add(ports[key], port)
    m = split(names, each, " "); for (i = 1; i <= m; i++) held[key] = add(held[key], each[i])
  }
  END { for (i = 1; i <= n; i++) { k = order[i]; print k "|" seen[k] "|" where[k] "|" held[k] "|" ports[k] }; print "clients|" clients + 0 }')

count=0; any=0; unread=0; unnamed=""
while IFS='|' read -r kind proto name scope where held ports; do
  case "$kind" in
    listen|dynamic) ;;
    *) continue ;;
  esac
  count=$((count + 1)); [ "$scope" = any ] && any=$((any + 1))
  if [ -z "$held" ]; then unread=$((unread + 1)); fi
  if [ "$kind" = dynamic ] && [ "$name" = "?" ]; then unnamed="$unnamed $ports"; continue; fi
  emit "$kind:$proto:$name" "$scope" "listener" \
    "protocol=$proto, port=$ports, scope=$scope, program=${held:-not read}, addresses=$where"
  if [ "$kind" = listen ] && [ -n "$held" ]; then owners="${owners:-}$proto:$name|$held
"; fi
done <<EOF
$listed
EOF
if [ -n "$unnamed" ]; then
  emit "dynamic" "unreadable" "unreadable" "$(printf '%s' "$unnamed" | wc -w | tr -d ' ') port(s) of the kernel's own range ($low-$high) whose program is not read as $me: ports$unnamed"
fi
if [ "$unread" -gt 0 ]; then
  emit "owner" "unreadable" "unreadable" "the program of $unread port(s) is not read: it takes root, and $me has no sudo without a password"
else
  while IFS='|' read -r at held; do
    [ -n "$at" ] && emit "owner:$at" "$held" "owner" "the program that holds $at"
  done <<EOF
${owners:-}
EOF
fi

# --- what Docker publishes --------------------------------------------------------------------------------------------------
if [ -n "${DOCKER_OUTPUT:-}" ] || command -v docker >/dev/null 2>&1; then
  if [ -n "${DOCKER_OUTPUT:-}" ]; then published=$DOCKER_OUTPUT; told=0
  else published=$(run docker ps --format '{{.Names}}|{{.Ports}}' 2>/dev/null); told=$?
  fi
  if [ "$told" -ne 0 ]; then
    emit "published" "unreadable" "unreadable" "docker is on this host and does not answer $me"
  else
    # "0.0.0.0:8080->80/tcp, [::]:8080->80/tcp, 9000/tcp": what has no "->" is not published.
    while IFS='|' read -r proto port scope container inner; do
      [ -n "$proto" ] || continue
      count=$((count + 1)); [ "$scope" = any ] && any=$((any + 1))
      emit "published:$proto:$port" "$scope, $container" "listener" \
        "protocol=$proto, port=$port, scope=$scope, program=container $container, container_port=$inner"
    done <<EOF
$(printf '%s\n' "$published" | awk -F'|' '
  { m = split($2, each, /, */)
    for (i = 1; i <= m; i++) { if (split(each[i], side, "->") < 2) continue
      split(side[2], to, "/"); at = side[1]; k = match(at, /:[0-9-]+$/); port = substr(at, k + 1); address = substr(at, 1, k - 1)
      scope = (address == "0.0.0.0" || address == "::" || address == "[::]" || address == "") ? "any" : (address ~ /^127\./ || address == "[::1]") ? "loopback" : "address"
      key = to[2] "|" port "|" $1 "|" to[1]
      if (!(key in seen)) { order[++n] = key; seen[key] = scope } else if (scope == "any") seen[key] = "any" } }
  END { for (i = 1; i <= n; i++) { split(order[i], p, "|"); print p[1] "|" p[2] "|" seen[order[i]] "|" p[3] "|" p[4] } }')
EOF
  fi
fi

clients=$(printf '%s\n' "$listed" | sed -n 's/^clients|//p')
emit "listeners" "$count" "summary" \
  "on_every_address=$any, dynamic_range=$low-$high, udp_client_sockets_not_listed=${clients:-0}, read_by=$read_by, account=$me, root_access=$as_root"
printf ']\n'
