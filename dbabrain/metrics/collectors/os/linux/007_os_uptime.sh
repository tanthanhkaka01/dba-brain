#!/bin/bash
# OS_UPTIME (Linux): the seconds since this boot began.
# When this boot began, by the journal: its first entry's time less how long the host had been up then. The wall clock less the up time is not that:
# it moves with the clock - 76 s further off a day on a host whose clock is set back daily - and /proc/uptime runs fast while the clock is slewed.
# Without a journal to read, /proc/uptime. OS_JOURNALCTL and OS_NOW_EPOCH stand for the journal and the clock in the tests.
json_escape() { printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g'; }
first_entry=$(${OS_JOURNALCTL:-journalctl} -b 0 -o json -q --no-pager 2>/dev/null | head -n 1)
wall=$(printf '%s' "$first_entry" | sed -n 's/.*"__REALTIME_TIMESTAMP" *: *"\([0-9]*\)[0-9]\{6\}".*/\1/p')
up=$(printf '%s' "$first_entry" | sed -n 's/.*"__MONOTONIC_TIMESTAMP" *: *"\([0-9]*\)".*/\1/p')
if [ -n "$wall" ] && [ -n "$up" ]; then
  uptime_seconds=$(( ${OS_NOW_EPOCH:-$(date +%s)} - (wall - up / 1000000) ))
  status="OK"
  message="System uptime is $uptime_seconds seconds, by the journal's first entry of this boot."
elif [ -r /proc/uptime ]; then
  uptime_seconds=$(awk '{printf "%d", $1}' /proc/uptime)
  status="OK"
  message="System uptime is $uptime_seconds seconds."
else
  uptime_seconds="UNKNOWN"
  status="UNKNOWN"
  message="/proc/uptime is not readable."
fi
printf '[{"metric_item":"uptime","metric_value":"%s","metric_unit":"seconds","status":"%s","message":"%s"}]\n' \
  "$(json_escape "$uptime_seconds")" "$status" "$(json_escape "$message")"
