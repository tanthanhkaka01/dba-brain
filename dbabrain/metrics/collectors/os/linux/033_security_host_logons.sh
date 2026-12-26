#!/bin/bash
# SECURITY_HOST_LOGONS (Linux): who failed to log on over SSH, and from where.
#
#   source:<address>   the failed logons of the last HOST_LOGON_WINDOW_SECONDS (86400) from one address, the value their number
#
# The name typed is stored only when the account exists: people type their password into that field. sshd says "invalid user" of the
# others; they are counted and not shown.
#
# Read from the journal (sshd, and sshd-session of OpenSSH 9.8 and later), else from auth.log or secure. That takes root, or a login in adm or
# systemd-journal: another one is shown its own messages alone and no error, which would read as nobody trying, so it is one row 'unreadable'.
#
# Always LOGGING: a stale service account fails for months. Nothing is changed on the host. LOGON_LINES stands for the log in the tests.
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
window=${HOST_LOGON_WINDOW_SECONDS:-86400}
most=${HOST_LOGON_MAX_EVENTS:-5000}
now=$(date +%s); since=$((now - window))
may=$as_root
case " $(id -nG 2>/dev/null) " in *" adm "*|*" systemd-journal "*) may=yes ;; esac

printf '['
if [ -n "${LOGON_LINES+set}" ]; then lines=$LOGON_LINES; read_from=given
elif [ "$may" = no ]; then
  emit "source" "unreadable" "unreadable" "the log of sshd is not read: it takes root, adm or systemd-journal, and $me is none of them"
  emit "logons" "not read" "summary" "failed_logons=not read | window_seconds=$window | account=$me | root_access=$as_root"
  printf ']\n'; exit 0
elif command -v journalctl >/dev/null 2>&1 && [ -n "$(run journalctl -n 1 -q --no-pager 2>/dev/null)" ]; then
  read_from=journal
  # "1766630000.123456 host sshd[1]: Failed password ..." - the time first, in seconds.
  lines=$(run journalctl -q --no-pager -o short-unix --since "@$since" -t sshd -t sshd-session 2>/dev/null | grep -E 'Failed (password|publickey|keyboard-interactive)' | tail -n "$most")
else
  read_from=""
  for file in /var/log/auth.log /var/log/secure; do
    run test -r "$file" 2>/dev/null || continue
    read_from=$file
    # A syslog line has no year and its own clock: each is turned into seconds, and one that cannot be is left out.
    lines=$(run grep -hE 'sshd(-session)?\[[0-9]+\]: Failed (password|publickey|keyboard-interactive)' "$file" 2>/dev/null | tail -n "$most" | while IFS= read -r line; do
      case "$line" in [0-9][0-9][0-9][0-9]-*) at=${line%% *} ;; *) at=$(printf '%s' "$line" | awk '{print $1" "$2" "$3}') ;; esac
      at=$(date -d "$at" +%s 2>/dev/null) || continue
      [ "$at" -ge "$since" ] && printf '%s %s\n' "$at" "$line"
    done)
    break
  done
  if [ -z "$read_from" ]; then
    emit "source" "unreadable" "unreadable" "no journal and neither /var/log/auth.log nor /var/log/secure on this host"
    emit "logons" "not read" "summary" "failed_logons=not read | window_seconds=$window | account=$me | root_access=$as_root"
    printf ']\n'; exit 0
  fi
fi

total=$(printf '%s\n' "$lines" | grep -c 'Failed ')
while IFS='	' read -r address count accounts unknown ways began ended; do
  [ -n "$address" ] || continue
  emit "source:$address" "$count" "attempts" "kind=failed logon | source=$address | account=$accounts | names_no_account_has=$unknown | reason=$( [ "$unknown" = "$count" ] && echo 'no such account' || echo 'wrong password or key') | way=SSH $ways | first=$(date -u -d "@$began" +%Y-%m-%dT%H:%M:%SZ) | last=$(date -u -d "@$ended" +%Y-%m-%dT%H:%M:%SZ)"
done <<EOF
$(printf '%s\n' "$lines" | awk '
  function add(list, word) { return index("; " list ";", "; " word ";") ? list : list (list == "" ? "" : "; ") word }
  match($0, /Failed [a-z-]+ for /) {
    at = int($1); way = substr($0, RSTART + 7, RLENGTH - 12); rest = substr($0, RSTART + RLENGTH)
    bad = sub(/^(invalid|illegal) user /, "", rest)
    n = match(rest, / from [^ ]+ port [0-9]+/); if (!n) next
    name = substr(rest, 1, n - 1); split(substr(rest, n + 6), part, " "); from = part[1]
    if (!(from in count)) { order[++k] = from; began[from] = at }
    count[from]++; ended[from] = at; ways[from] = add(ways[from], way)
    if (bad) unknown[from]++; else { gsub(/[|;\t]/, " ", name); who[from] = add(who[from], name) } }
  END { for (i = 1; i <= k; i++) { a = order[i]; printf "%s\t%d\t%s\t%d\t%s\t%d\t%d\n", a, count[a], (who[a] == "" ? "none that exists" : who[a]), unknown[a] + 0, ways[a], began[a], ended[a] } }' | sort -t '	' -k2,2nr | head -200)
EOF
cut=no; [ "$total" -ge "$most" ] && cut=yes
emit "logons" "$total" "summary" "failed_logons=$total | window_seconds=$window | cut=$cut | read_from=$read_from | account=$me | root_access=$as_root"
printf ']\n'
