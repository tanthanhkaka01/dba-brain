#!/bin/bash
# SECURITY_HOST_SESSIONS (Linux): who is signed in to this host now, and which of them somebody left behind.
#
#   session:<account>#<terminal>#<signed in>   one session with a terminal; the value is the seconds since its last key
#   sessions                                   how many there are, how many can be root, and after how long this host ends one by itself
#
# The same question as on Windows (os/windows/036), with another answer: a session here holds no password that signs in elsewhere, but a terminal
# left open is one as that account, and with a forwarded agent (agent=yes) its keys can be used from here while it lasts. Always LOGGING.
# power: 'root' (uid 0), 'can be root' (in sudo, wheel, admin or docker), else 'ordinary'.
#
# Read from who, which reads /run/utmp. A distribution without that file has a who that prints nothing and ends with 0 (Ubuntu 26.04): every read there
# was "nobody", with somebody signed in. There systemd-logind is asked, and where neither can answer that is said. A session without a terminal - a
# tunnel, a copy, a program's own connection - is counted, not listed; the one this runs in is not counted.
# WHO stands for the output of who -u in the tests, LOGINCTL for that of loginctl show-session.
json_escape() { printf '%s' "$1" | tr -d '\000-\037' | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first=1
emit() {
  [ "$first" -eq 1 ] || printf ','
  first=0
  printf '{"metric_item":"%s","metric_value":"%s","metric_unit":"%s","status":"LOGGING","message":"%s"}' \
    "$(json_escape "$1")" "$(json_escape "$2")" "$(json_escape "$3")" "$(json_escape "$4")"
}
clean() { printf '%s' "$1" | tr '|\t' '  '; }
now=${NOW:-$(date +%s)}
count=0; strong=0; without=0
printf '['
if [ -n "${WHO+set}" ]; then table=$WHO; read=yes
elif [ -z "${LOGINCTL+set}" ] && { [ -e /run/utmp ] || [ -e /var/run/utmp ]; } && command -v who >/dev/null 2>&1; then
  table=$(LC_ALL=C who -u 2>/dev/null) && read=yes || read=no
elif [ -n "${LOGINCTL+set}" ] || loginctl list-sessions --no-legend >/dev/null 2>&1; then
  read=yes; table=""
  # One session after another, a line a fact and an empty one between them, turned into the lines who -u prints; '?' is an idle time not told.
  facts=${LOGINCTL-$(for id in $(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}'); do
    [ "$id" = "${XDG_SESSION_ID:-}" ] || loginctl show-session "$id" -p Name -p TTY -p RemoteHost -p Class -p State -p Leader -p Timestamp 2>/dev/null; echo; done)}
  while IFS='	' read -r account terminal leader from at; do
    [ -n "$account" ] || continue
    if [ "$terminal" = - ]; then without=$((without + 1)); continue; fi
    at=$(date -d "$at" '+%Y-%m-%d %H:%M' 2>/dev/null) || at="- -"
    table="$table$account $terminal $at ? $leader ($from)
"
  done <<EOF
$(printf '%s\n\n' "$facts" | awk -F= '
  function end() { if (f["Name"] != "" && f["Class"] ~ /^user/ && f["State"] != "closing")
      printf "%s\t%s\t%s\t%s\t%s\n", f["Name"], (f["TTY"] == "" ? "-" : f["TTY"]), (f["Leader"] == "" ? 0 : f["Leader"]), (f["RemoteHost"] == "" ? "at the console" : f["RemoteHost"]), f["Timestamp"]
    split("", f) }
  NF == 0 { end(); next } { f[$1] = substr($0, length($1) + 2) } END { end() }')
EOF
else read=no; fi
if [ "$read" = no ]; then
  emit "session" "unreadable" "unreadable" "neither who (there is no /run/utmp) nor loginctl answers here: who is signed in is not read"
  count="not read"
else
  # "anna  pts/0  2026-12-29 09:12 00:14  4711 (192.0.2.7)", or with "Dec 29 09:12" for the time: both are about, whatever LC_ALL says. The second
  # has no year: one that would be in the future was last year's. Idle is '.', HH:MM or 'old' (more than a day).
  while read -r account terminal day time idle pid from; do
    [ -n "$account" ] || continue
    case "$day" in
      [0-9][0-9][0-9][0-9]-*) since=$(date -d "$day $time" +%s 2>/dev/null) ;;
      *) day="$day $time"; time=$idle; idle=$pid; pid=${from%% *}; case "$from" in *' '*) from=${from#* } ;; *) from="" ;; esac
         since=$(date -d "$day $time" +%s 2>/dev/null)
         [ -n "$since" ] && [ "$since" -gt $((now + 86400)) ] && since=$(date -d "$day $time last year" +%s 2>/dev/null) ;;
    esac
    from=$(printf '%s' "$from" | sed 's/^ *//')
    case "$idle" in
      .) seconds=0 ;;
      *:*) h=${idle%%:*}; m=${idle##*:}; seconds=$(( 10#$h * 3600 + 10#$m * 60 )) ;;
      *) touched=$(stat -c %X "/dev/$terminal" 2>/dev/null); if [ -n "$touched" ]; then seconds=$((now - touched)); else seconds=86400; fi ;;
    esac
    if [ "$seconds" -ge 86400 ]; then left="$((seconds / 86400)) d $((seconds % 86400 / 3600)) h"; else left="$((seconds / 3600)) h $((seconds % 3600 / 60)) min"; fi
    uid=$(id -u "$account" 2>/dev/null); groups=" $(id -nG "$account" 2>/dev/null) "
    if [ "$uid" = 0 ]; then power=root; why="uid 0"
    else
      power=ordinary; why="in none of sudo, wheel, admin, docker"
      for group in sudo wheel admin docker; do case "$groups" in *" $group "*) power="can be root"; why="in the group $group"; break ;; esac; done
      [ -n "$uid" ] || { power="not known"; why="the account is not known here"; }
    fi
    [ "$power" = ordinary ] || [ "$power" = "not known" ] || strong=$((strong + 1))
    from=${from#(}; from=${from%)}
    agent=no
    if [ -r "/proc/$pid/environ" ] && tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null | grep -q '^SSH_AUTH_SOCK=/tmp/ssh-'; then agent=yes; fi
    count=$((count + 1))
    signed=$( [ -n "$since" ] && date -u -d "@$since" +%Y-%m-%dT%H:%M:%SZ || echo 'not known')
    emit "session:$account#$terminal#$signed" "$seconds" "seconds idle" "kind=terminal | account=$(clean "$account") | power=$power | state=open | left_for=$left | signed_in=$signed | from=$(clean "${from:-at the console}") | at=$terminal | agent=$agent | detail=$why"
  done <<EOF
$table
EOF
fi
ends=$( (. /etc/profile >/dev/null 2>&1; printf '%s' "${TMOUT:-}") 2>/dev/null )
if [ -n "$ends" ] && [ "$ends" != 0 ]; then ends="$((ends / 60)) min"; else ends=never; fi
emit "sessions" "$count" "summary" "can_be_root=$strong | without_a_terminal=$without | an_idle_terminal_ends_after=$ends | account=$(id -un 2>/dev/null)"
printf ']\n'
