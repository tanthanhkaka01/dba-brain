#!/bin/bash
# HOST_RESTART (Linux): every start of the host in the last OS_RESTART_LOOKBACK_HOURS (24), each one an
# event row - when it went down, when it came back, who or what asked - the Windows script's rows.
#
# The operator, 2026-12-11: a host that restarted showed as "Connection failed" on metric after metric,
# and nothing said "the host restarted, from when to when, by whom". Every restart is CRITICAL: whether
# it was planned cannot be read.
#
# What is read, and only that (nothing guessed):
# - the boots: journalctl --list-boots (UTC) - each boot's first entry is when it came up, the boot
#   before it's last entry when that one went down. The current boot's start is /proc/stat's btime,
#   which every login can read: a journal that is not persistent, or not readable by this login (it
#   needs root, adm or systemd-journal), holds no earlier boot, and then "down" is said to be unknown.
# - how it went down, from the last lines of the boot before: a clean shutdown leaves systemd's
#   shutdown targets or "Journal stopped"; without them it ended unexpectedly (power, crash, reset).
# - who asked: sudo's COMMAND= with reboot / shutdown / poweroff / halt / init / systemctl, its user;
#   else systemd-logind's "System is rebooting / powering down"; else unattended-upgrades' reboot.
# One row per start: metric_item restart:<up, UTC>, metric_unit event, status CRITICAL, the facts as
# key=value pairs; the collector stores an event once. A summary row says the last boot and the count.
# OS_NOW_EPOCH, OS_PROC_STAT and OS_JOURNALCTL stand for the clock, /proc/stat and journalctl in the
# tests; nothing sets them on a host.
json_escape() { printf '%s' "$1" | tr '\t\r\n' '   ' | sed 's/\\/\\\\/g; s/"/\\"/g' | tr -d '\000-\037'; }
clean() { printf '%s' "$1" | tr ';\r\n\t' ',   ' | sed 's/^ *//; s/ *$//'; }
utc() { date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ; }
now=${OS_NOW_EPOCH:-$(date +%s)}
lookback_hours=${OS_RESTART_LOOKBACK_HOURS:-24}
proc_stat=${OS_PROC_STAT:-/proc/stat}
journal=${OS_JOURNALCTL:-journalctl}
since=$(( now - ${lookback_hours%.*} * 3600 ))
btime=$(awk '/^btime /{print $2}' "$proc_stat" 2>/dev/null)
if [ -z "$btime" ]; then
  printf '[{"metric_item":"boot","metric_value":"UNKNOWN","metric_unit":"summary","status":"UNKNOWN","message":"%s"}]\n' \
    "$(json_escape "$proc_stat holds no btime: the boot time cannot be read.")"
  exit 0
fi
login=$(id -un 2>/dev/null || echo unknown)

# The boots the journal lists: "<first epoch> <last epoch> <boot id>" a line, oldest first.
boots=$("$journal" --list-boots --no-pager --utc -q 2>/dev/null | sed 's/—/ /g' | awk '
  $1 ~ /^-?[0-9]+$/ && NF >= 10 { print $2, $4" "$5, $8" "$9 }' | while read -r id first_d first_t last_d last_t; do
    first=$(date -u -d "$first_d $first_t UTC" +%s 2>/dev/null) || continue
    last=$(date -u -d "$last_d $last_t UTC" +%s 2>/dev/null) || continue
    echo "$first $last $id"
  done)

rows=()
count=0
event() {  # up, down ("" unknown), facts
  local up=$1 down=$2 facts=$3 value="" pairs
  pairs="kind=host; down=$( [ -n "$down" ] && utc "$down" || echo unknown); up=$(utc "$up")"
  if [ -n "$down" ]; then value=$(( up - down )); pairs="$pairs; down_seconds=$value"; fi
  pairs="$pairs; $facts"
  rows+=("{\"metric_item\":\"restart:$(utc "$up")\",\"metric_value\":\"$value\",\"metric_unit\":\"event\",\"status\":\"CRITICAL\",\"message\":\"$(json_escape "$pairs")\"}")
  count=$((count + 1))
}
facts_of() {  # boot id of the boot that went down
  local lines how by
  lines=$("$journal" -b "$1" -n 400 --no-pager -q -o short 2>/dev/null)
  if [ -z "$lines" ]; then
    echo "shutdown=unknown; by=not readable (the journal of the boot before, by $login)"
    return
  fi
  if printf '%s\n' "$lines" | grep -Eq 'Journal stopped|systemd-shutdown|Reached target .*(Reboot|Power-Off|Power Off|Halt|Shutdown)'; then
    how="shutdown=clean"
  else
    how="shutdown=unexpected (the boot before ends without a shutdown: power, crash or reset)"
  fi
  # Each value cleaned on its own: a ';' inside a command would end its pair early.
  local line
  line=$(printf '%s\n' "$lines" | grep -E 'sudo\[[0-9]+\]: +[^ ]+ : .*COMMAND=.*(reboot|shutdown|poweroff|halt|init [06]|systemctl .*(reboot|poweroff|halt|kexec))' | tail -1)
  if [ -n "$line" ]; then
    by="by=$(clean "$(printf '%s' "$line" | sed -E 's/.*COMMAND=//')"); user=$(clean "$(printf '%s' "$line" | sed -E 's/.*sudo\[[0-9]+\]: +([^ ]+) : .*/\1/')")"
  else
    line=$(printf '%s\n' "$lines" | grep -E 'unattended-upgrade.*[Rr]eboot' | tail -1)
    if [ -n "$line" ]; then
      by="by=unattended-upgrades; reason=$(clean "$(printf '%s' "$line" | sed -E 's/^[^:]*:[^:]*:[^:]*: //')")"
    else
      line=$(printf '%s\n' "$lines" | grep -E 'systemd-logind\[[0-9]+\]: (System is (rebooting|powering down)|Power key pressed)' | tail -1)
      if [ -n "$line" ]; then
        by="by=systemd-logind; reason=$(clean "$(printf '%s' "$line" | sed -E 's/.*systemd-logind\[[0-9]+\]: //')")"
      else
        by="by=not recorded (no reboot command in the last lines of the boot before)"
      fi
    fi
  fi
  echo "$how; $by"
}

prev_last=""
prev_id=""
listed=0
total=$(printf '%s\n' "$boots" | grep -c .)
while read -r first last id; do
  [ -z "$first" ] && continue
  listed=$((listed + 1))
  # The current boot - the last listed - is btime's: one start, one item, whatever the journal's first
  # entry says. Only the last: two restarts minutes apart are two boots, never one.
  if [ "$listed" -eq "$total" ] && [ $(( first - btime )) -ge -300 ] && [ $(( first - btime )) -le 300 ]; then first=$btime; fi
  if [ -n "$prev_id" ] && [ "$first" -ge "$since" ] && [ "$first" -le "$now" ]; then
    event "$first" "$prev_last" "$(facts_of "$prev_id")"
  fi
  prev_last=$last
  prev_id=$id
done <<< "$boots"
# The current boot, when the journal did not list a boot before it.
if [ "$listed" -le 1 ] && [ "$btime" -ge "$since" ]; then
  event "$btime" "" "shutdown=unknown; by=not readable (the journal lists no boot before this one to $login: it needs a persistent journal and root, adm or systemd-journal)"
fi

uptime=$(( now - btime ))
summary="last_boot=$(utc "$btime"); uptime_seconds=$uptime; restarts=$count; lookback_hours=$lookback_hours; boots_listed=$listed"
out="{\"metric_item\":\"boot\",\"metric_value\":\"$uptime\",\"metric_unit\":\"summary\",\"status\":\"OK\",\"message\":\"$(json_escape "$summary")\"}"
for row in "${rows[@]}"; do out="$out,$row"; done
printf '[%s]\n' "$out"
