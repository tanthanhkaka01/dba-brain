#!/bin/bash
# SECURITY_HOST_LOGONS (Linux): who failed to log on over SSH, and from where.
#
#   source:<address>   the failed logons of the last HOST_LOGON_WINDOW_SECONDS (86400) from one address, the value their number
#
# The name typed is stored only when the account exists: people type their password into that field. sshd says "invalid user" of the
# others; how many different ones there were is counted, and none is shown.
#
# A host that takes keys alone writes no "Failed" line: sshd says "Invalid user", or that a connection was closed or disconnected by an "authenticating user",
# or that a key is not taken from this address. Such a connection is one refusal, unless the same one was let in later or has "Failed" lines, which count
# by themselves. In 30 days one host had 95 of these and none of the other (2.11).
# A connection is its process number with its port: Linux gives a number out again, and days later an "Accepted" of another connection under the same one
# took the refusal back. The lines without a port belong to the connection of that number an hour around them.
#
# Read from the journal (sshd, and sshd-session of OpenSSH 9.8 and later), else from auth.log or secure. That takes root, or a login in adm or
# systemd-journal: another one is shown its own messages alone and no error, which would read as nobody trying, so it is one row 'unreadable'.
#
# by_hour is how many in each hour, UTC (<hour>x<times>): each read looks a day back and the next one an hour later, and a page that adds them up
# counts each hour once.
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
now=$(date +%s); since=$((now - window)); oldest=""
# The lines that say somebody was refused, and the one that takes it back.
told='Failed (password|publickey|keyboard-interactive)|Invalid user |(authenticating|invalid) user |not allowed because|not from a permitted host|[Rr]efused by key options|maximum authentication attempts|Accepted '
# A connection let in counts only where the same one was refused something first: a host that a program signs in to thousands of times a day filled the
# limit with those, and the refusals before them were cut off.
of_the_refused() { awk '!match($0, /sshd(-session)?\[[0-9]+\]: /) { next } { pid = substr($0, RSTART, RLENGTH); said = substr($0, RSTART + RLENGTH) }
  said ~ /^Accepted / { if (pid in refused) { print; delete refused[pid] }; next } { refused[pid] = 1; print }' | tail -n "$most"; }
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
  oldest=$(run journalctl -q --no-pager -o short-unix 2>/dev/null | head -n 1 | cut -d. -f1)
  lines=$(run journalctl -q --no-pager -o short-unix --since "@$since" -t sshd -t sshd-session 2>/dev/null | grep -E "$told" | of_the_refused)
else
  read_from=""
  for file in /var/log/auth.log /var/log/secure; do
    run test -r "$file" 2>/dev/null || continue
    read_from=$file
    line=$(run head -n 1 "$file" 2>/dev/null)
    case "$line" in [0-9][0-9][0-9][0-9]-*) oldest=${line%% *} ;; *) oldest=$(printf '%s' "$line" | awk '{print $1" "$2" "$3}') ;; esac
    oldest=$(date -d "$oldest" +%s 2>/dev/null)
    # A syslog line has no year and its own clock: each is turned into seconds, and one that cannot be is left out.
    lines=$(run grep -hE "sshd(-session)?\[[0-9]+\]: .*($told)" "$file" 2>/dev/null | of_the_refused | while IFS= read -r line; do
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

total=0
while IFS='	' read -r address count accounts unknown ways began ended by_hour reasons; do
  [ -n "$address" ] || continue
  total=$((total + count)); [ "$ways" = - ] && ways=""
  emit "source:$address" "$count" "attempts" "kind=failed logon | source=$address | account=$accounts | names_no_account_has=$unknown | reason=$reasons | way=SSH${ways:+ $ways} | first=$(date -u -d "@$began" +%Y-%m-%dT%H:%M:%SZ) | last=$(date -u -d "@$ended" +%Y-%m-%dT%H:%M:%SZ) | by_hour=$by_hour"
done <<EOF
$(printf '%s\n' "$lines" | awk '
  function add(list, word) { return index("; " list ";", "; " word ";") ? list : list (list == "" ? "" : "; ") word }
  # The hour of an epoch as text: mawk has no strftime, and a date for each hour of each address would be thousands of processes.
  function hour_of(at,   h, z, era, day, year, rest, mp, month) {
    h = int(at / 3600); z = int(h / 24) + 719468; era = int(z / 146097); day = z - era * 146097
    year = int((day - int(day / 1460) + int(day / 36524) - int(day / 146096)) / 365); rest = day - (365 * year + int(year / 4) - int(year / 100))
    mp = int((5 * rest + 2) / 153); month = mp < 10 ? mp + 3 : mp - 9
    return sprintf("%04d-%02d-%02dT%02d", year + era * 400 + (month <= 2), month, rest - int((153 * mp + 2) / 5) + 1, h % 24) }
  function refuse(at, from, name, bad, way, why,   hour) {
    if (!(from in count)) { order[++k] = from; began[from] = at }
    if (at < began[from]) began[from] = at
    if (at > ended[from]) ended[from] = at
    hour = hour_of(at); if (!((from, hour) in hourly)) hours[from] = hours[from] (hours[from] == "" ? "" : ";") hour
    hourly[from, hour]++
    count[from]++; if (way != "") ways[from] = add(ways[from], way); reasons[from] = add(reasons[from], why)
    if (bad) { if (!((from, name) in guessed)) { guessed[from, name] = 1; unknown[from]++ } } else { gsub(/[|;\t]/, " ", name); who[from] = add(who[from], name) } }
  !match($0, /sshd(-session)?\[[0-9]+\]: /) { next }
  { at = int($1); number = substr($0, RSTART, RLENGTH); said = substr($0, RSTART + RLENGTH); sub(/^error: /, "", said)
    port = match(said, / port [0-9]+( ssh2.*| \[preauth\])?$/) ? substr(said, RSTART + 6) + 0 : 0
    if (!(number in turn) || at - last[number] > 3600 || (port && ports[number] && port != ports[number])) { turn[number]++; ports[number] = 0 }
    if (port) ports[number] = port
    last[number] = at; pid = number turn[number] }
  said ~ /^Accepted / { let_in[pid] = 1; next }
  match(said, /^Failed [a-z-]+ for /) {
    way = substr(said, 8, RLENGTH - 12); rest = substr(said, RLENGTH + 1); bad = sub(/^(invalid|illegal) user /, "", rest)
    n = match(rest, / from [^ ]+ port [0-9]+/); if (!n) next
    split(substr(rest, n + 6), part, " "); failed[pid] = 1
    refuse(at, part[1], substr(rest, 1, n - 1), bad, way, bad ? "no such account" : "wrong password or key"); next }
  said ~ /not from a permitted host|[Rr]efused by key options/ { why[pid] = "a key that is not taken from there"; next }
  match(said, /^User .* from [^ ]+ not allowed because/) {
    rest = substr(said, 6, RLENGTH - 5); n = match(rest, / from [^ ]+ not allowed because/); split(substr(rest, n + 6), part, " ")
    held[pid] = part[1]; name[pid] = substr(rest, 1, n - 1); why[pid] = "the account may not sign in over SSH"; if (!(pid in seen)) { seen[pid] = at; row[++p] = pid }; next }
  match(said, /^Invalid user .* from [^ ]+/) {
    rest = substr(said, 14, RLENGTH - 13); n = match(rest, / from [^ ]+$/); held[pid] = substr(rest, n + 6); name[pid] = substr(rest, 1, n - 1); nobody[pid] = 1
    if (!(pid in seen)) { seen[pid] = at; row[++p] = pid }; next }
  match(said, /(authenticating|invalid) user .* [^ ]+ port [0-9]+/) {
    rest = substr(said, RSTART, RLENGTH); if (sub(/^invalid user /, "", rest)) nobody[pid] = 1; else sub(/^authenticating user /, "", rest)
    n = match(rest, / [^ ]+ port [0-9]+$/); split(substr(rest, n + 1), part, " "); held[pid] = part[1]; if (!(pid in name)) name[pid] = substr(rest, 1, n - 1)
    if (!(pid in seen)) { seen[pid] = at; row[++p] = pid } }
  END {
    for (i = 1; i <= p; i++) { a = row[i]; if (!(a in let_in) && !(a in failed))
      refuse(seen[a], held[a], name[a], a in nobody, "", (a in nobody) ? "no such account" : (a in why) ? why[a] : "no key or password that is taken") }
    for (i = 1; i <= k; i++) { a = order[i]; n = split(hours[a], part, ";"); said = ""
      for (j = 1; j <= n; j++) said = said (j > 1 ? ";" : "") part[j] "x" hourly[a, part[j]]
      printf "%s\t%d\t%s\t%d\t%s\t%d\t%d\t%s\t%s\n", a, count[a], (who[a] == "" ? "none that exists" : who[a]), unknown[a] + 0, (ways[a] == "" ? "-" : ways[a]), began[a], ended[a], said, reasons[a] } }' | sort -t '	' -k2,2nr | head -200)
EOF
# How much of the window the log still holds: a journal that is cut every few hours says nothing of the hours before.
covers=$window; case "$oldest" in ''|*[!0-9]*) ;; *) [ "$oldest" -gt "$since" ] && covers=$((now - oldest)) ;; esac
cut=no; [ "$(printf '%s\n' "$lines" | grep -c .)" -ge "$most" ] && cut=yes
emit "logons" "$total" "summary" "failed_logons=$total | window_seconds=$window | covers_seconds=$covers | by_hour=yes | cut=$cut | read_from=$read_from | account=$me | root_access=$as_root"
printf ']\n'
