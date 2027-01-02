#!/bin/bash
# HOST_RESTART (Linux): every start of the host in the last OS_RESTART_LOOKBACK_HOURS (24), each one an
# event row - when it went down, when it came back, who or what asked - the Windows script's rows.
#
# A host that restarted once showed as "Connection failed" on metric after metric, and nothing said
# "the host restarted, from when to when, by whom". Every restart is CRITICAL: whether it was planned
# cannot be read.
#
# What is read, and only that (nothing guessed):
# - the boots: journalctl --list-boots (UTC) - each boot's first entry is when it came up, the boot
#   before it's last entry when that one went down. A journal that is not persistent, or not readable by
#   this login (it needs root, adm or systemd-journal), holds no earlier boot: then "down" is said to be
#   unknown, and the current boot's start is /proc/stat's btime, which every login can read.
# - which of them is this one: /proc/sys/kernel/random/boot_id. btime is the wall clock less the up time,
#   so it moves when the clock is set, and it named the event: on a host set back every day two restarts
#   were four, one of them down for -56 seconds (2.11). A listed boot is told by the journal's own time,
#   which does not move; a boot known by btime alone is named by its id.
# - a clock set between two boots can put the start before the stop: how long it was down is then not said.
# - how it went down, from the last lines of the boot before: a clean shutdown leaves systemd's
#   shutdown targets or "Journal stopped"; without them it ended unexpectedly (power, crash, reset).
# - who asked: sudo's COMMAND= with reboot / shutdown / poweroff / halt / init / systemctl, its user;
#   else systemd-logind's "System is rebooting / powering down"; else unattended-upgrades' reboot.
# One row per start: metric_item restart:<up, UTC>, metric_unit event, status CRITICAL, the facts as
# key=value pairs; the collector stores an event once. A summary row says the last boot and the count.
# OS_NOW_EPOCH, OS_PROC_STAT, OS_JOURNALCTL and OS_BOOT_ID stand for the clock, /proc/stat, journalctl and the boot's id in the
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
boot_id=${OS_BOOT_ID-$(tr -d '-' < /proc/sys/kernel/random/boot_id 2>/dev/null)}
booted=$btime
# This boot's own first entry: its time less how long the host had been up then - right for whichever entry a login may see first.
first_entry=$("$journal" -b 0 -o json -q --no-pager 2>/dev/null | head -n 1)
wall=$(printf '%s' "$first_entry" | sed -n 's/.*"__REALTIME_TIMESTAMP" *: *"\([0-9]*\)[0-9]\{6\}".*/\1/p')
up=$(printf '%s' "$first_entry" | sed -n 's/.*"__MONOTONIC_TIMESTAMP" *: *"\([0-9]*\)".*/\1/p')
by_journal=no; if [ -n "$wall" ] && [ -n "$up" ]; then booted=$(( wall - up / 1000000 )); by_journal=yes; fi

# The boots the journal lists: "<first epoch> <last epoch> <boot id>" a line, oldest first.
boots=$("$journal" --list-boots --no-pager --utc -q 2>/dev/null | sed 's/—/ /g' | awk '
  $1 ~ /^-?[0-9]+$/ && NF >= 10 { print $2, $4" "$5, $8" "$9 }' | while read -r id first_d first_t last_d last_t; do
    first=$(date -u -d "$first_d $first_t UTC" +%s 2>/dev/null) || continue
    last=$(date -u -d "$last_d $last_t UTC" +%s 2>/dev/null) || continue
    echo "$first $last $id"
  done)

rows=()
count=0
event() {  # up, down ("" unknown), facts, name ("" the time it came up)
  local up=$1 down=$2 facts=$3 value="" pairs
  pairs="kind=host; down=$( [ -n "$down" ] && utc "$down" || echo unknown); up=$(utc "$up")"
  if [ -n "$down" ] && [ "$up" -ge "$down" ]; then value=$(( up - down )); pairs="$pairs; down_seconds=$value"
  elif [ -n "$down" ]; then pairs="$pairs; clock=set between the two, so how long it was down is not known"; fi
  pairs="$pairs; $facts"
  rows+=("{\"metric_item\":\"restart:${4:-$(utc "$up")}\",\"metric_value\":\"$value\",\"metric_unit\":\"event\",\"status\":\"CRITICAL\",\"message\":\"$(json_escape "$pairs")\"}")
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
  # This boot is the last listed, by its id: told by the journal, whatever the clock has become since.
  # A login that sees its own lines alone has a first one of days later: then it is the time worked out above.
  if [ "$listed" -eq "$total" ] && [ "$id" = "$boot_id" ]; then
    if [ "$by_journal" = yes ] && [ $(( first - booted )) -gt 300 ]; then first=$booted
    elif [ "$total" -gt 1 ]; then booted=$first; fi
  fi
  if [ -n "$prev_id" ] && [ "$first" -ge "$since" ] && [ "$first" -le "$now" ]; then
    event "$first" "$prev_last" "$(facts_of "$prev_id")"
  fi
  prev_last=$last
  prev_id=$id
done <<< "$boots"
# The current boot, when the journal did not list a boot before it.
if [ "$listed" -le 1 ] && [ "$booted" -ge "$since" ]; then
  event "$booted" "" "shutdown=unknown; by=not readable (the journal lists no boot before this one to $login: it needs a persistent journal and root, adm or systemd-journal)" "$boot_id"
fi

uptime=$(( now - booted ))
summary="last_boot=$(utc "$booted"); uptime_seconds=$uptime; restarts=$count; lookback_hours=$lookback_hours; boots_listed=$listed"
out="{\"metric_item\":\"boot\",\"metric_value\":\"$uptime\",\"metric_unit\":\"summary\",\"status\":\"OK\",\"message\":\"$(json_escape "$summary")\"}"
for row in "${rows[@]}"; do out="$out,$row"; done
printf '[%s]\n' "$out"
