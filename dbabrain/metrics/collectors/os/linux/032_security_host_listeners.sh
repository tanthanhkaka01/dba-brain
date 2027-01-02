#!/bin/bash
# SECURITY_HOST_LISTENERS (Linux): which ports this host listens on, on which addresses, held by which program.
#
# OS_TCP_PORT_STATUS asks whether the ports somebody named answer; a port nobody named was seen by nothing. Rows:
#
#   listen:<proto>:<port>       one a port below the range the kernel gives out by itself. The value is the widest scope it
#                               is bound to: any (every address), address (some of them) or loopback (this host alone)
#   dynamic:<proto>:<program>:<scope>   the ports inside that range (/proc/sys/net/ipv4/ip_local_port_range), one row a program
#                               and scope: the number is another one after each start, and a row a number would be news every time.
#                               A second such port of the same program and scope is not told apart; its number is in the message
#   published:<proto>:<port>    a port Docker publishes for a container: without its proxy there is no socket to see
#   owner:<proto>:<port>        the program again, on a row of its own, for the comparison of two reads: who holds a socket
#                               is read as root alone, and a login that loses its sudo must not turn into a change
#
# Listening is not reachable: let_in= in the message says who this host's own firewall lets in to the port, by the words of ufw, of firewalld, or
# of the rules of iptables where neither is on (IPv4's). That takes root; without it the answer is "not read". A rule with a condition that is
# not known here is never told as open. What Docker publishes passes beside all of them, unless its chain DOCKER-USER says otherwise. A firewall
# on the way is not read here. UDP has no listening state: a UDP socket bound to a port below the range is listed, one inside it is a client's
# and is counted only.
#
# Always LOGGING: an inventory. The comparison of two reads is SECURITY_HOST_LISTENERS_CHANGE. Nothing is changed on the host; sudo
# is used where the login already has it without a password, never asked for. A process id is in no row: it changes with a restart.
# SS_OUTPUT, DOCKER_OUTPUT, PORT_RANGE, UFW_OUTPUT, FIREWALLD_OUTPUT, IPTABLES_OUTPUT and DOCKER_USER_OUTPUT stand for the commands in the
# tests; nothing sets them on a host.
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

# --- what the firewall lets in --------------------------------------------------------------------------------------------
# One line a rule, in the order they count: allow|deny|unsure proto low high from; and one "default allow|deny".
from_ufw() { awk '
  /^Default:/ { print "default " ($2 == "allow" ? "allow" : "deny"); next }
  match($0, /[ \t](ALLOW|DENY|REJECT|LIMIT)( IN| OUT| FWD)?[ \t]/) {
    to = substr($0, 1, RSTART - 1); act = substr($0, RSTART, RLENGTH); from = substr($0, RSTART + RLENGTH)
    if (act ~ /OUT|FWD/) next
    sub(/#.*/, "", from); gsub(/\(v6\)/, "", from); sub(/ *\(.*$/, "", to); gsub(/^[ \t]+|[ \t]+$/, "", from); gsub(/^[ \t]+|[ \t]+$/, "", to)
    word = (act ~ /DENY|REJECT/) ? "deny" : "allow"; proto = "any"
    if (match(to, /\/(tcp|udp)$/)) { proto = substr(to, RSTART + 1); to = substr(to, 1, RSTART - 1) }
    if (from == "Anywhere") from = "any"; else if (from !~ /^[0-9a-fA-F.:\/]+$/) { word = "unsure"; from = "any" }
    if (to == "Anywhere") print word, proto, 0, 65535, from
    else if (to ~ /^[0-9,:]+$/) { m = split(to, each, ","); for (i = 1; i <= m; i++) { split(each[i], r, ":"); print word, proto, r[1], (r[2] == "" ? r[1] : r[2]), from } }
    else print "unsure", "any", 0, 65535, "any" }'; }
from_firewalld() { awk '
  BEGIN { print "default deny" }
  /^[^ \t]/ { from = "any"; if ($0 !~ /^service/) zone = "any"; from = zone; next }
  $1 == "target:" && $2 == "ACCEPT" { print "allow any 0 65535 any" }
  $1 == "interfaces:" { reached = NF > 1 }
  $1 == "sources:" { if (NF > 1 && !reached) { zone = ""; for (i = 2; i <= NF; i++) zone = zone (zone == "" ? "" : ",") $i } }
  $1 == "ports:" { m = split(zone, whose, ","); for (i = 2; i <= NF; i++) { split($i, p, "/"); split(p[1], r, "-"); for (k = 1; k <= m; k++) print "allow", p[2], r[1], (r[2] == "" ? r[1] : r[2]), whose[k] } }
  $1 == "rule" { print "unsure any 0 65535 any" }'; }
from_iptables() { awk '
  $1 == "-P" { print "default " ($3 == "ACCEPT" ? "allow" : "deny"); next }
  $1 != "-A" { next }
  { gsub(/--comment ("[^"]*"|[^ ]+)/, ""); proto = "any"; ports = "0:65535"; from = "any"; act = ""; odd = 0; skip = 0
    for (i = 3; i <= NF; i++) {
      if ($i == "-p") { proto = $(++i) } else if ($i == "-m" || $i == "--reject-with") { ++i }
      else if ($i == "--dport" || $i == "--dports") { ports = $(++i) } else if ($i == "-s") { from = $(++i); if (from == "0.0.0.0/0") from = "any" }
      else if ($i == "-i") { if ($(++i) == "lo") skip = 1; else odd = 1 }
      else if ($i == "--state" || $i == "--ctstate") { if ($(++i) !~ /NEW/) skip = 1 }
      else if ($i == "-j") { act = $(++i) } else odd = 1 }
    if (skip || proto ~ /icmp/ || act == "LOG") next
    word = (act == "ACCEPT") ? "allow" : (act == "DROP" || act == "REJECT") ? "deny" : "unsure"; if (odd) word = "unsure"
    m = split(ports, each, ","); for (i = 1; i <= m; i++) { split(each[i], r, ":"); print word, proto, r[1], (r[2] == "" ? r[1] : r[2]), from } }'; }
fw_state=unread; fw_by=none; fw_rules=""
if [ "$as_root" = yes ] || [ -n "${UFW_OUTPUT:-}${FIREWALLD_OUTPUT:-}${IPTABLES_OUTPUT:-}" ]; then
  if [ -n "${UFW_OUTPUT:-}${FIREWALLD_OUTPUT:-}${IPTABLES_OUTPUT:-}" ]; then ufw_said=${UFW_OUTPUT:-}; zones_said=${FIREWALLD_OUTPUT:-}; tables_said=${IPTABLES_OUTPUT:-}
  else
    ufw_said=""; zones_said=""; tables_said=""
    command -v ufw >/dev/null 2>&1 && ufw_said=$(run ufw status verbose 2>/dev/null)
    case "$ufw_said" in *"Status: active"*) ;; *)
      if command -v firewall-cmd >/dev/null 2>&1 && [ "$(run firewall-cmd --state 2>/dev/null)" = running ]; then
        for zone in $(run firewall-cmd --get-active-zones 2>/dev/null | awk '/^[^ \t]/ {print $1}'); do
          said=$(run firewall-cmd --zone="$zone" --list-all 2>/dev/null); zones_said="$zones_said$said
"
          for service in $(printf '%s\n' "$said" | sed -n 's/^ *services: *//p'); do zones_said="${zones_said}service $service
$(run firewall-cmd --info-service="$service" 2>/dev/null | grep -E '^ +ports:')
"; done
        done
      fi
      tables_said=$(run iptables -S INPUT 2>/dev/null) ;;
    esac
  fi
  case "$ufw_said" in *"Status: active"*) fw_state=on; fw_by=ufw; fw_rules=$(printf '%s\n' "$ufw_said" | from_ufw) ;; *)
    if [ -n "$zones_said" ]; then fw_state=on; fw_by=firewalld; fw_rules=$(printf '%s\n' "$zones_said" | from_firewalld)
    else
      fw_rules=$(printf '%s\n' "$tables_said" | from_iptables)
      # Rules of nftables' own, beside those iptables knows: that they are there is said, what they say is not read.
      own=0; [ -n "${IPTABLES_OUTPUT:-}" ] || own=$(run nft list ruleset 2>/dev/null | awk '/^table/ {t = $2 " " $3} /hook input/ && t !~ /^ip6? (filter|nat|mangle|raw|security)$/ {n++} END {print n + 0}')
      if [ "${own:-0}" -gt 0 ]; then fw_state=on; fw_by=nftables; fw_rules="unsure any 0 65535 any
$fw_rules"
      elif [ -z "$tables_said" ] || [ "$fw_rules" = "default allow" ]; then fw_state=off
      else fw_state=on; fw_by=iptables; fi
    fi ;;
  esac
fi
let_in() { # proto scope ports: the answer, or "port: answer; port: answer" where the ports of one row are let in differently
  [ "$2" = loopback ] && { echo "this host alone"; return; }
  case "$fw_state" in unread) echo "not read"; return ;; off) echo "every address: the firewall is off"; return ;; esac
  printf '%s\n' "$fw_rules" | awk -v p="$1" -v given="$3" -v by="$fw_by" '
    { word[NR] = $1; proto[NR] = $2; low[NR] = $3 + 0; high[NR] = $4 + 0; whom[NR] = $5; if ($1 == "default") base = $2 }
    function answer(n,  i, every, from, odd, shut, said) {
      from = ""
      for (i = 1; i <= NR; i++) {
        if (word[i] == "default" || !(proto[i] == "any" || proto[i] == p) || n < low[i] || n > high[i]) continue
        if (word[i] == "unsure") { odd = 1; continue }
        if (word[i] == "allow" && whom[i] == "any") { every = 1; break }
        if (word[i] == "allow") { if (index(" " from " ", " " whom[i] " ") == 0) from = from (from == "" ? "" : " ") whom[i]; continue }
        if (whom[i] == "any") { shut = 1; break }
        odd = 1
      }
      if (!shut && base == "allow") every = 1
      said = every ? "every address" : from != "" ? "from " from : shut ? "nobody: a rule blocks it" : "nobody: no rule"
      if (odd) said = (from != "" && !every ? said "; " : "") "not sure: a rule of " by " is not understood"
      return said
    }
    END { m = split(given, port, " "); same = 1
      for (k = 1; k <= m; k++) { said[k] = answer(port[k] + 0); if (said[k] != said[1]) same = 0 }
      if (same) { print said[1]; exit }
      for (k = 1; k <= m; k++) printf "%s%s: %s", (k > 1 ? "; " : ""), port[k], said[k]
      print "" }'
}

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
    key = inside ? "dynamic|" proto "|" (names == "" ? "?" : names ":" scope) : "listen|" proto "|" port
    if (!(key in seen)) { seen[key] = scope; order[++n] = key } else seen[key] = widest(seen[key], scope)
    where[key] = add(where[key], address); ports[key] = add(ports[key], port)
    m = split(names, each, " "); for (i = 1; i <= m; i++) held[key] = add(held[key], each[i])
  }
  END { for (i = 1; i <= n; i++) { k = order[i]; print k "|" seen[k] "|" where[k] "|" held[k] "|" ports[k] }; print "clients|" clients + 0 }')

unread=0; every=""; wide=""; open=""; unnamed=""
while IFS='|' read -r kind proto name scope where held ports; do
  case "$kind" in
    listen|dynamic) ;;
    *) continue ;;
  esac
  # By port and not by row: one Docker publishes is there twice, as the proxy that listens and as the container's, and is one port.
  every="$every$proto:$name
"; [ "$scope" = any ] && wide="$wide$proto:$name
"
  if [ -z "$held" ]; then unread=$((unread + 1)); fi
  if [ "$kind" = dynamic ] && [ "$name" = "?" ]; then unnamed="$unnamed $ports"; continue; fi
  let=$(let_in "$proto" "$scope" "$ports"); case "$let" in *"every address"*) open="$open$proto:$name
" ;; esac
  emit "$kind:$proto:$name" "$scope" "listener" \
    "protocol=$proto, port=$ports, scope=$scope, let_in=$let, program=${held:-not read}, addresses=$where"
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
    beside="every address: Docker opens it beside the firewall"
    if [ -n "${DOCKER_USER_OUTPUT:-}" ]; then own=$DOCKER_USER_OUTPUT; else own=$(run iptables -S DOCKER-USER 2>/dev/null); fi
    if [ "$fw_state" = unread ]; then beside="not read"
    elif printf '%s\n' "$own" | grep '^-A' | grep -qv -- '-A DOCKER-USER -j RETURN'; then beside="not sure: the chain DOCKER-USER has rules of its own"
    elif [ "$fw_state" = off ]; then beside="every address: the firewall is off"; fi
    # "0.0.0.0:8080->80/tcp, [::]:8080->80/tcp, 9000/tcp": what has no "->" is not published.
    while IFS='|' read -r proto port scope container inner; do
      [ -n "$proto" ] || continue
      every="$every$proto:$port
"; [ "$scope" = any ] && wide="$wide$proto:$port
"
      let=$beside; [ "$scope" = loopback ] && let="this host alone"; case "$let" in *"every address"*) open="$open$proto:$port
" ;; esac
      emit "published:$proto:$port" "$scope, $container" "listener" \
        "protocol=$proto, port=$port, scope=$scope, let_in=$let, program=container $container, container_port=$inner"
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
ports_in() { printf '%s' "$1" | sort -u | grep -c .; }
count=$(ports_in "$every"); any=$(ports_in "$wide"); reached=$(ports_in "$open")
emit "sections" "listen|dynamic@2|published|owner" "summary" "what this read is made of; @2: one row a program and scope, not a program"
emit "listeners" "$count" "summary" \
  "on_every_address=$any, let_in_from_every_address=$reached, firewall=$fw_state, firewall_by=$fw_by, dynamic_range=$low-$high, udp_client_sockets_not_listed=${clients:-0}, read_by=$read_by, account=$me, root_access=$as_root"
printf ']\n'
