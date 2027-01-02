#!/bin/bash
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
value="UNKNOWN"
status="UNKNOWN"
message="No supported time sync status command was found."
if command -v timedatectl >/dev/null 2>&1; then
  value=$(timedatectl show -p NTPSynchronized --value 2>/dev/null || true)
  if [ "$value" = "yes" ]; then status="OK"; elif [ "$value" = "no" ]; then status="WARNING"; else status="UNKNOWN"; fi
  message="timedatectl NTPSynchronized is ${value:-UNKNOWN}."
elif command -v chronyc >/dev/null 2>&1; then
  # chronyc answers while unsynchronised too: its Leap status says which (2.1.0).
  leap=$(chronyc tracking 2>/dev/null | sed -n 's/^Leap status *: *//p')
  if [ -z "$leap" ]; then value="unsynchronized"; status="WARNING"; message="chronyc tracking failed."
  elif [ "$leap" = "Not synchronised" ]; then value="unsynchronized"; status="WARNING"; message="chronyc Leap status is Not synchronised."
  else value="synchronized"; status="OK"; message="chronyc Leap status is ${leap}."; fi
elif command -v ntpq >/dev/null 2>&1; then
  if ntpq -p >/dev/null 2>&1; then value="synchronized"; status="OK"; message="ntpq peers query succeeded."; else value="unsynchronized"; status="WARNING"; message="ntpq peers query failed."; fi
fi
printf '[{"metric_item":"time_sync","metric_value":"%s","metric_unit":"status","status":"%s","message":"%s"}' \
  "$(json_escape "$value")" "$status" "$(json_escape "$message")"

# clock_steps: how far, how often and when this clock was found wrong or set in the last OS_CLOCK_STEP_WINDOW_SECONDS (86400), as the time service
# wrote it down. A clock set back 76 s at one minute of every day is right again minutes later, and a read each hour met it twice in four days (2.11).
# chrony names the amount ("System clock wrong by", "was stepped by"), and a jump without one; ntpd and ntpdate their steps; systemd-timesyncd that
# time jumped back. Not graded: OS_CLOCK grades the clock itself. TIME_LINES stands for the journal in the tests.
window=${OS_CLOCK_STEP_WINDOW_SECONDS:-86400}
least=${OS_CLOCK_STEP_LEAST_SECONDS:-1}
if [ "$(id -u)" -eq 0 ]; then run() { "$@"; }; may=yes
elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then run() { sudo -n "$@"; }; may=yes
else run() { "$@"; }; may=no; case " $(id -nG 2>/dev/null) " in *" adm "*|*" systemd-journal "*) may=yes ;; esac; fi
if [ -n "${TIME_LINES+set}" ]; then lines=$TIME_LINES
elif [ "$may" = yes ] && command -v journalctl >/dev/null 2>&1; then
  lines=$(run journalctl -q --no-pager -o short-unix --since "-${window} seconds" -t chronyd -t ntpd -t ntpdate -t systemd-timesyncd 2>/dev/null)
else
  printf ',{"metric_item":"clock_steps","metric_value":"not read","metric_unit":"unreadable","status":"LOGGING","message":"what the time service wrote down is not read: it takes the journal, and root, adm or systemd-journal"}]\n'
  exit 0
fi
said=$(printf '%s\n' "$lines" | awk -v least="$least" '
  { amount = "" }
  match($0, /(wrong by|stepped by|[Tt]ime stepped|step(ping)? time .* offset|time reset|clock step) +[-+]?[0-9]+(\.[0-9]+)?/) {
    part = substr($0, RSTART, RLENGTH); match(part, /[-+]?[0-9]+(\.[0-9]+)?$/); amount = substr(part, RSTART) + 0 }
  /time jump detected|jumped backwards/ { jumps++; if (!at) at = int($1) }
  amount != "" { size = amount < 0 ? -amount : amount; if (size < least) next
    steps++; if (size > most) { most = size; worst = amount; at_worst = int($1) } last = int($1) }
  END { printf "%d %d %s %d %d", steps, jumps, (steps ? worst : 0), at_worst ? at_worst : at, last }')
read -r steps jumps worst when last <<EOF
$said
EOF
utc() { [ "${1:-0}" -gt 0 ] 2>/dev/null && date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ || printf 'none'; }
status=OK; [ "$((steps + jumps))" -gt 0 ] && status=LOGGING
printf ',{"metric_item":"clock_steps","metric_value":"%s","metric_unit":"seconds","status":"%s","message":"%s"}]\n' "$worst" "$status" \
  "clock_steps=$steps, jumps=$jumps, largest_seconds=$worst, at=$(utc "$when"), window_seconds=$window, from=the time service's own log (not graded: OS_CLOCK grades the clock)"
