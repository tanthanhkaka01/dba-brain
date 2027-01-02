#!/bin/bash
# SECURITY_HOST_CONNECTIONS (Linux): where this host calls out to, and which program does.
#
#   public:<program>:<address>:<port>   the connections this host opened to an address that is no private one: the internet, or another site
#   private:<program>:<port>            those it opened to private addresses on that port: how many, to how many hosts, the first of them named
#   connections                         how many it opened and how many it took, and which addresses are watched
#
# The same question as on Windows (os/windows/039): SECURITY_HOST_LISTENERS says where a host can be reached, and a program that calls out
# opens no port. A connection is this host's own when its local port is none the host listens on; those it took are its listeners' and are
# counted only, and so are those to itself. Read with ss -tan, every state: a call that is only being tried is one all the same.
#
# A container's connections are this host's too: its program is named with the container it is in ("python in container web"). What cannot be
# entered is a row "containers" that says so, never a nought.
#
# Graded - WARNING: a connection to an address HOST_WATCHED_ADDRESSES names (addresses, and IPv4 networks as 203.0.113.0/24, parted by spaces
# or commas; the word none, as shipped, for nobody). Every other row is LOGGING. What is read is this moment's. Which program holds a socket of another account takes
# root: without it the program is 'not read', and the row is there all the same. SS stands for the output of ss -H -tanp in the tests,
# and CONTAINER_SS for a folder of one such output a container.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first=1
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"%s","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "${5:-LOGGING}" "$(json_escape "$4")"
}
number() {
  # An IPv4 address as one number; nothing for anything else.
  local a b c d rest
  IFS=. read -r a b c d rest <<<"$1"
  case "$a$b$c$d" in ''|*[!0-9]*) return 1 ;; esac
  [ -z "$rest" ] && [ -n "$d" ] || return 1
  echo $(( (10#$a << 24) + (10#$b << 16) + (10#$c << 8) + 10#$d ))
}
inside() {
  # Is the address the one named, or inside the IPv4 network named as a.b.c.d/n?
  local address=$1 network=$2 one base bits
  case "$network" in */*) ;; *) [ "$address" = "$network" ]; return ;; esac
  bits=${network##*/}; one=$(number "$address") || return 1; base=$(number "${network%/*}") || return 1
  case "$bits" in ''|*[!0-9]*) return 1 ;; esac
  [ "$bits" -le 32 ] || return 1
  [ $(( one >> (32 - bits) )) -eq $(( base >> (32 - bits) )) ]
}
reach() {
  # itself, private or public: 10/8, 172.16/12, 192.168/16, 169.254/16 and 100.64/10 are private, fc00::/7 and fe80::/10 too.
  local network
  case "$1" in 127.*|::1) echo itself; return ;; fc*|fd*|fe8*|fe9*|fea*|feb*) echo private; return ;; esac
  for network in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10; do inside "$1" "$network" && { echo private; return; }; done
  echo public
}
me=$(id -un 2>/dev/null || echo unknown)
watched=$(echo $(printf '%s' "${HOST_WATCHED_ADDRESSES:-none}" | tr ',A-Z' ' a-z' | sed 's/\bnone\b//g'))
printf '['
as_root=no; run() { "$@"; }
if [ "$(id -u)" -eq 0 ]; then as_root=yes
elif [ -z "${SS+set}" ] && command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then as_root=yes; run() { sudo -n "$@"; }; fi
if [ -n "${SS+set}" ]; then table=$SS; read=yes
elif command -v ss >/dev/null 2>&1; then
  table=$(run ss -H -tanp 2>/dev/null)
  [ -n "$table" ] && read=yes || read=no
else read=no; fi
if [ "$read" = no ]; then
  emit "connections" "unreadable" "unreadable" "ss is not here, or answers nothing: where this host calls is not read"
  printf ']\n'; exit 0
fi
declare -A count hosts kinds programs ports
opened=0; taken=0; itself=0; networks=0
count_table() {
  # The lines of ss, on stdin, of one network: the host's own ($1 empty), or a container's ($1 says whose). What listens and which addresses
  # are its own are asked of that network alone: a port the host listens on says nothing of a container's.
  local -A listening=() own=()
  local calls="" state mine peer rest port address to program remote kind key
  while read -r state _ _ mine peer rest; do
    [ -n "$peer" ] || continue
    port=${mine##*:}; address=${mine%:*}; address=${address#[}; address=${address%]}; address=${address%%\%*}; address=${address#::ffff:}
    case "$state" in LISTEN) listening[$port]=1; continue ;; esac
    own[$address]=1
    to=${peer%:*}; to=${to#[}; to=${to%]}; to=${to%%\%*}; to=${to#::ffff:}
    # One that has just ended is still listed for a minute, with no program left to name: said as on Windows, for it is not unread.
    program="not read"; [ "$state" = TIME-WAIT ] && program="a connection just ended"
    case "$rest" in *'users:(("'*) program=${rest#*users:((\"}; program=${program%%\"*} ;; esac
    calls="$calls$port|$to|${peer##*:}|$program${1:+ in $1}
"
  done
  while IFS='|' read -r port to remote program; do
    [ -n "$to" ] || continue
    if [ -n "${listening[$port]:-}" ]; then taken=$((taken + 1)); continue; fi
    kind=$(reach "$to")
    if [ "$kind" = itself ] || [ -n "${own[$to]:-}" ]; then itself=$((itself + 1)); continue; fi
    opened=$((opened + 1))
    if [ "$kind" = public ]; then key="public:$program:$to:$remote"; else key="private:$program:$remote"; fi
    count[$key]=$(( ${count[$key]:-0} + 1 )); kinds[$key]=$kind; programs[$key]=$program; ports[$key]=$remote
    case " ${hosts[$key]:-} " in *" $to "*) ;; *) hosts[$key]="${hosts[$key]:-}${hosts[$key]:+ }$to" ;; esac
  done <<EOF
$calls
EOF
}
count_table "" <<EOF
$table
EOF
# Every other network of this host: a container has one of its own, and ss on the host shows none of what is in it. They are the kernel's
# (lsns), whoever made them; docker and podman are asked for the names alone. Root enters one, reads it with the host's own ss and leaves.
if [ -n "${CONTAINER_SS+set}" ]; then
  for file in "$CONTAINER_SS"/*; do [ -f "$file" ] && { networks=$((networks + 1)); count_table "container ${file##*/}" < "$file"; }; done
elif [ -z "${SS+set}" ]; then
  engines=""; for one in docker podman; do command -v "$one" >/dev/null 2>&1 && engines="$engines $one"; done
  if [ "$as_root" = no ] || ! command -v nsenter >/dev/null 2>&1; then
    [ -n "$engines" ] && emit "containers" "unreadable" "unreadable" "where the containers of this host call is not read: it takes root and nsenter, and $me has not both"
  else
    declare -A named; listed=""; closed=0
    here=$(run readlink /proc/self/ns/net); here=${here//[!0-9]/}
    for engine in $engines; do
      ids=$(run timeout 15 "$engine" ps -q 2>/dev/null </dev/null); [ -n "$ids" ] || continue
      while read -r pid name; do
        net=$(run readlink "/proc/$pid/ns/net" </dev/null); net=${net//[!0-9]/}
        [ -n "$net" ] || continue
        [ -n "${named[$net]:-}" ] || listed="$listed$net $pid
"
        named[$net]="${named[$net]:-}${named[$net]:+, }${name#/}"
      done <<EOF
$(run timeout 15 "$engine" inspect -f '{{.State.Pid}} {{.Name}}' $ids 2>/dev/null </dev/null)
EOF
    done
    every=$(run lsns -n -t net -o NS,PID 2>/dev/null </dev/null)
    while read -r net pid _; do
      [ -n "$pid" ] && [ "$net" != "$here" ] || continue
      inner=$(run nsenter -t "$pid" -n ss -H -tanp 2>/dev/null </dev/null) || { closed=$((closed + 1)); continue; }
      [ -n "$inner" ] || continue
      networks=$((networks + 1))
      if [ -n "${named[$net]:-}" ]; then whose="container ${named[$net]}"; else whose="the network of $(cat "/proc/$pid/comm" 2>/dev/null || echo "process $pid")"; fi
      count_table "$whose" <<EOF
$inner
EOF
    done <<EOF
${every:-$listed}
EOF
    [ "$closed" -eq 0 ] || emit "containers" "unreadable" "unreadable" "where $closed network(s) of this host's containers call is not read: they ended meanwhile, or did not let $me in"
  fi
fi
seen=0; publics=""
while IFS= read -r key; do
  [ -n "$key" ] || continue
  kind=${kinds[$key]}; remote=${ports[$key]}; program=${programs[$key]}
  if [ "$kind" = public ]; then detail="an address outside the private ranges"; else detail="private addresses"; fi
  named=""; n=0
  for to in ${hosts[$key]}; do
    n=$((n + 1))
    for one in $watched; do inside "$to" "$one" && { named="$named${named:+ }$to"; break; }; done
    [ "$kind" = public ] && case " $publics " in *" $to "*) ;; *) publics="$publics $to" ;; esac
  done
  status=LOGGING
  if [ -n "$named" ]; then status=WARNING; seen=$((seen + 1)); detail="an address HOST_WATCHED_ADDRESSES names: find the program and what started it, before anything else on this host"; fi
  shown=$(printf '%s\n' ${hosts[$key]} | sort | head -n 8 | tr '\n' ' '); shown=${shown% }
  [ "$n" -gt 8 ] && shown="$shown and $((n - 8)) more"
  emit "$key" "${count[$key]}" "connections" "kind=$kind | program=$program | to=$shown | port=$remote | connections=${count[$key]} | hosts=$n | watched=${named:-no} | detail=$detail" "$status"
done <<EOF
$(printf '%s\n' "${!count[@]}" | sort)
EOF
emit "connections" "$opened" "summary" "opened=$opened | taken=$taken | to_itself=$itself | public_addresses=$(printf '%s\n' $publics | grep -c .) | watched=${watched:-none named} | watched_seen=$seen | networks_of_containers=$networks | read_by=ss | account=$me"
printf ']\n'
